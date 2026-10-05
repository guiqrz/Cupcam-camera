"""Camada de leitura do banco pro site (outro repositorio) consumir.

O CUPCAM enche o SQLite (turmas, chamada, engajamento, insights); quem MOSTRA os
dados pro professor e' o site, de outro repositorio/time. Este modulo e' a ponte:
funcoes de LEITURA PURA (so' SELECT, nunca escreve) que devolvem dados ja em
dict/list — prontos pra serializar como JSON, sem o site precisar escrever SQL na
mao nem conhecer o schema por dentro.

Principio original (leituras simples): NAO recalcular nada — os insights ja vem
prontos de cupcam/analytics/insights.py, gravados em insights.payload_json.
Excecao deliberada (decidida em 17/07/2026 pra API do site): os campos que as
telas pedem e que NAO existem como insight gravado (linha do tempo por minuto,
pico/queda de atencao pontuais, tempo de foco) sao calculados AQUI, em funcoes
puras, a partir das leituras cruas de engajamento. A alternativa seria gravar
mais tipos de insight no encerramento, mas ai sessao em andamento (a tela
"aula de hoje") ficaria sem dado — calcular na leitura serve os dois casos.

Privacidade (inegociavel): nenhuma consulta COLETIVA devolve RA. RA de aluno so'
aparece em buscar_chamada_da_sessao (presenca — dado individual permitido) e dentro
do payload de "presenca_padrao" (que ja e' assim por design em insights.py). Metricas
de comportamento (atento/desatento/usando_celular) sao sempre coletivas e anonimas.
"""

import contextlib
import datetime
import json

from cupcam.config import (
    LIMIAR_FOCO_ATENCAO,
    LIMIAR_STATUS_AULA_ALTO,
    LIMIAR_STATUS_AULA_MODERADO,
)
from cupcam import modos
from cupcam.analytics import cruzamento
from cupcam.gestao.turmas import DIAS_SEMANA
from cupcam.persistencia import diario
from cupcam.persistencia.banco import (
    ESTADO_FALHOU,
    ESTADO_TRANSCREVENDO,
    buscar_conteudo_da_sessao,
    buscar_engajamento_da_sessao,
    buscar_transcricao_da_sessao,
    get_connection,
    listar_conteudos_da_turma,
    listar_modos_da_sessao,
)

# Formato dos timestamps gravados no banco ("YYYY-MM-DD HH:MM:SS"). Mesmo valor
# usado em analytics/insights.py — duplicado de proposito: persistencia nao deve
# importar de analytics (a dependencia entre camadas e' analytics -> persistencia).
_FORMATO_TIMESTAMP = "%Y-%m-%d %H:%M:%S"

# Quantas vezes a duracao do audio esperamos antes de considerar a transcricao
# perdida. Medido em 30/07/2026: o Parakeet leva ~1/6 do tempo do audio, entao
# 10x e' folga larga — uma maquina mais ocupada pode ser bem mais lenta, e
# marcar como falha algo que ainda roda seria pior que esperar demais.
FATOR_TIMEOUT_TRANSCRICAO = 10
# Piso do prazo, em segundos. Cobre duracao_seg NULL (WAV ilegivel) e audios
# curtos: sem ele, um audio de 3s daria 30s de prazo, e uma maquina lenta
# carregando o modelo de 670 MB estouraria isso facil.
TIMEOUT_MINIMO_TRANSCRICAO_SEG = 600

# Dono efetivo da sessao (papeis B+C, 03/10/2026): o mesmo SQL de
# cupcam/gestao/escopo.py, repetido aqui como texto pra este modulo nao importar
# a camada de gestao. Exige `sessoes s LEFT JOIN aulas a ON a.id = s.aula_id`.
_DONO_DA_SESSAO = "COALESCE(s.professor_id, a.professor_id)"


def listar_turmas(professor_id=None):
    """Todas as turmas cadastradas, ordenadas por nome.

    Devolve uma lista de dicts {id, nome, sala_id}. A turma virou so' IDENTIDADE
    (nome + sala): a agenda (dia/horario/materia) mora nas aulas agora e sai por
    listar_aulas_da_turma — nao vem aqui. Lista vazia se nao ha turma nenhuma
    (nao e' erro).

    `professor_id` (papeis, 03/10/2026): so' as turmas onde ele tem aula. None =
    todas, como sempre foi.
    """
    with get_connection() as conn:
        if professor_id is None:
            linhas = conn.execute(
                "SELECT id, nome, sala_id FROM turmas ORDER BY nome"
            ).fetchall()
        else:
            linhas = conn.execute(
                "SELECT id, nome, sala_id FROM turmas WHERE id IN "
                "(SELECT turma_id FROM aulas WHERE professor_id = ?) ORDER BY nome",
                (professor_id,),
            ).fetchall()
    return [dict(linha) for linha in linhas]


def listar_materias():
    """Todas as materias cadastradas, ordenadas por nome.

    Devolve uma lista de dicts {id, nome, cor}. `cor` e' None quando a materia
    nao tem cor definida (a tela a mostra sem grifo). Lista vazia se nao ha
    materia nenhuma (nao e' erro).
    """
    with get_connection() as conn:
        linhas = conn.execute("SELECT id, nome, cor FROM materias ORDER BY nome").fetchall()
    return [dict(linha) for linha in linhas]


# SELECT base da grade, compartilhado por listar_aulas_da_turma (uma turma) e
# montar_semana_do_professor (todas). O WHERE e' colado por quem chama.
#
# O `?` inicial e' a DATA DO ENCONTRO — nao um filtro, e sim o dia que os dois
# JOIN de conteudo usam pra escolher a linha certa. Ele vem PRIMEIRO na lista de
# parametros de toda consulta que usa este SELECT.
#
# POR QUE A DATA ENTROU AQUI (01/09/2026): plano e anexo passaram a pertencer ao
# ENCONTRO (aula, data), nao a' aula da grade — ver o cabecalho de
# gestao/planos.py. Sem a data no ON, o JOIN traria TODOS os encontros daquela
# aula e a mesma aula apareceria uma vez por semana ja' preparada.
#
# Tres LEFT JOIN, os tres de proposito:
# - materias: aula sem materia (materia_id NULL) CONTINUA na lista, so' sem
#   nome/cor. Um INNER JOIN a esconderia da grade.
# - aula_conteudos: encontro sem plano continua na lista, com plano NULL — que
#   o _montar_aula_da_grade normaliza pra "".
# - aula_anexos: encontro sem anexo continua na lista, com anexo_nome None.
#
# `an.conteudo` NUNCA entra aqui: e' o BLOB do arquivo, e a agenda so' precisa do
# NOME pra escrever "ciclo-agua.pdf" na linha. Selecionar o binario carregaria
# cada anexo da turma inteira em memoria pra desenhar uma legenda — o docstring
# de buscar_anexo em gestao/planos.py ja avisa disso.
#
# A data e' calculada em SQL (`date(?, '+N days')`) e nao em Python porque a
# aula so' sabe o DIA DA SEMANA: o encontro e' o domingo da semana exibida mais
# o dia_semana da aula.
_SELECT_DA_GRADE = """
    SELECT a.id, a.turma_id, t.nome AS turma_nome, a.dia_semana,
           a.hora_inicio, a.hora_fim, ac.plano AS plano,
           a.materia_id, m.nome AS materia_nome, m.cor AS materia_cor,
           an.nome AS anexo_nome, an.tipo AS anexo_tipo, an.tamanho AS anexo_tamanho,
           an.url AS anexo_url
    FROM aulas a
    JOIN turmas t ON t.id = a.turma_id
    LEFT JOIN materias m ON m.id = a.materia_id
    LEFT JOIN aula_conteudos ac
           ON ac.aula_id = a.id
          AND ac.data = date(?, '+' || a.dia_semana || ' days')
    LEFT JOIN aula_anexos an
           ON an.aula_id = a.id
          AND an.data = date(?, '+' || a.dia_semana || ' days')
"""


def _como_data(valor):
    """Aceita date, "AAAA-MM-DD" ou None e devolve um date (None vira None).

    A semana chega da rota como texto e dos testes como date. Normalizar num
    lugar so' evita que cada chamador lembre de converter.

    Texto invalido vira None — ou seja, semana corrente — em vez de estourar:
    esta funcao serve LEITURA de tela, e derrubar a agenda inteira por causa de
    um `?semana=` digitado errado troca um defeito pequeno por um grande. A
    ESCRITA e' outra historia: la' _validar_data recusa, porque gravar no dia
    errado e' silencioso e nao tem volta.
    """
    if valor is None or isinstance(valor, datetime.date):
        return valor
    try:
        return datetime.date.fromisoformat(str(valor).strip())
    except ValueError:
        return None


def domingo_da_semana(referencia=None):
    """Domingo "AAAA-MM-DD" da semana em que `referencia` cai.

    E' a ancora que _SELECT_DA_GRADE soma ao `dia_semana` de cada aula pra
    chegar na data do encontro. Domingo, e nao segunda, porque `dia_semana` e'
    0=domingo na convencao do projeto — a soma so' fecha a partir dele.
    """
    referencia = referencia or datetime.date.today()
    return (referencia - datetime.timedelta(days=referencia.isoweekday() % 7)).isoformat()


def _montar_aula_da_grade(linha):
    """Traduz uma linha de _SELECT_DA_GRADE no dict que o site consome."""
    aula = dict(linha)
    aula["dia_semana_nome"] = DIAS_SEMANA[aula["dia_semana"]]
    # Encontro sem plano vem NULL do LEFT JOIN. A tela espera string — "sem
    # plano" e' "" desde sempre, e mudar pra None faria cada consumidor
    # aprender um segundo jeito de dizer a mesma coisa.
    aula["plano"] = aula["plano"] or ""
    # `tem_anexo` poupa o site de deduzir presenca a partir de um nome nulo — a
    # agenda desenha "Sem anexo" quando e' False, e o nome quando e' True.
    aula["tem_anexo"] = aula["anexo_nome"] is not None
    # O material pode ser ARQUIVO ou LINK (29/08/2026). O discriminante vem
    # pronto do servidor em vez de a tela deduzir de `anexo_url != null`:
    # deduzir espalha a mesma regra por cada tela que mostra material.
    aula["anexo_eh_link"] = aula["anexo_url"] is not None
    return aula


def _filtro_do_professor_na_aula(professor_id):
    """(" AND a.professor_id = ?", (id,)) ou ("", ()) quando nao ha filtro.

    Sem filtro o SQL fica LITERALMENTE o de antes dos papeis: e' o que garante a
    tela do admin identica byte a byte (ele demonstra o app com ela).
    """
    if professor_id is None:
        return "", ()
    return " AND a.professor_id = ?", (professor_id,)


def _filtro_do_professor_na_sessao(professor_id):
    """Mesmo contrato de _filtro_do_professor_na_aula, pelo dono efetivo da sessao."""
    if professor_id is None:
        return "", ()
    return f" AND {_DONO_DA_SESSAO} = ?", (professor_id,)


def listar_aulas_da_turma(turma_id, semana=None, professor_id=None):
    """Aulas da turma, ordenadas por dia e horario.

    Devolve lista de dicts {id, turma_id, turma_nome, dia_semana,
    dia_semana_nome, hora_inicio, hora_fim, plano, materia_id, materia_nome,
    materia_cor, anexo_nome, anexo_tipo, anexo_tamanho, anexo_url, tem_anexo,
    anexo_eh_link}.

    `semana` e' qualquer dia da semana desejada ("AAAA-MM-DD" ou date); default
    e' hoje. Ela decide DE QUAL ENCONTRO vem o plano e o anexo — a grade em si
    (horario, materia) e' a mesma toda semana, o que foi preparado nao. Sem o
    parametro, o comportamento e' o da semana corrente, que e' o que a tela
    mostrava antes de 01/09/2026.

    materia_cor e' None tanto quando a aula nao tem materia quanto quando a
    materia existe sem cor definida: os dois casos aparecem sem grifo na grade.
    dia_semana_nome vem traduzido por DIAS_SEMANA pro site nao precisar do mapa.
    Lista vazia se a turma nao tem aula (nao e' erro).

    plano e os campos de anexo entraram em 13/08/2026 pra agenda da tela Minhas
    Aulas — a tela Coordenacao, que ja consumia esta funcao, simplesmente ignora
    os campos novos. Nenhum campo antigo mudou de nome nem de significado.
    """
    domingo = domingo_da_semana(_como_data(semana))
    filtro, extra = _filtro_do_professor_na_aula(professor_id)
    with get_connection() as conn:
        linhas = conn.execute(
            _SELECT_DA_GRADE
            + " WHERE a.turma_id = ?" + filtro + " ORDER BY a.dia_semana, a.hora_inicio",
            (domingo, domingo, turma_id) + extra,
        ).fetchall()
    return [_montar_aula_da_grade(linha) for linha in linhas]


def listar_alunos_da_turma(turma_id):
    """Alunos de uma turma, ordenados por nome.

    Devolve lista de dicts {ra, nome}. So' presenca/frequencia justifica o RA aqui
    (o site monta a tabela de alunos da turma); nenhum dado de comportamento vem
    junto. Lista vazia se a turma nao tem aluno.
    """
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT ra, nome FROM alunos WHERE turma_id = ? ORDER BY nome",
            (turma_id,),
        ).fetchall()
    return [dict(linha) for linha in linhas]


def listar_sessoes_da_turma(turma_id):
    """Sessoes (aulas) de uma turma, da mais recente pra mais antiga.

    Devolve lista de dicts {id, iniciada_em, encerrada_em}. encerrada_em vem None
    numa sessao ainda em andamento (a aula acontecendo agora) — o site distingue
    "aula em curso" de "aula encerrada" por esse campo. Lista vazia se a turma
    nunca teve sessao.
    """
    with get_connection() as conn:
        linhas = conn.execute(
            """
            SELECT id, iniciada_em, encerrada_em
            FROM sessoes
            WHERE turma_id = ?
            ORDER BY iniciada_em DESC
            """,
            (turma_id,),
        ).fetchall()
    return [dict(linha) for linha in linhas]


def buscar_sessao_aberta():
    """Consulta a sessao atualmente aberta (sem encerrada_em), ou None.

    Devolve a sessao mais recente sem encerrada_em — a aula em curso, se houver
    alguma. Consulta de leitura util para saber se ha aula em curso — por exemplo,
    um consumidor que precise da sessao viva sem depender do polling da camera.
    Devolve apenas {sessao_id, turma_id, turma_nome}, sem dado individual.
    """
    with get_connection() as conn:
        linha = conn.execute(
            """
            SELECT s.id AS sessao_id, s.turma_id AS turma_id, t.nome AS turma_nome
            FROM sessoes s
            JOIN turmas t ON t.id = s.turma_id
            WHERE s.encerrada_em IS NULL
            ORDER BY s.id DESC
            LIMIT 1
            """
        ).fetchone()
    if linha is None:
        return None
    return {
        "sessao_id": linha["sessao_id"],
        "turma_id": linha["turma_id"],
        "turma_nome": linha["turma_nome"],
    }


def buscar_chamada_da_sessao(sessao_id):
    """Presenca por aluno numa sessao (unico ponto desta camada com RA).

    Parte de `alunos` (quem esta na turma AGORA) e traz a presenca por LEFT
    JOIN. A ordem importa e ja foi o contrario: partindo de `chamada`, aluno
    cadastrado DEPOIS do inicio da aula sumia da tela — `iniciar_sessao` cria as
    linhas uma vez so', no comeco, entao quem entra na turma no meio nunca ganha
    linha naquela sessao. Foi o bug visto em 03/08/2026, com a coordenacao
    cadastrando 3 alunos que nao apareciam na chamada da 12A.

    Sem linha de chamada, presente/detectado/confirmado saem 0 — "ausente" e' o
    default correto do projeto (faltar e' explicito, nao ausencia de registro).

    Devolve lista de dicts {ra, nome, presente, detectado_automaticamente,
    confirmado_professor}, ordenada por nome. Os tres sao 0/1 (o site interpreta:
    presente=1 veio da chamada automatica; confirmado=1 o professor validou pelo
    site). Lista vazia quando a turma nao tem aluno.
    """
    with get_connection() as conn:
        linhas = conn.execute(
            """
            SELECT a.ra AS ra,
                   a.nome AS nome,
                   COALESCE(c.presente, 0) AS presente,
                   COALESCE(c.detectado_automaticamente, 0) AS detectado_automaticamente,
                   COALESCE(c.confirmado_professor, 0) AS confirmado_professor
            FROM sessoes s
            JOIN alunos a ON a.turma_id = s.turma_id
            LEFT JOIN chamada c ON c.aluno_ra = a.ra AND c.sessao_id = s.id
            WHERE s.id = ?
            ORDER BY a.nome
            """,
            (sessao_id,),
        ).fetchall()
    return [dict(linha) for linha in linhas]


def buscar_insights_da_sessao(sessao_id):
    """Todos os insights de uma sessao, ja desserializados.

    Devolve um dict {tipo: payload}, onde payload e' o payload_json ja convertido
    pra dict (o site nao precisa desserializar de novo). Tipos possiveis:
    resumo_sessao, queda_atencao, recomendacao, presenca_padrao,
    comparativo_sessoes (ver cupcam/analytics/insights.py). Dict vazio se a sessao
    ainda nao tem insight gerado (sessao nao encerrada, por exemplo).
    """
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT tipo, payload_json FROM insights WHERE sessao_id = ?",
            (sessao_id,),
        ).fetchall()
    return {linha["tipo"]: json.loads(linha["payload_json"]) for linha in linhas}


def buscar_insights_de_varias_sessoes(sessao_ids):
    """Os insights de VARIAS sessoes de uma vez, numa consulta so'.

    Devolve {sessao_id: {tipo: payload}} — o mesmo formato que
    `buscar_insights_da_sessao` produz, so' que indexado por sessao. Sessao sem
    insight nenhum vem com dict vazio, nunca ausente: quem chama percorre a
    lista de sessoes que ja tem e espera achar todas.

    POR QUE ESTA FUNCAO EXISTE (22/08/2026)

    `montar_aulas_da_turma` chamava `buscar_insights_da_sessao` dentro de um
    loop — uma consulta por sessao. Com o banco em ARQUIVO LOCAL isso custava
    quase nada; com o banco no Turso, cada consulta e' uma ida e volta pela
    rede. Medido contra a nuvem, na turma 7 (13 sessoes):

      1 consulta                        2151 ms
      13 consultas, uma por sessao     13446 ms
      as MESMAS 13 numa consulta so'    1903 ms

    Sete vezes mais rapido, e o motivo nao e' o banco ficar mais esperto: e'
    que o preco esta na VIAGEM, nao no volume. Abrir a conexao custa 33 ms; o
    que pesa e' cada pergunta feita separadamente.

    Lista vazia devolve dict vazio sem tocar no banco — uma turma sem sessao
    nao deve gerar `WHERE sessao_id IN ()`, que e' erro de sintaxe em SQL.

    O `IN (?, ?, ...)` e' montado com um placeholder por id, nunca por
    interpolacao de texto: os ids vem do banco, mas montar SQL concatenando
    valor e' o habito que abre injecao no dia em que a origem mudar.
    """
    ids = list(sessao_ids)
    if not ids:
        return {}

    marcadores = ",".join("?" for _ in ids)
    with get_connection() as conn:
        linhas = conn.execute(
            f"SELECT sessao_id, tipo, payload_json FROM insights "
            f"WHERE sessao_id IN ({marcadores})",
            ids,
        ).fetchall()

    # Toda sessao pedida aparece no resultado, mesmo sem insight: o montador
    # faz `.get("resumo_sessao")` no retorno, e um id faltando viraria
    # KeyError na tela em vez de "sem dados".
    por_sessao = {sessao_id: {} for sessao_id in ids}
    for linha in linhas:
        por_sessao[linha["sessao_id"]][linha["tipo"]] = json.loads(
            linha["payload_json"]
        )
    return por_sessao


def buscar_ultimo_insight(sala_id, tipo):
    """O insight mais recente de um tipo pra uma sala. None se nao existe.

    Util pro site mostrar, por exemplo, o ultimo "presenca_padrao" da sala sem
    precisar saber qual foi a ultima sessao. Ordena por gerado_em (o mesmo horario
    local usado em todas as escritas), e' o mais novo primeiro. Devolve o payload
    ja desserializado (dict), ou None se aquela sala nunca gerou esse tipo.
    """
    with get_connection() as conn:
        linha = conn.execute(
            """
            SELECT payload_json FROM insights
            WHERE sala_id = ? AND tipo = ?
            ORDER BY gerado_em DESC, id DESC
            LIMIT 1
            """,
            (sala_id, tipo),
        ).fetchone()
    return json.loads(linha["payload_json"]) if linha is not None else None


# --- Funcoes puras de calculo (testaveis sem banco) --------------------------
# Recebem leituras/pontos como estruturas simples e devolvem numeros — nenhuma
# toca o banco. Alimentam os campos das telas que nao existem como insight
# gravado (ver docstring do modulo).

def _para_datetime(texto):
    return datetime.datetime.strptime(texto, _FORMATO_TIMESTAMP)


def agrupar_atencao_por_minuto(leituras, iniciada_em):
    """Agrupa leituras de engajamento (~1/s) em media de atencao por minuto.

    leituras: linhas da tabela engajamento (precisam de registrado_em e
    percentuais_json). iniciada_em: timestamp de inicio da sessao ("YYYY-MM-DD
    HH:MM:SS"). Devolve lista ordenada de dicts {"minuto", "horario",
    "atencao_pct"} — minuto contado do inicio da aula, horario absoluto "HH:MM",
    atencao_pct inteiro 0-100. Lista vazia se nao ha leitura (resultado valido).

    Agrupar por minuto deixa o grafico do site leve: ~90 pontos numa aula de
    90min em vez de ~5400 leituras cruas.
    """
    inicio = _para_datetime(iniciada_em)

    # minuto -> lista de fracoes de atencao (0-1) daquele minuto
    por_minuto = {}
    for leitura in leituras:
        percentuais = json.loads(leitura["percentuais_json"])
        # Leitura vazia = ninguem detectado naquele instante. Nao entra na media
        # do minuto: puxaria o ponto do grafico pra baixo como se a turma
        # estivesse desatenta. Minuto so' com leituras vazias fica de fora do
        # grafico — e' vao sem dado, nao minuto de atencao zero.
        if not percentuais:
            continue
        delta = _para_datetime(leitura["registrado_em"]) - inicio
        minuto = int(delta.total_seconds() // 60)
        por_minuto.setdefault(minuto, []).append(percentuais.get("atento", 0.0))

    pontos = []
    for minuto in sorted(por_minuto):
        valores = por_minuto[minuto]
        horario = (inicio + datetime.timedelta(minutes=minuto)).strftime("%H:%M")
        pontos.append(
            {
                "minuto": minuto,
                "horario": horario,
                "atencao_pct": round(100.0 * sum(valores) / len(valores)),
            }
        )
    return pontos


def montar_periodos_sem_medicao(periodos, iniciada_em, fim_em):
    """Trechos da aula em que a atencao NAO foi medida, em minutos do inicio.

    periodos: saida de listar_modos_da_sessao (dicts/Rows com modo, iniciado_em,
    encerrado_em). iniciada_em/fim_em: timestamps da sessao ("YYYY-MM-DD
    HH:MM:SS"), os mesmos que agrupar_atencao_por_minuto recebe. Devolve lista de
    dicts {modo, rotulo, cor, minuto_inicio, minuto_fim, horario_inicio,
    horario_fim}. Lista vazia se a aula toda mediu atencao (resultado valido).

    Existe pro grafico do site poder DESENHAR o vao: sem isso a linha do tempo
    liga o ultimo ponto antes do Descanso ao primeiro ponto depois, e o professor
    le' uma queda suave de atencao que nunca foi medida — pior que nao mostrar
    nada, porque e' numero inventado. Com estes minutos o site marca a faixa e
    corta a curva nas bordas.

    A conta do minuto e' a MESMA de agrupar_atencao_por_minuto (delta // 60) de
    proposito: e' o que garante que a faixa caia alinhada com os pontos da curva.
    Por isso o calculo mora aqui, junto dos pontos, e nao no frontend.

    O modo Aula nao entra: ele mede normalmente, entao nao ha vao pra explicar.

    encerrado_em NULL (o modo corrente) vira fim_em — sessao em curso ou
    encerrada dentro do Descanso fecha no fim da aula, e o site nao precisa saber
    o que aquele None significava.
    """
    inicio = _para_datetime(iniciada_em)
    fim = _para_datetime(fim_em)

    def em_minutos(momento):
        return int((momento - inicio).total_seconds() // 60)

    resultado = []
    for periodo in periodos:
        modo = periodo["modo"]
        if modos.grava_engajamento(modo):
            continue

        comeco = _para_datetime(periodo["iniciado_em"])
        termino = (
            fim
            if periodo["encerrado_em"] is None
            else _para_datetime(periodo["encerrado_em"])
        )
        resultado.append(
            {
                "modo": modo,
                "rotulo": modos.DESCRICOES[modo]["rotulo"],
                # Id de paleta ("ambar"), nunca valor CSS: o site resolve o tom
                # em cada tema. Mesma fonte que a tela de Camera consome.
                "cor": modos.CORES[modo],
                "minuto_inicio": em_minutos(comeco),
                "minuto_fim": em_minutos(termino),
                "horario_inicio": comeco.strftime("%H:%M"),
                "horario_fim": termino.strftime("%H:%M"),
            }
        )
    return resultado


def pico_e_queda_de_atencao(pontos):
    """Minuto de MAIOR e de MENOR atencao media da aula.

    pontos: saida de agrupar_atencao_por_minuto. Devolve (pico, queda), cada um
    {"minuto", "horario", "atencao_pct"} — ou (None, None) se nao ha ponto.

    Diferente do insight "queda_atencao" (janelas SUSTENTADAS de desatencao,
    pro feed): aqui e' o momento pontual, pros cards "pico/queda de atencao".
    """
    if not pontos:
        return None, None
    pico = max(pontos, key=lambda p: p["atencao_pct"])
    queda = min(pontos, key=lambda p: p["atencao_pct"])
    return dict(pico), dict(queda)


def tempo_de_foco_minutos(pontos, limiar=LIMIAR_FOCO_ATENCAO):
    """Quantos minutos da aula tiveram atencao media >= limiar (fracao 0-1).

    Alimenta o card "tempo de foco". Conta minutos totais, nao exige que sejam
    consecutivos — "42 min de foco" numa aula de 90 e' a soma dos bons minutos.
    """
    corte = round(limiar * 100)
    return sum(1 for p in pontos if p["atencao_pct"] >= corte)


def _status_engajamento(engajamento_pct):
    """Faixa de cor do card de aula: "alto" | "moderado" | "atencao" | None."""
    if engajamento_pct is None:
        return None
    if engajamento_pct >= LIMIAR_STATUS_AULA_ALTO:
        return "alto"
    if engajamento_pct >= LIMIAR_STATUS_AULA_MODERADO:
        return "moderado"
    return "atencao"


# --- Buscas de apoio dos montadores ------------------------------------------

def _buscar_turma(turma_id):
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM turmas WHERE id = ?", (turma_id,)
        ).fetchone()


def _buscar_sessao_com_turma(sessao_id):
    """Sessao + contexto da turma (nome, sala) e da AULA vinculada (horario,
    materia), quando ha uma. None so' se a sessao nao existir.

    O horario NAO vem mais da turma (ela perdeu as colunas de agenda) — vem da
    aula que a sessao registrou em sessoes.aula_id.

    Os dois JOINs de aula/materia sao LEFT de proposito, e isso e' obrigatorio:
    - aula_id NULL e' estado NORMAL, nao erro. Acontece quando o professor liga a
      camera na mao e escolhe a turma sem ter aula agendada rodando, e tambem
      quando uma aula e' excluida depois (deletar_aula solta o aula_id das sessoes
      antigas em vez de apagar chamada/engajamento).
    - materia_id da aula tambem e' opcional (aula sem materia atribuida).
    Com INNER JOIN, essas sessoes REAIS sumiriam dos relatorios em silencio. Com
    LEFT, a sessao aparece e hora_inicio/hora_fim/materia_nome vem None — o site
    cai no fallback "so' a turma".
    """
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT s.id, s.turma_id, s.aula_id, s.iniciada_em, s.encerrada_em,
                   t.nome AS turma_nome, t.sala_id AS sala_id,
                   a.hora_inicio AS hora_inicio, a.hora_fim AS hora_fim,
                   m.nome AS materia_nome
            FROM sessoes s
            JOIN turmas t ON t.id = s.turma_id
            LEFT JOIN aulas a ON a.id = s.aula_id
            LEFT JOIN materias m ON m.id = a.materia_id
            WHERE s.id = ?
            """,
            (sessao_id,),
        ).fetchone()


def _titulo_do_conteudo(topicos_json):
    """1o topico registrado da aula, que serve de TITULO nos cards do site.

    None quando nao ha registro, quando a lista esta vazia ou quando o JSON
    esta corrompido — em todos esses casos a aula nao tem titulo de verdade, e
    o site precisa poder dizer "Aula sem registro" em vez de exibir um rotulo
    inventado.

    O `except` cobre JSON invalido em vez de derrubar a tela inteira: uma linha
    ruim numa sessao antiga nao pode apagar a lista de aulas da turma.
    """
    if not topicos_json:
        return None
    try:
        topicos = json.loads(topicos_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(topicos, list) or not topicos:
        return None
    primeiro = str(topicos[0]).strip()
    return primeiro or None


def _listar_sessoes_com_aula(turma_id, professor_id=None):
    """Sessoes da turma (mais recente primeiro) ja com horario/materia da AULA.

    Igual a listar_sessoes_da_turma, mas trazendo o contexto da aula vinculada —
    evita uma consulta por sessao no montador de "Minhas Aulas". Os JOINs em
    aulas/materias sao LEFT pelo mesmo motivo de _buscar_sessao_com_turma: sessao
    com aula_id NULL (camera ligada na mao, ou aula excluida depois) e aula sem
    materia sao estados normais, e um INNER JOIN as sumiria da tela do professor
    em silencio.

    `conteudos_aula` entra pelo mesmo motivo e com o mesmo cuidado: o site
    precisa do TITULO da aula (o 1o topico registrado) pros cards, e sem o JOIN
    aqui seria uma consulta por sessao. Aula sem registro vem com as colunas em
    NULL — estado normal e dominante no banco real (11 das 18 sessoes da turma
    2 nao tem linha em conteudos_aula).

    `professor_id`: so' as sessoes de que ele e' dono (papeis, 03/10/2026).
    """
    filtro, extra = _filtro_do_professor_na_sessao(professor_id)
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT s.id, s.iniciada_em, s.encerrada_em,
                   -- turma_nome vem junto (22/08/2026) pra `montar_aulas_da_turma`
                   -- nao precisar de uma consulta so' pra descobrir o nome. Este
                   -- JOIN e' INNER, e nao LEFT como os de baixo, porque
                   -- sessoes.turma_id e' NOT NULL: sessao sem turma nao existe,
                   -- e um LEFT aqui so' esconderia inconsistencia de banco.
                   t.nome AS turma_nome,
                   a.hora_inicio AS hora_inicio, a.hora_fim AS hora_fim,
                   m.nome AS materia_nome,
                   ca.topicos_json AS topicos_json,
                   ca.resumo AS conteudo_resumo
            FROM sessoes s
            JOIN turmas t ON t.id = s.turma_id
            LEFT JOIN aulas a ON a.id = s.aula_id
            LEFT JOIN materias m ON m.id = a.materia_id
            LEFT JOIN conteudos_aula ca ON ca.sessao_id = s.id
            WHERE s.turma_id = ?"""
            + filtro
            + """
            ORDER BY s.iniciada_em DESC
            """,
            (turma_id,) + extra,
        ).fetchall()


def _fim_da_sessao(sessao):
    """encerrada_em da sessao, ou "agora" (local) se a aula ainda esta em curso.

    Serve pra buscar as leituras de engajamento de uma sessao em andamento — a
    tela "aula de hoje" mostra dados ao vivo, antes de existir encerrada_em.
    """
    if sessao["encerrada_em"] is not None:
        return sessao["encerrada_em"]
    return datetime.datetime.now().strftime(_FORMATO_TIMESTAMP)


def _frequencia_historica_do_aluno(ra):
    """Frequencia (%) do aluno sobre TODAS as sessoes encerradas em que teve chamada.

    Mesmo calculo do insight presenca_padrao, disponivel a qualquer momento (a
    tela de chamada mostra a coluna Frequencia tambem durante a aula). Devolve
    None se o aluno ainda nao tem nenhuma aula encerrada no historico — "sem
    historico" e' diferente de "0% de presenca", e o site mostra um traco.
    """
    with get_connection() as conn:
        linha = conn.execute(
            """
            SELECT COUNT(*) AS total, SUM(c.presente) AS presencas
            FROM chamada c
            JOIN sessoes s ON s.id = c.sessao_id
            WHERE c.aluno_ra = ? AND s.encerrada_em IS NOT NULL
            """,
            (ra,),
        ).fetchone()
    if not linha["total"]:
        return None
    return round(100.0 * linha["presencas"] / linha["total"], 1)


def _media_presenca_historica_da_turma(turma_id, excluir_sessao_id):
    """Media do % de presenca das sessoes encerradas anteriores da turma.

    Alimenta o "Comparativo da Turma" (hoje vs media das ultimas aulas). Exclui
    a propria sessao consultada pra nao comparar a aula com ela mesma. None se
    nao ha historico.
    """
    with get_connection() as conn:
        linhas = conn.execute(
            """
            SELECT AVG(c.presente) * 100.0 AS pct
            FROM chamada c
            JOIN sessoes s ON s.id = c.sessao_id
            WHERE s.turma_id = ? AND s.encerrada_em IS NOT NULL AND s.id != ?
            GROUP BY c.sessao_id
            """,
            (turma_id, excluir_sessao_id),
        ).fetchall()
    if not linhas:
        return None
    return round(sum(l["pct"] for l in linhas) / len(linhas), 1)


# --- Montadores por tela do site ----------------------------------------------
# Um por tela (decisao "rota gorda", 17/07/2026): cada funcao devolve TUDO que a
# tela precisa numa estrutura so', pro site preencher com uma unica requisicao.
# Devolvem None quando a turma/sessao nao existe (a API traduz pra 404).

def montar_aulas_da_turma(turma_id, professor_id=None):
    """Tela "Minhas Aulas": cards das sessoes da turma, da mais recente pra antiga.

    Cada card traz engajamento_pct (media de "atento" da aula, 0-100, do insight
    resumo_sessao), status (faixa de cor), resumo (1a recomendacao gravada) e
    em_andamento. Sessao sem insight (em curso, ou sem leitura de engajamento)
    vem com engajamento_pct/status/resumo em None — o site mostra "sem dados";
    nao inventamos zero (zero significaria "turma 100% desatenta").

    Dois pares de horario, de fontes diferentes:
    - hora_inicio/hora_fim: o AGENDADO, da aula da grade que a sessao registrou.
      None numa sessao sem aula vinculada (camera ligada na mao).
    - hora_real_inicio/hora_real_fim: o que de fato aconteceu, de
      sessoes.iniciada_em/encerrada_em. O inicio sempre existe; o fim e' None
      enquanto a aula esta em andamento.

    materia tambem vem da aula, e e' None pelo mesmo motivo do par agendado.
    """
    # ORDEM IMPORTA AQUI, e o motivo e' o custo de cada ida ao banco na nuvem
    # (22/08/2026): contra o Turso, um comando custa ~1,8 s vindo desta
    # maquina, quase tudo handshake TLS — ate um `SELECT 1` leva isso. Entao o
    # que reduz o tempo da tela e' fazer MENOS comandos, nao comandos melhores.
    #
    # As sessoes vem primeiro porque a consulta delas ja' devolve turma_nome no
    # JOIN. Com sessao na mao, a turma esta respondida e a consulta separada
    # (`_buscar_turma`) fica de fora — um comando a menos no caminho comum.
    sessoes = _listar_sessoes_com_aula(turma_id, professor_id=professor_id)

    if not sessoes:
        # Sem sessao nao ha turma_nome no JOIN, e ainda e' preciso separar dois
        # casos que a tela trata de forma diferente: turma que existe e nunca
        # teve aula (lista vazia) e turma inexistente (404). So' este caminho
        # paga a consulta extra, e ele e' o raro.
        turma = _buscar_turma(turma_id)
        if turma is None:
            return None
        return {
            "turma": {"id": turma["id"], "nome": turma["nome"]},
            "aulas": [],
        }

    # Os insights de TODAS as sessoes de uma vez, antes do loop.
    #
    # Antes esta linha morava dentro do loop, uma consulta por sessao. Em banco
    # local isso nao aparecia; contra o Turso a turma 7 (13 sessoes) levava
    # 13,4 s so' aqui — a tela de Chamada e a de Relatorios, que passam por
    # este montador, abriam em 7,5 s. Em lote sao 1,9 s.
    insights_por_sessao = buscar_insights_de_varias_sessoes(
        sessao["id"] for sessao in sessoes
    )

    aulas = []
    for sessao in sessoes:
        insights = insights_por_sessao[sessao["id"]]
        resumo_sessao = insights.get("resumo_sessao")
        recomendacao = insights.get("recomendacao")

        engajamento_pct = None
        if resumo_sessao is not None:
            engajamento_pct = round(
                100.0 * resumo_sessao["percentuais_medios"].get("atento", 0.0)
            )

        inicio = _para_datetime(sessao["iniciada_em"])
        fim = _para_datetime(sessao["encerrada_em"]) if sessao["encerrada_em"] else None
        aulas.append(
            {
                "sessao_id": sessao["id"],
                "data": inicio.strftime("%Y-%m-%d"),
                # dia_semana e' o dia REAL em que a sessao rodou (strftime de
                # iniciada_em), nao o dia agendado da aula — continua como era.
                "dia_semana": DIAS_SEMANA[int(inicio.strftime("%w"))],
                "hora_inicio": sessao["hora_inicio"],
                "hora_fim": sessao["hora_fim"],
                # Horario REAL da captura, sempre disponivel (a sessao existe no
                # banco com iniciada_em). Diferente do par acima, que e' o
                # AGENDADO da grade e vem None na sessao ligada na mao. Fim None
                # enquanto a aula roda: inventar um horario de termino faria o
                # card afirmar que ela acabou.
                "hora_real_inicio": inicio.strftime("%H:%M"),
                "hora_real_fim": fim.strftime("%H:%M") if fim else None,
                "materia": sessao["materia_nome"],
                "engajamento_pct": engajamento_pct,
                "status": _status_engajamento(engajamento_pct),
                "resumo": recomendacao["recomendacoes"][0] if recomendacao else None,
                # TITULO da aula = o 1o topico registrado em conteudos_aula.
                # None quando a aula nao tem registro — o site escreve "Aula sem
                # registro", como o prototipo. Nunca inventamos um titulo a
                # partir da data: isso faria toda aula sem conteudo parecer
                # registrada.
                "titulo": _titulo_do_conteudo(sessao["topicos_json"]),
                # O resumo do CONTEUDO (o que foi ensinado), diferente de
                # `resumo` acima, que e' a 1a recomendacao da IA. O prototipo
                # mostra este embaixo do titulo no card.
                "conteudo_resumo": sessao["conteudo_resumo"] or None,
                "em_andamento": sessao["encerrada_em"] is None,
            }
        )

    # O nome sai do JOIN que _listar_sessoes_com_aula ja fez (turma_nome), e nao
    # de uma consulta propria: e' o mesmo dado, sem pagar outra ida ao banco.
    # Todas as sessoes daqui sao da mesma turma, entao qualquer linha serve.
    return {
        "turma": {"id": turma_id, "nome": sessoes[0]["turma_nome"]},
        "aulas": aulas,
    }


def montar_semana_do_professor(turma_id=None, conn=None, semana=None, professor_id=None):
    """Grade agrupada por dia da semana, pro bloco "Sua semana" da tela Minhas Aulas.

    turma_id None = todas as turmas (estado "Todas as turmas"); com um id, so' a
    daquela turma. Os dois estados da tela desenham o mesmo bloco.

    Devolve lista de 7 dicts, SEMPRE os 7, domingo a sabado:
    {dia_semana (0-6), dia_semana_nome, aulas: [...]}. Dia sem aula vem com lista
    vazia em vez de sumir — a tela precisa desenhar a coluna "Sem aula", e um dia
    ausente faria a grade encolher e as colunas desalinharem entre semanas.

    `semana` e' qualquer dia da semana desejada ("AAAA-MM-DD" ou date; default
    hoje) e decide de qual ENCONTRO vem plano e anexo — ver
    listar_aulas_da_turma.

    Continua NAO devolvendo data de calendario ("Seg 10"), so' o dia da semana:
    `semana` escolhe o conteudo, nao vira texto de tela. A tabela `aulas` e' uma
    GRADE que se repete — ela guarda dia_semana 0-6 —, e formatar "Seg 10" segue
    sendo decisao de apresentacao, de quem sabe qual semana esta na tela.
    """
    domingo = domingo_da_semana(_como_data(semana))
    # conn de fora reusa a conexao de quem chamou (ver montar_visao_geral). Com o
    # banco na nuvem cada conexao e' uma viagem de rede — medida em ~2s — e esta
    # funcao roda DENTRO do `with` de la'. contextlib.nullcontext deixa o mesmo
    # `with` servir aos dois casos sem duplicar o corpo da consulta.
    filtro, extra = _filtro_do_professor_na_aula(professor_id)
    gerenciador = get_connection() if conn is None else contextlib.nullcontext(conn)
    with gerenciador as conn:
        if turma_id is None:
            # "WHERE 1 = 1" so' quando ha' filtro: sem ele o SQL e' o de sempre.
            onde = " WHERE 1 = 1" + filtro if filtro else ""
            linhas = conn.execute(
                _SELECT_DA_GRADE + onde + " ORDER BY a.dia_semana, a.hora_inicio, t.nome",
                (domingo, domingo) + extra,
            ).fetchall()
        else:
            linhas = conn.execute(
                _SELECT_DA_GRADE
                + " WHERE a.turma_id = ?" + filtro + " ORDER BY a.dia_semana, a.hora_inicio",
                (domingo, domingo, turma_id) + extra,
            ).fetchall()

    por_dia = {dia: [] for dia in range(7)}
    for linha in linhas:
        aula = _montar_aula_da_grade(linha)
        por_dia[aula["dia_semana"]].append(aula)

    return [
        {"dia_semana": dia, "dia_semana_nome": DIAS_SEMANA[dia], "aulas": por_dia[dia]}
        for dia in range(7)
    ]


def semanas_do_mes(referencia=None):
    """Os domingos das semanas que cobrem o mes de `referencia`.

    Semanas FECHADAS, nao o mes do calendario: a tela navega de semana em
    semana, e um bloco comecando numa quarta obrigaria o cliente a voltar ao
    servidor assim que o professor clicasse a seta pra tras.
    """
    dia = _como_data(referencia) or datetime.date.today()
    primeiro = dia.replace(day=1)
    if primeiro.month == 12:
        proximo_mes = primeiro.replace(year=primeiro.year + 1, month=1)
    else:
        proximo_mes = primeiro.replace(month=primeiro.month + 1)
    ultimo = proximo_mes - datetime.timedelta(days=1)

    domingos = []
    atual = datetime.date.fromisoformat(domingo_da_semana(primeiro))
    fim = datetime.date.fromisoformat(domingo_da_semana(ultimo))
    while atual <= fim:
        domingos.append(atual.isoformat())
        atual += datetime.timedelta(days=7)
    return domingos


def montar_mes_do_professor(turma_id=None, conn=None, referencia=None, professor_id=None):
    """Todas as semanas do mes de uma vez, pra tela trocar de semana sem rede.

    POR QUE ESTA FUNCAO EXISTE (medido em 06/09/2026, contra o Turso real)
    ---------------------------------------------------------------------
    Cada clique na seta da semana custava **1.165 ms**. Decomposto:

        ~536 ms  abrir a conexao (handshake TLS)
        ~629 ms  a consulta em si (UM comando)

    Ou seja, **46% do custo nao era a consulta — era o handshake**. Trazer o mes
    numa conexao so' economiza as duas metades: N consultas viram N comandos no
    MESMO cano, e o handshake e' pago uma vez em vez de N.

    O mes sai em UM comando, e nao numa consulta por semana. `_SELECT_DA_GRADE`
    e' ancorado num domingo (`date(?, '+' || a.dia_semana || ' days')`), entao a
    saida foi fazer os domingos virarem LINHAS e cruza-los com a grade: cada
    aula encontra a sua data em cada semana dentro do proprio SQL.

    Medido no mesmo banco: 5 consultas em uma conexao custam 3.520 ms; esta
    consulta unica custa **683 ms** pelas mesmas 5 semanas. Contra o Turso o
    preco e' por COMANDO, entao trocar 5 por 1 vale mais que qualquer ajuste
    dentro da consulta.
    """
    domingos = semanas_do_mes(referencia)
    # Os domingos entram como VALUES literais, e nao como parametros, porque sao
    # gerados aqui a partir de um date — nunca chegam do usuario. semanas_do_mes
    # so' produz "AAAA-MM-DD" vindo de datetime.date, entao nao ha texto de fora
    # nesta string. O turma_id, esse sim, continua parametrizado.
    valores = ",".join(f"('{domingo}')" for domingo in domingos)
    filtro = "WHERE a.turma_id = ?" if turma_id is not None else ""
    parametros = (turma_id,) if turma_id is not None else ()
    if professor_id is not None:
        filtro = (filtro + " AND" if filtro else "WHERE") + " a.professor_id = ?"
        parametros += (professor_id,)

    sql = f"""
        WITH semanas(domingo) AS (VALUES {valores})
        SELECT s.domingo, a.id, a.turma_id, t.nome AS turma_nome, a.dia_semana,
               a.hora_inicio, a.hora_fim, ac.plano AS plano,
               a.materia_id, m.nome AS materia_nome, m.cor AS materia_cor,
               an.nome AS anexo_nome, an.tipo AS anexo_tipo,
               an.tamanho AS anexo_tamanho, an.url AS anexo_url
          FROM semanas s
          CROSS JOIN aulas a
          JOIN turmas t ON t.id = a.turma_id
          LEFT JOIN materias m ON m.id = a.materia_id
          LEFT JOIN aula_conteudos ac
                 ON ac.aula_id = a.id
                AND ac.data = date(s.domingo, '+' || a.dia_semana || ' days')
          LEFT JOIN aula_anexos an
                 ON an.aula_id = a.id
                AND an.data = date(s.domingo, '+' || a.dia_semana || ' days')
          {filtro}
      ORDER BY s.domingo, a.dia_semana, a.hora_inicio, t.nome
    """

    gerenciador = get_connection() if conn is None else contextlib.nullcontext(conn)
    with gerenciador as conn:
        linhas = conn.execute(sql, parametros).fetchall()

    # Cada semana nasce com os 7 dias vazios, e nao a partir do que voltou: dia
    # sem aula tem que aparecer como coluna vazia, e semana inteira sem aula
    # nenhuma nao pode sumir do bloco (a tela desalinharia entre os meses).
    por_semana = {
        domingo: {dia: [] for dia in range(7)} for domingo in domingos
    }
    for linha in linhas:
        aula = _montar_aula_da_grade(linha)
        # `domingo` e' coluna de AGRUPAMENTO, nao dado da aula, e
        # _montar_aula_da_grade copia a linha inteira. Sem tirar aqui, cada aula
        # sairia com um campo a mais que a rota da semana nao tem — a tela
        # receberia dois formatos pro mesmo objeto.
        semana_da_linha = aula.pop("domingo")
        por_semana[semana_da_linha][aula["dia_semana"]].append(aula)

    return {
        "referencia": (_como_data(referencia) or datetime.date.today()).isoformat(),
        "turma_id": turma_id,
        "semanas": [
            {
                "domingo": domingo,
                "dias": [
                    {
                        "dia_semana": dia,
                        "dia_semana_nome": DIAS_SEMANA[dia],
                        "aulas": por_semana[domingo][dia],
                    }
                    for dia in range(7)
                ],
            }
            for domingo in domingos
        ],
    }


# Rotulo das sessoes que rodaram sem aula da grade vinculada (camera ligada na
# mao). NAO e' caso de borda: no banco real a maioria das sessoes e' assim, e
# descartar essas horas faria o donut somar menos que o total de aulas exibido.
MATERIA_NAO_INFORMADA = "sem materia"


def montar_visao_geral(conn=None, semana=None, professor_id=None):
    """Estado "Todas as turmas" da tela Minhas Aulas — os numeros do topo.

    Rota gorda: devolve tudo numa requisicao (numeros + semana + lembretes).

    `semana` so' atravessa daqui pra montar_semana_do_professor, pra escolher de
    qual encontro vem plano e anexo. Os NUMEROS do topo (horas em sala, aulas
    por materia) sao historicos e nao olham semana nenhuma — e' o que permitiu
    separa-los em montar_numeros_gerais, que a tela cacheia.

    Esta funcao CONTINUA existindo, e nao virou soma de duas chamadas do lado do
    site, porque ela junta as duas leituras numa conexao so'. Contra o Turso,
    abrir conexao e' uma viagem de rede (~1,1s): quem precisa das duas metades de
    uma vez paga menos vindo por aqui.
    """
    # conn de fora: a rota /visao-geral abre UMA conexao e passa a mesma pra ca'
    # e pra lembretes.listar. Ver o comentario la'.
    gerenciador = get_connection() if conn is None else contextlib.nullcontext(conn)
    with gerenciador as conn:
        numeros = montar_numeros_gerais(conn=conn, professor_id=professor_id)
        # A MESMA conexao, e nao uma nova: esta linha roda dentro do `with`.
        numeros["semana"] = montar_semana_do_professor(
            conn=conn, semana=semana, professor_id=professor_id
        )
    return numeros


def montar_numeros_gerais(conn=None, professor_id=None):
    """Os numeros do topo da tela Minhas Aulas, SEM a grade da semana.

    POR QUE E' UMA FUNCAO SEPARADA (medido em 05/09/2026 contra o Turso real):
    estes numeros sao HISTORICOS — nenhum deles olha semana nenhuma. Mas a tela
    os buscava junto com a grade, e trocar de semana nas setas repagava os tres
    comandos deles pra receber exatamente o mesmo numero:

        COUNT(*) FROM alunos                       1,13s
        COUNT(*) FROM turmas                       0,93s
        sessoes + materias (donut, horas em sala)  1,03s
        ------------------------------------------------
        a grade, o unico que muda com a semana     0,91s

    3,0s dos 3,9s eram desperdicio por clique. Separados, o front cacheia esta
    metade (que quase nunca muda) e busca so' a grade a cada semana.

    As duas armadilhas do banco real continuam tratadas aqui, com o mesmo
    principio — o numero exibido nunca pode ser inventado nem silenciosamente
    incompleto:

    1. HORAS EM SALA so' conta sessao ENCERRADA. Sessao orfa (encerrada_em NULL
       porque o processo morreu) nao vira zero nem "ate' agora": ela SAI da conta.
       Contar "ate' agora" faria uma sessao esquecida de tres dias atras somar 72
       horas de aula. `sessoes_em_aberto` sai no retorno pra tela poder dizer que
       o numero exclui algo, em vez de mentir por omissao.

    2. AULAS POR MATERIA (o donut) conta sessao sem aula vinculada numa fatia
       MATERIA_NAO_INFORMADA, nunca a descarta. Descartar faria as fatias somarem
       menos que o total de aulas logo acima, no mesmo cartao.

    `professor_id` (papeis, 03/10/2026): alunos e turmas viram os das turmas onde
    ele da' aula, e as sessoes, as de que ele e' dono. None = a escola inteira.
    """
    gerenciador = get_connection() if conn is None else contextlib.nullcontext(conn)
    with gerenciador as conn:
        if professor_id is None:
            total_alunos = conn.execute("SELECT COUNT(*) AS n FROM alunos").fetchone()["n"]
            total_turmas = conn.execute("SELECT COUNT(*) AS n FROM turmas").fetchone()["n"]
        else:
            turmas_dele = "SELECT turma_id FROM aulas WHERE professor_id = ?"
            total_alunos = conn.execute(
                f"SELECT COUNT(*) AS n FROM alunos WHERE turma_id IN ({turmas_dele})",
                (professor_id,),
            ).fetchone()["n"]
            total_turmas = conn.execute(
                f"SELECT COUNT(*) AS n FROM turmas WHERE id IN ({turmas_dele})",
                (professor_id,),
            ).fetchone()["n"]

        # LEFT JOIN ate' materias: a sessao pode nao ter aula, e a aula pode nao
        # ter materia. Os dois caminhos caem em MATERIA_NAO_INFORMADA.
        filtro, extra = _filtro_do_professor_na_sessao(professor_id)
        linhas = conn.execute(
            """
            SELECT s.iniciada_em, s.encerrada_em, m.nome AS materia_nome
            FROM sessoes s
            LEFT JOIN aulas a ON a.id = s.aula_id
            LEFT JOIN materias m ON m.id = a.materia_id
            """
            + (" WHERE 1 = 1" + filtro if filtro else ""),
            extra,
        ).fetchall()

    por_materia = {}
    segundos_totais = 0
    sessoes_em_aberto = 0
    for linha in linhas:
        nome = linha["materia_nome"] or MATERIA_NAO_INFORMADA
        por_materia[nome] = por_materia.get(nome, 0) + 1

        if linha["encerrada_em"] is None:
            sessoes_em_aberto += 1
            continue
        inicio = _para_datetime(linha["iniciada_em"])
        fim = _para_datetime(linha["encerrada_em"])
        duracao = (fim - inicio).total_seconds()
        # Duracao negativa so' aparece com relogio alterado entre inicio e fim.
        # Somar um numero negativo encolheria o total sem nenhum aviso.
        if duracao > 0:
            segundos_totais += duracao

    aulas_por_materia = [
        {"materia": nome, "total": total}
        for nome, total in sorted(por_materia.items(), key=lambda par: -par[1])
    ]

    return {
        "total_aulas": len(linhas),
        "total_alunos": total_alunos,
        "total_turmas": total_turmas,
        "total_materias": len([n for n in por_materia if n != MATERIA_NAO_INFORMADA]),
        "aulas_por_materia": aulas_por_materia,
        "horas_em_sala": round(segundos_totais / 3600, 1),
        "sessoes_em_aberto": sessoes_em_aberto,
    }


def montar_chamada_da_sessao(sessao_id):
    """Tela "Fazer Chamada": resumo + comparativo + lista de alunos com frequencia.

    A coluna por aluno e' FREQUENCIA (presenca historica, dado individual
    permitido) — nunca engajamento por aluno, que o projeto proibe vincular a
    uma pessoa (as telas do Figma usaram o nome errado; decidido em 17/07/2026
    que a coluna vira Frequencia).
    """
    sessao = _buscar_sessao_com_turma(sessao_id)
    if sessao is None:
        return None

    linhas = buscar_chamada_da_sessao(sessao_id)
    total = len(linhas)
    presentes = sum(1 for l in linhas if l["presente"] == 1)
    detectados = sum(1 for l in linhas if l["detectado_automaticamente"] == 1)
    presenca_pct = round(100.0 * presentes / total, 1) if total else None

    alunos = []
    for linha in linhas:
        aluno = dict(linha)
        aluno["frequencia_pct"] = _frequencia_historica_do_aluno(linha["ra"])
        alunos.append(aluno)

    return {
        "sessao": {
            "id": sessao["id"],
            "turma": sessao["turma_nome"],
            # Horario e materia da AULA da sessao — mesmas chaves do card de
            # "Minhas Aulas" (hora_inicio/hora_fim/materia), pro site ter um
            # vocabulario so'. As tres chaves SEMPRE existem: vem None quando a
            # sessao nao tem aula (camera ligada na mao, ou aula excluida depois).
            "hora_inicio": sessao["hora_inicio"],
            "hora_fim": sessao["hora_fim"],
            "materia": sessao["materia_nome"],
            "iniciada_em": sessao["iniciada_em"],
            "encerrada_em": sessao["encerrada_em"],
        },
        "resumo": {
            "total": total,
            "presentes": presentes,
            "ausentes": total - presentes,
            "detectados_automaticamente": detectados,
            "presenca_pct": presenca_pct,
        },
        "comparativo": {
            "hoje_pct": presenca_pct,
            "media_historica_pct": _media_presenca_historica_da_turma(
                sessao["turma_id"], sessao_id
            ),
        },
        "alunos": alunos,
    }


def montar_relatorio_da_sessao(sessao_id):
    """Tela "Relatorios": visao geral completa de uma aula (encerrada ou em curso).

    Junta os insights gravados (recomendacoes, janelas de queda, comparativo)
    com os calculos feitos na hora a partir das leituras cruas (linha do tempo,
    pico/queda pontuais, tempo de foco, engajamento medio) — assim a tela
    funciona tambem durante a aula, quando os insights ainda nao existem.
    Campos sem dado vem None/lista vazia; o site decide como exibir.
    """
    sessao = _buscar_sessao_com_turma(sessao_id)
    if sessao is None:
        return None

    # Um "agora" so' pra toda a montagem: chamar _fim_da_sessao duas vezes numa
    # sessao em curso daria instantes diferentes, e a faixa do grafico poderia
    # terminar depois da ultima leitura.
    fim_em = _fim_da_sessao(sessao)
    leituras = buscar_engajamento_da_sessao(
        sessao["sala_id"], sessao["iniciada_em"], fim_em
    )
    pontos = agrupar_atencao_por_minuto(leituras, sessao["iniciada_em"])
    pico, queda = pico_e_queda_de_atencao(pontos)

    # So' entram as leituras em que alguem foi detectado. Leitura vazia ({}) e'
    # sala sem ninguem — no divisor ela derruba o engajamento como se a turma
    # estivesse desatenta (ver analytics/insights.py:_leituras_com_gente).
    leituras_com_gente = [
        l for l in leituras if json.loads(l["percentuais_json"])
    ]
    engajamento_medio_pct = None
    incerteza_pct = None
    if leituras_com_gente:
        percentuais = [json.loads(l["percentuais_json"]) for l in leituras_com_gente]
        soma_atencao = sum(p.get("atento", 0.0) for p in percentuais)
        engajamento_medio_pct = round(100.0 * soma_atencao / len(percentuais))
        # Quanto do tempo observado o modelo viu alguem e NAO soube classificar
        # (confianca abaixo de LIMIAR_CONFIANCA_CLASSIFICADOR, ou pose que nao
        # deu pra ler). Nao entra no engajamento — entra ao lado dele, pra o
        # professor saber o quanto o numero se sustenta.
        soma_incerta = sum(p.get("indeterminado", 0.0) for p in percentuais)
        incerteza_pct = round(100.0 * soma_incerta / len(percentuais))

    # Cobertura = fracao do tempo em que havia alguem na sala pra medir. Sala
    # vazia nao e' desatencao (ver analytics/insights.py:_leituras_com_gente):
    # e' ausencia de medicao, e 45% medido em 20% da aula nao vale o mesmo que
    # 45% medido na aula inteira. None quando nao houve leitura alguma —
    # cobertura desconhecida e' diferente de cobertura zero.
    cobertura_pct = (
        round(100.0 * len(leituras_com_gente) / len(leituras)) if leituras else None
    )

    insights = buscar_insights_da_sessao(sessao_id)

    # Variacao vs historico em pontos percentuais de ATENCAO: o comparativo
    # gravado mede desatencao, entao o sinal inverte (menos desatencao que o
    # historico = variacao positiva de engajamento).
    variacao_pct = None
    comparativo = insights.get("comparativo_sessoes")
    if comparativo is not None and comparativo["desatencao_media_historica"] is not None:
        variacao_pct = round(
            100.0
            * (
                comparativo["desatencao_media_historica"]
                - comparativo["desatencao_media_sessao"]
            )
        )

    recomendacao = insights.get("recomendacao")
    queda_gravada = insights.get("queda_atencao")
    feed = []
    if queda_gravada is not None:
        for janela in queda_gravada["janelas"]:
            pico_desatencao_pct = round(100.0 * janela["pico"])
            feed.append(
                {
                    "tipo": "queda_atencao",
                    "titulo": "Dispersão detectada",
                    "minuto_inicio": janela["minuto_inicio"],
                    "minuto_fim": janela["minuto_fim"],
                    "pico_desatencao_pct": pico_desatencao_pct,
                    "descricao": (
                        # Janela de um minuto so' diz "No minuto 15": "Entre os
                        # minutos 15 e 15" saia no relatorio real (01/10/2026).
                        (
                            f"No minuto {janela['minuto_inicio']}"
                            if janela["minuto_inicio"] == janela["minuto_fim"]
                            else f"Entre os minutos {janela['minuto_inicio']} e "
                            f"{janela['minuto_fim']}"
                        )
                        + f", até {pico_desatencao_pct}% da turma dispersa."
                    ),
                }
            )

    # Trocas de modo (ver cupcam/modos.py). Sem elas, um trecho da aula sem
    # engajamento parece dado faltando; com elas o professor le' "das 14h30 as
    # 15h a turma estava em Descanso" e entende o vao.
    #
    # O modo Aula NAO entra: e' o padrao e mediu tudo normalmente, entao
    # anuncia-lo so' encheria o feed de ruido. Aparecem as trocas PARA modos que
    # nao medem atencao — que sao as que explicam a ausencia de dado.
    #
    # Os MESMOS periodos saem duas vezes, com papeis diferentes: aqui como texto
    # pro feed, e em "periodos_sem_medicao" (abaixo) como minutos pro grafico
    # marcar a faixa. Uma leitura do banco so' alimenta os dois.
    periodos_de_modo = [dict(linha) for linha in listar_modos_da_sessao(sessao_id)]
    for periodo in periodos_de_modo:
        if modos.grava_engajamento(periodo["modo"]):
            continue
        rotulo = modos.DESCRICOES[periodo["modo"]]["rotulo"]
        inicio_hhmm = _para_datetime(periodo["iniciado_em"]).strftime("%H:%M")
        # Modo ainda em aberto: nao ha hora de fim pra dizer, entao o texto muda
        # de tempo em vez de mostrar um intervalo pela metade.
        if periodo["encerrado_em"] is None:
            descricao = f"Desde as {inicio_hhmm} a atenção não está sendo medida."
        else:
            fim_hhmm = _para_datetime(periodo["encerrado_em"]).strftime("%H:%M")
            descricao = (
                f"Das {inicio_hhmm} às {fim_hhmm} a atenção não foi medida."
            )
        feed.append(
            {
                "tipo": f"modo_{periodo['modo']}",
                "titulo": f"Modo {rotulo} ativado",
                # Timestamps crus: o site formata a hora no fuso/locale dele,
                # como ja faz com iniciada_em/encerrada_em da sessao.
                "iniciado_em": periodo["iniciado_em"],
                "encerrado_em": periodo["encerrado_em"],
                "descricao": descricao,
            }
        )

    chamada = montar_chamada_da_sessao(sessao_id)

    return {
        "sessao": {
            "id": sessao["id"],
            "turma": sessao["turma_nome"],
            # Mesmas chaves do card de "Minhas Aulas" e da tela de chamada
            # (hora_inicio/hora_fim/materia) — um vocabulario so' pro site. As
            # tres SEMPRE existem, com None quando a sessao nao tem aula.
            "hora_inicio": sessao["hora_inicio"],
            "hora_fim": sessao["hora_fim"],
            "materia": sessao["materia_nome"],
            "iniciada_em": sessao["iniciada_em"],
            "encerrada_em": sessao["encerrada_em"],
            "em_andamento": sessao["encerrada_em"] is None,
        },
        "engajamento_medio_pct": engajamento_medio_pct,
        # Confiabilidade do numero acima, pra tela mostrar ao lado dele.
        "leitura": {
            "cobertura_pct": cobertura_pct,
            "incerteza_pct": incerteza_pct,
            "leituras_uteis": len(leituras_com_gente),
            "leituras_totais": len(leituras),
        },
        "variacao_vs_historico_pct": variacao_pct,
        "pico_atencao": pico,
        "queda_atencao": queda,
        "tempo_foco_minutos": tempo_de_foco_minutos(pontos) if pontos else None,
        "presenca": {
            "detectados": chamada["resumo"]["detectados_automaticamente"],
            "presentes": chamada["resumo"]["presentes"],
            "total": chamada["resumo"]["total"],
            "pct": chamada["resumo"]["presenca_pct"],
            "ausentes": chamada["resumo"]["ausentes"],
        },
        "linha_do_tempo": pontos,
        # Vao da linha do tempo, em minutos, pro grafico marcar a faixa e cortar
        # a curva em vez de ligar os pontos por cima do trecho nao medido.
        "periodos_sem_medicao": montar_periodos_sem_medicao(
            periodos_de_modo, sessao["iniciada_em"], fim_em
        ),
        "recomendacoes": recomendacao["recomendacoes"] if recomendacao else [],
        "feed_insights": feed,
        "chamada": chamada["alunos"],
    }


def montar_estatisticas_da_turma(turma_id, professor_id=None):
    """Numeros agregados de uma turma: aulas, alunos, periodo e frequencia.

    So' os numeros que o CUPCAM realmente tem — o chat de I.A. em si e' de
    outro servico, fora deste repositorio.

    `frequencia_media_pct` e' presenca COLETIVA (presencas / registros de
    chamada da turma), acompanhada das duas contagens cruas pro site poder
    escrever "25 presencas em 58". Nao e' engajamento e nao carrega RA: e' o
    mesmo dado da tela de Chamada, agregado. Vem `None` quando a turma nunca
    teve chamada — 0.0 diria "todo mundo faltou".

    `frequencia_por_aula` e' a mesma medida por sessao, em ordem cronologica,
    pras barrinhas do card. Sessao sem nenhum registro de chamada nao entra na
    lista: uma barra a zero leria como "ninguem veio" onde nada foi medido.

    `professor_id` (papeis, 03/10/2026): so' as sessoes de que ele e' dono. Os
    alunos continuam sendo os da turma inteira (sao dele tambem).
    """
    # QUATRO CONSULTAS VIRARAM UMA (22/08/2026).
    #
    # Elas eram independentes entre si e cada uma custava uma ida ao banco. Em
    # arquivo local isso nao aparecia; contra o Turso um comando custa ~1,8 s
    # desta maquina — quase tudo handshake TLS, ja' que o cliente
    # `turso-serverless` abre conexao HTTP nova a cada comando (`urlopen`, sem
    # keep-alive). Ate um `SELECT 1` leva esse tempo, medido.
    #
    # Como o custo e' por COMANDO e nao por volume, juntar em subconsultas
    # escalares troca 4 viagens por 1. O `frequencia_por_aula` fica de fora
    # porque devolve varias linhas, e nao um valor.
    #
    # `turma_existe` e' o que distingue turma inexistente (404) de turma sem
    # nada cadastrado: sem essa coluna, as contagens viriam zero nos dois casos
    # e a rota devolveria 200 para uma turma que nao existe.
    # De onde vem as sessoes: a tabela inteira, ou so' as do professor. Sem
    # filtro o texto do SQL fica identico ao de antes dos papeis.
    if professor_id is None:
        fonte, parametros_extra = "sessoes", {}
    else:
        fonte = (
            "(SELECT s.* FROM sessoes s LEFT JOIN aulas a ON a.id = s.aula_id "
            f"WHERE {_DONO_DA_SESSAO} = :professor)"
        )
        parametros_extra = {"professor": professor_id}
    with get_connection() as conn:
        resumo = conn.execute(
            f"""
            SELECT
              (SELECT nome FROM turmas WHERE id = :turma) AS turma_nome,
              (SELECT COUNT(*) FROM turmas WHERE id = :turma) AS turma_existe,
              (SELECT COUNT(*) FROM {fonte} WHERE turma_id = :turma) AS aulas_n,
              (SELECT MIN(iniciada_em) FROM {fonte} WHERE turma_id = :turma) AS primeira,
              (SELECT MAX(iniciada_em) FROM {fonte} WHERE turma_id = :turma) AS ultima,
              (SELECT COUNT(*) FROM alunos WHERE turma_id = :turma) AS alunos_n,
              -- Frequencia da TURMA: presencas sobre registros de chamada,
              -- somando todas as sessoes. E' presenca agregada, nao
              -- engajamento por aluno — o RA nao sai daqui, so' as contagens.
              --
              -- JOIN por sessao (e nao por aluno_ra -> alunos.turma_id) de
              -- proposito: aluno que mudou de turma depois deixaria o
              -- historico dele migrar junto, mudando a frequencia de duas
              -- turmas de uma vez. A sessao diz em qual turma aquela chamada
              -- aconteceu, e isso nao muda.
              (SELECT COUNT(*)
                 FROM chamada c JOIN {fonte} s ON s.id = c.sessao_id
                WHERE s.turma_id = :turma) AS registros,
              (SELECT COALESCE(SUM(c.presente), 0)
                 FROM chamada c JOIN {fonte} s ON s.id = c.sessao_id
                WHERE s.turma_id = :turma) AS presencas
            """,
            {"turma": turma_id, **parametros_extra},
        ).fetchone()

        if not resumo["turma_existe"]:
            return None

        turma = {"id": turma_id, "nome": resumo["turma_nome"]}
        aulas = {
            "n": resumo["aulas_n"],
            "primeira": resumo["primeira"],
            "ultima": resumo["ultima"],
        }
        alunos = {"n": resumo["alunos_n"]}
        presenca = {
            "registros": resumo["registros"],
            "presencas": resumo["presencas"],
        }
        # Frequencia POR AULA, pras barrinhas do card: uma barra por sessao,
        # da mais antiga a mais recente. Sessao sem chamada nenhuma fica de
        # fora (o HAVING) — barra vazia leria como "ninguem veio".
        por_aula = conn.execute(
            f"""
            SELECT s.id AS sessao_id,
                   s.iniciada_em AS data,
                   COUNT(c.id) AS registros,
                   COALESCE(SUM(c.presente), 0) AS presencas
            FROM {fonte} s
            JOIN chamada c ON c.sessao_id = s.id
            WHERE s.turma_id = :turma
            GROUP BY s.id
            HAVING COUNT(c.id) > 0
            ORDER BY s.iniciada_em
            """,
            {"turma": turma_id, **parametros_extra},
        ).fetchall()

    registros = presenca["registros"]
    presencas = presenca["presencas"]
    # None, e nao 0.0, quando nunca houve chamada: zero afirmaria "a turma
    # inteira faltou", quando o fato e' que nada foi medido.
    frequencia_pct = round(100.0 * presencas / registros, 1) if registros else None

    return {
        "turma": {"id": turma["id"], "nome": turma["nome"]},
        "aulas_monitoradas": aulas["n"],
        "alunos_analisados": alunos["n"],
        "primeira_sessao": aulas["primeira"],
        "ultima_sessao": aulas["ultima"],
        "frequencia_media_pct": frequencia_pct,
        "presencas_registradas": presencas,
        "chamadas_registradas": registros,
        "frequencia_por_aula": [
            {
                "sessao_id": linha["sessao_id"],
                "data": linha["data"],
                "frequencia_pct": round(
                    100.0 * linha["presencas"] / linha["registros"], 1
                ),
            }
            for linha in por_aula
        ],
    }


def montar_visao_admin():
    """Tela "Administracao": todas as turmas + todos os alunos numa requisicao so'.

    turmas vem {id, nome, sala_id, total_alunos} — total_alunos por COUNT via
    LEFT JOIN, pra turma sem aluno nenhum aparecer com 0 em vez de sumir. A agenda
    NAO vem aqui: a turma perdeu dia/horario nesta feature e uma turma tem N aulas,
    entao juntar com aulas duplicaria a linha da turma e inflaria o COUNT de alunos.
    O site pede a grade de uma turma por listar_aulas_da_turma quando precisa.
    alunos vem achatado (todas as turmas juntas) com turma_id pro site agrupar
    como quiser. Ambas as listas ordenadas por nome. Banco vazio nao e' erro:
    devolve listas vazias e totais 0.
    """
    with get_connection() as conn:
        linhas_turmas = conn.execute(
            """
            SELECT t.id AS id,
                   t.nome AS nome,
                   t.sala_id AS sala_id,
                   COUNT(a.ra) AS total_alunos
            FROM turmas t
            LEFT JOIN alunos a ON a.turma_id = t.id
            GROUP BY t.id
            ORDER BY t.nome
            """
        ).fetchall()
        linhas_alunos = conn.execute(
            """
            SELECT a.ra AS ra,
                   a.nome AS nome,
                   a.turma_id AS turma_id,
                   CASE WHEN f.aluno_ra IS NULL THEN 0 ELSE 1 END AS tem_reconhecimento
            FROM alunos a
            LEFT JOIN faces_cadastradas f ON f.aluno_ra = a.ra
            ORDER BY a.nome
            """
        ).fetchall()

    # Sem traducao de dia_semana aqui: quem tem dia da semana agora e' a aula, e
    # listar_aulas_da_turma ja devolve dia_semana_nome pronto.
    turmas = [dict(linha) for linha in linhas_turmas]

    alunos = []
    for linha in linhas_alunos:
        aluno = dict(linha)
        aluno["tem_reconhecimento"] = bool(aluno["tem_reconhecimento"])
        alunos.append(aluno)

    return {
        "turmas": turmas,
        "alunos": alunos,
        "totais": {"turmas": len(turmas), "alunos": len(alunos)},
    }


def montar_panorama_coordenacao():
    """Tela "Coordenacao": estado de CADASTRO da escola, numa requisicao so'.

    Substitui o antigo padrao de chamar montar_estatisticas_da_turma uma vez
    por turma: com 30 turmas seriam 31 requisicoes por carregamento. Aqui sao
    3 consultas agregadas, independente do tamanho da escola.

    ⚠️ ESTA E' A TELA DA COORDENACAO — o CLAUDE.md tem regras duras pra ela, e
    elas moldaram este retorno:

    1. **Nunca vigiar aluno.** Nada aqui e' identificavel: sem RA, sem nome de
       aluno. O que falta de cadastro vem como CONTAGEM ("5 alunos sem
       reconhecimento"), nunca como lista de quem. A lista de alunos continua
       em montar_visao_admin, que e' a tela de cadastro — la o RA e' o proprio
       dado sendo editado, e o professor/coordenador esta cadastrando aquele
       aluno de proposito.

    2. **Nunca vigiar professor.** Cada turma tem um professor atras, entao
       qualquer leitura de desempenho por turma e' leitura sobre ele. Por isso:
       as turmas saem em ordem ALFABETICA (nunca por frequencia — ordenar seria
       ranquear), e frequencia baixa NUNCA vira pendencia. As pendencias sao
       todas de configuracao ("falta cadastrar") ou operacao ("camera ficou
       ligada"), nunca de desempenho.

    3. **Sem engajamento, transcricao ou conteudo de aula.** As tres sao
       proibidas em tela de coordenacao pelo CLAUDE.md. `frequencia_media_pct`
       e' presenca agregada da turma — o mesmo dado da tela de Chamada, que o
       projeto ja trata como legitimo — e vem por decisao explicita do usuario
       em 16/08/2026, sem cor semaforica e sem comparacao.

    Ha teste travando cada um desses tres pontos em tests/test_consultas.py.
    """
    with get_connection() as conn:
        # Uma linha por turma. Os LEFT JOIN sao subconsultas correlacionadas e
        # nao JOINs diretos de proposito: juntar alunos + aulas + sessoes na
        # mesma query multiplicaria as linhas entre si (2 alunos x 3 aulas = 6),
        # inflando toda contagem. Cada subconsulta conta o seu, isolada.
        linhas_turmas = conn.execute(
            """
            SELECT t.id AS id,
                   t.nome AS nome,
                   t.sala_id AS sala_id,
                   (SELECT COUNT(*) FROM alunos a WHERE a.turma_id = t.id)
                       AS total_alunos,
                   (SELECT COUNT(*) FROM aulas au WHERE au.turma_id = t.id)
                       AS aulas_na_grade,
                   (SELECT COUNT(*) FROM sessoes s WHERE s.turma_id = t.id)
                       AS sessoes_monitoradas,
                   (SELECT COUNT(*) FROM chamada c
                      JOIN sessoes s ON s.id = c.sessao_id
                     WHERE s.turma_id = t.id) AS registros_chamada,
                   (SELECT COALESCE(SUM(c.presente), 0) FROM chamada c
                      JOIN sessoes s ON s.id = c.sessao_id
                     WHERE s.turma_id = t.id) AS presencas,
                   (SELECT MAX(s.iniciada_em) FROM sessoes s WHERE s.turma_id = t.id)
                       AS ultima_sessao
            FROM turmas t
            ORDER BY t.nome
            """
        ).fetchall()

        # Contagens da escola inteira. Uma consulta so' com subselects: sao
        # todos COUNT sobre tabelas pequenas, e agrupar evita 6 idas ao banco.
        totais = conn.execute(
            """
            SELECT (SELECT COUNT(*) FROM turmas) AS turmas,
                   (SELECT COUNT(*) FROM alunos) AS alunos,
                   (SELECT COUNT(*) FROM materias) AS materias,
                   (SELECT COUNT(*) FROM aulas) AS aulas_na_grade,
                   (SELECT COUNT(*) FROM sessoes) AS sessoes_monitoradas,
                   (SELECT COUNT(*) FROM sessoes WHERE encerrada_em IS NULL)
                       AS sessoes_em_aberto,
                   (SELECT COUNT(*) FROM aulas WHERE materia_id IS NULL)
                       AS aulas_sem_materia,
                   (SELECT COUNT(*) FROM alunos a
                     WHERE NOT EXISTS (SELECT 1 FROM faces_cadastradas f
                                        WHERE f.aluno_ra = a.ra))
                       AS alunos_sem_reconhecimento
            """
        ).fetchone()

    turmas = []
    for linha in linhas_turmas:
        registros = linha["registros_chamada"]
        turmas.append(
            {
                "id": linha["id"],
                "nome": linha["nome"],
                "sala_id": linha["sala_id"],
                "total_alunos": linha["total_alunos"],
                "aulas_na_grade": linha["aulas_na_grade"],
                "sessoes_monitoradas": linha["sessoes_monitoradas"],
                "ultima_sessao": linha["ultima_sessao"],
                # None, e nao 0.0, quando nunca houve chamada — mesma regra de
                # montar_estatisticas_da_turma: zero afirmaria "todo mundo
                # faltou" onde nada foi medido.
                "frequencia_media_pct": (
                    round(100.0 * linha["presencas"] / registros, 1) if registros else None
                ),
            }
        )

    return {
        "turmas": turmas,
        "pendencias": _montar_pendencias_coordenacao(turmas, totais),
        "totais": {
            "turmas": totais["turmas"],
            "alunos": totais["alunos"],
            "materias": totais["materias"],
            "aulas_na_grade": totais["aulas_na_grade"],
            "sessoes_monitoradas": totais["sessoes_monitoradas"],
            "sessoes_em_aberto": totais["sessoes_em_aberto"],
        },
    }


def _montar_pendencias_coordenacao(turmas, totais):
    """O que falta CONFIGURAR pro sistema funcionar — nunca um juizo de valor.

    A distincao e' a razao de ser desta funcao: "21TC nao tem aluno cadastrado"
    e' um fato sobre o sistema, que alguem resolve clicando; "21TC tem
    frequencia baixa" seria uma avaliacao do professor daquela turma, que o
    CLAUDE.md proibe. So' o primeiro tipo entra aqui.

    As pendencias por turma vem com `turma_id` porque a tela oferece a acao que
    resolve ("cadastrar alunos" abre o modal ja naquela turma). As agregadas
    (materia, reconhecimento, sessao aberta) vem so' com `total`: nomear as
    turmas nelas as transformaria numa lista de "turmas mal configuradas", que
    e' de novo a leitura que estamos evitando.
    """
    pendencias = []

    # Por turma, na mesma ordem alfabetica da lista — nunca reordenadas por
    # gravidade, pelo mesmo motivo que a lista de turmas nao e' ordenada por
    # frequencia.
    for turma in turmas:
        if turma["total_alunos"] == 0:
            pendencias.append(
                {
                    "tipo": "turma_sem_aluno",
                    "turma_id": turma["id"],
                    "turma_nome": turma["nome"],
                    # A camera roda e nao tem a quem reconhecer: a turma existe,
                    # a sessao acontece, e a chamada sai vazia.
                    "sessoes_monitoradas": turma["sessoes_monitoradas"],
                }
            )
        if turma["aulas_na_grade"] == 0:
            pendencias.append(
                {
                    "tipo": "turma_sem_grade",
                    "turma_id": turma["id"],
                    "turma_nome": turma["nome"],
                }
            )

    # Agregadas: contagem, sem apontar turma nem aluno.
    if totais["aulas_sem_materia"]:
        pendencias.append(
            {"tipo": "aulas_sem_materia", "total": totais["aulas_sem_materia"]}
        )
    if totais["alunos_sem_reconhecimento"]:
        pendencias.append(
            {
                "tipo": "alunos_sem_reconhecimento",
                "total": totais["alunos_sem_reconhecimento"],
            }
        )
    if totais["sessoes_em_aberto"]:
        pendencias.append(
            {"tipo": "sessoes_em_aberto", "total": totais["sessoes_em_aberto"]}
        )

    return pendencias


def aluno_existe(ra):
    """Diz se o RA esta cadastrado. Consulta barata pra rota decidir 404 antes de
    trabalho caro (gerar embedding custa ~0.3-0.5s de insightface)."""
    with get_connection() as conn:
        return conn.execute("SELECT 1 FROM alunos WHERE ra = ?", (ra,)).fetchone() is not None


def buscar_thumb_do_aluno(ra):
    """Devolve os bytes da miniatura do aluno, ou None se ele nao existe ou nao tem foto."""
    with get_connection() as conn:
        linha = conn.execute("SELECT foto_thumb FROM alunos WHERE ra = ?", (ra,)).fetchone()
    if linha is None:
        return None
    return linha["foto_thumb"]


def montar_transcricao_da_sessao(sessao_id):
    """Transcricao da aula com turma/materia/data, ou None se nao houver.

    Junta a identificacao da aula porque o chat precisa dela no prompt: "de que
    aula estamos falando" muda a resposta. None cobre os dois casos — sessao
    inexistente e sessao sem audio — e o site trata os dois igual: nao ha
    transcricao pra mostrar.
    """
    sessao = _buscar_sessao_com_turma(sessao_id)
    if sessao is None:
        return None

    transcricao = buscar_transcricao_da_sessao(sessao_id)
    if transcricao is None:
        return None

    estado, erro = _estado_efetivo(transcricao)

    return {
        "sessao_id": sessao_id,
        "turma": sessao["turma_nome"],
        "materia": sessao["materia_nome"],
        "data": sessao["iniciada_em"],
        "texto": transcricao["texto"],
        "modelo": transcricao["modelo"],
        "duracao_seg": transcricao["duracao_seg"],
        "gerada_em": transcricao["gerada_em"],
        "expira_em": transcricao["expira_em"],
        "estado": estado,
        "erro": erro,
        "trechos": transcricao["trechos"],
        # Bloco pronto pro prompt ligando a fala do professor a' atencao da
        # turma. Sempre presente: quando o cruzamento nao e' possivel, ele
        # carrega a frase que diz isso — o modelo precisa saber que o dado nao
        # existe, senao preenche a lacuna com suposicao.
        "atencao_na_fala": cruzamento.formatar_para_prompt(
            cruzamento.cruzar_fala_e_atencao(sessao_id)
        ),
    }


def montar_continuidade_da_turma(turma_id, limite=20, professor_id=None):
    """Tela "Onde parei nesta turma?" (feature D): historico do conteudo dado.

    Devolve SO' o que esta no banco. O paragrafo costurado pela IA e' juntado
    pela rota, nao aqui: este modulo e' persistencia pura, e importar cupcam.ia
    inverteria a dependencia entre as camadas (hoje ia -> persistencia).

    `ultima_aula` sai repetida dentro de `aulas` de proposito. A tela destaca o
    ponto de parada no topo e lista o historico embaixo; devolver o destaque
    pronto evita o site ter que decidir qual item da lista e' "a ultima", que e'
    exatamente o tipo de regra que nao pode viver em dois lugares.

    Aulas sem conteudo registrado (fonte 'nenhuma', ou geradas sem topico,
    resumo e ate_onde) NAO sao filtradas aqui: elas contam no historico que o
    professor ve — "esta aula nao teve registro" e' informacao legitima. Quem
    filtra pro prompt e' cupcam.ia.continuidade.aulas_uteis, e as duas visoes
    sao diferentes de proposito.
    """
    turma = _buscar_turma(turma_id)
    if turma is None:
        return None

    conteudos = listar_conteudos_da_turma(turma_id, limite=limite, professor_id=professor_id)

    aulas = [
        {
            "sessao_id": item["sessao_id"],
            "data": item["sessao_iniciada_em"],
            "topicos": item["topicos"],
            "resumo": item["resumo"],
            "ate_onde": item["ate_onde"],
            "fonte": item["fonte"],
            "editado_em": item["editado_em"],
        }
        for item in conteudos
    ]

    return {
        "turma": {"id": turma["id"], "nome": turma["nome"]},
        "ultima_aula": aulas[0] if aulas else None,
        "aulas": aulas,
        "total": len(aulas),
    }


def montar_diario_da_sessao(sessao_id):
    """Tela "Diario de classe" (feature I): conteudo + presenca, pronto pra copiar.

    Junta o que a feature C registrou com a chamada que ja existia. Nao gera
    nada novo — e' por isso que nao ha IA aqui: o conteudo ja foi gerado no
    encerramento da aula, e reinterpreta-lo abriria espaco pro texto divergir do
    que esta gravado.

    Devolve os dados estruturados E o texto pronto. O texto e' o que o professor
    copia; os campos servem pra tela mostrar a mesma informacao formatada do
    jeito dela, sem ter que reanalisar a string.

    PRIVACIDADE: este e' o unico artefato que nasce pra SAIR do app, e ele
    carrega nome de aluno ausente — decisao explicita do usuario em 06/08/2026,
    registrada no CLAUDE.md. Carrega presenca e conteudo, e nada alem disso:
    nunca engajamento, nunca transcricao.
    """
    sessao = _buscar_sessao_com_turma(sessao_id)
    if sessao is None:
        return None

    conteudo = buscar_conteudo_da_sessao(sessao_id)
    chamada = buscar_chamada_da_sessao(sessao_id)

    identificacao = {
        "id": sessao["id"],
        "turma": sessao["turma_nome"],
        "materia": sessao["materia_nome"],
        "iniciada_em": sessao["iniciada_em"],
        "encerrada_em": sessao["encerrada_em"],
    }

    total = len(chamada)
    presentes = sum(1 for aluno in chamada if aluno["presente"] == 1)
    ausentes = [
        {"ra": aluno["ra"], "nome": aluno["nome"]}
        for aluno in chamada
        if aluno["presente"] != 1
    ]

    return {
        "sessao": identificacao,
        "conteudo": conteudo,
        "chamada": {
            "total": total,
            "presentes": presentes,
            "ausentes": total - presentes,
            "presenca_pct": round(100.0 * presentes / total, 1) if total else None,
            "nomes_ausentes": ausentes,
        },
        "texto": diario.montar_texto_do_diario(identificacao, conteudo, chamada),
    }


def _estado_efetivo(transcricao):
    """Estado da transcricao, tratando a que ficou presa em 'transcrevendo'.

    Devolve (estado, erro). O timeout e' DERIVADO aqui, nao gravado no banco: um
    processo lento que termine depois ainda consegue gravar seu resultado, em vez
    de encontrar a propria linha ja marcada como falha.
    """
    if transcricao["estado"] != ESTADO_TRANSCREVENDO:
        return transcricao["estado"], transcricao["erro"]

    prazo = max(
        (transcricao["duracao_seg"] or 0) * FATOR_TIMEOUT_TRANSCRICAO,
        TIMEOUT_MINIMO_TRANSCRICAO_SEG,
    )
    # gerada_em vem cru do banco: um texto corrompido/ilegivel nao pode derrubar
    # a leitura inteira do relatorio. Melhor deixar o estado como esta do que
    # inventar uma falha por causa de um timestamp que nao parseou.
    try:
        inicio = _para_datetime(transcricao["gerada_em"])
    except (ValueError, TypeError):
        return transcricao["estado"], transcricao["erro"]

    if (datetime.datetime.now() - inicio).total_seconds() > prazo:
        # A mensagem diz o que E' sabido — o prazo passou — e nao inventa a
        # causa. Ate 21/08/2026 ela afirmava "processo interrompido", que o
        # sistema nao tem como verificar: daqui nao se sabe se o processo
        # morreu, travou ou esta' apenas lento.
        #
        # Na sessao 61 ele estava VIVO e terminou pouco depois; o que atrasava
        # era a sincronizacao com a nuvem, nao a transcricao. Afirmar a causa
        # errada empurra o professor pro "Tentar de novo", que dispara um
        # SEGUNDO processo sobre o mesmo audio.
        return (
            ESTADO_FALHOU,
            "a transcricao demorou mais que o prazo previsto ({} min) e foi dada "
            "como perdida; se o processo ainda estiver rodando, o texto aparece "
            "sozinho quando ele terminar".format(round(prazo / 60)),
        )
    return transcricao["estado"], transcricao["erro"]
