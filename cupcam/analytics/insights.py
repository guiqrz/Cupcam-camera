"""Geracao dos insights coletivos e de presenca que o site mostra ao professor.

Fase 8 (Frente B). Depois que uma sessao encerra, este modulo le o que ficou
gravado no SQLite (leituras de engajamento + chamada) e produz resumos prontos
pra o site so exibir, sem recalcular nada.

Principio de privacidade do projeto (inegociavel):
- Comportamento (atento/desatento/usando_celular) e' SEMPRE coletivo. Nenhum
  insight de comportamento pode carregar um RA. As leituras de engajamento ja
  chegam anonimas do banco (nao tem coluna de aluno), entao os insights
  coletivos aqui nunca tem como vincular comportamento a uma pessoa.
- O unico dado individual permitido e' presenca/frequencia (tabela chamada),
  e so' como informacao de apoio ao professor — nunca pra punir ou ranquear.
  E' por isso que os RAs so' aparecem no insight "presenca_padrao".
"""

import datetime
import json

from cupcam.gestao.turmas import DIAS_SEMANA
from cupcam.persistencia.banco import (
    buscar_engajamento_da_sessao,
    get_connection,
    registrar_insight,
)

# --- Constantes tunaveis -----------------------------------------------------
# Ficam no topo, com o "porque" de cada valor, pra ficar facil ajustar depois de
# ver dados reais de sala sem cacar numero magico no meio do codigo.

# Desatencao coletiva (desatento + usando_celular) a partir de 50% ja conta como
# "queda de atencao". Abaixo disso ainda ha metade ou mais da turma atenta, o que
# nao justifica sinalizar nada pro professor.
LIMIAR_QUEDA_ATENCAO = 0.5

# Uma queda so' vira insight se ela se sustentar por ~30 leituras seguidas. As
# leituras de engajamento saem a cada ~1s, entao 30 leituras ~= 30s. Isso evita
# disparar por 1-2 leituras de ruido (alguem passou na frente da camera, um pico
# momentaneo) — so' uma distracao que dura mesmo interessa pro professor.
LEITURAS_MINIMAS_QUEDA = 30

# Se a media de desatencao da aula inteira passar de 40%, o problema nao e' um
# momento pontual e sim o formato da aula — ai a recomendacao muda de "faca uma
# pausa naquele minuto" pra "varie o formato".
LIMIAR_DESATENCAO_MEDIA_ALTA = 0.4

# Parametros do "pause procedure" (Ruhl, Hughes & Schloss, 1987; revisao em
# PMC4190777) — a intervencao mais bem documentada pra queda de atencao em aula
# expositiva. O estudo original usou 3 pausas de 2 min numa aula de 45 min; a
# revisao consolida 2-3 min por pausa. Ficam como constante e nao soltos no
# texto porque sao NUMEROS DE PESQUISA: se mudarem, mudam por evidencia nova.
#
# O que os alunos fazem na pausa e' o que importa (comparar anotacoes em duplas,
# explicar a ideia ao colega) — "pausa" sozinha nao e' a recomendacao. Por isso a
# atividade aparece junto do numero em toda mensagem.
PAUSA_RECOMENDADA_MIN = "2 a 3"
PAUSAS_POR_AULA = 3

# Quanto a desatencao media precisa mudar (pra mais ou pra menos) entre uma
# sessao e o historico pra contar como melhora/piora de verdade. Variacao menor
# ou igual a isso e' considerada ruido — a tendencia fica "estavel".
MARGEM_TENDENCIA_ESTAVEL = 0.05

# Formato em que os timestamps sao gravados no banco ("YYYY-MM-DD HH:MM:SS").
_FORMATO_TIMESTAMP = "%Y-%m-%d %H:%M:%S"

# Enunciado fixo que vai em todo payload coletivo, deixando explicito pra quem
# consome (o site) que aquele dado nao esta ligado a nenhum aluno. E' conteudo
# pro professor (nao comentario de codigo), por isso pode ter acento.
_ROTULO_COLETIVO = "dados coletivos e anônimos da turma"


# --- Funcoes auxiliares puras (testaveis isoladamente) -----------------------

def _desatencao_total(percentuais):
    """Soma desatento + usando_celular de um dict de percentuais de uma leitura.

    Usa .get(chave, 0.0) porque uma leitura pode nao ter todas as classes (ex.:
    turma 100% atenta nem tem a chave "desatento"). Recebe None/{} sem quebrar.
    """
    if not percentuais:
        return 0.0
    return percentuais.get("desatento", 0.0) + percentuais.get("usando_celular", 0.0)


def _para_datetime(texto):
    """Converte "YYYY-MM-DD HH:MM:SS" (como vem do banco) num datetime."""
    return datetime.datetime.strptime(texto, _FORMATO_TIMESTAMP)


def _minuto_da_aula(registrado_em, iniciada_em):
    """Em qual minuto da aula (inteiro, contado do inicio) caiu uma leitura.

    Ex.: aula comecou 08:00:00 e a leitura foi 08:03:40 -> minuto 3. Serve pra
    dizer "queda de atencao aos ~15min" em vez de mostrar um horario absoluto.
    """
    delta = _para_datetime(registrado_em) - _para_datetime(iniciada_em)
    return int(delta.total_seconds() // 60)


def _janelas_de_queda(serie, limiar, minimo):
    """Acha trechos onde a desatencao ficou >= limiar por >= minimo leituras seguidas.

    serie e' uma lista de (minuto_da_aula, desatencao_total), ja em ordem. Percorre
    marcando o inicio de uma sequencia acima do limiar; quando a sequencia quebra
    (ou acaba a lista), fecha a janela se ela foi longa o bastante. Devolve uma
    lista de dicts {"minuto_inicio", "minuto_fim", "pico"} — pode ser vazia, o que
    e' um resultado valido (aula sem queda relevante).
    """
    janelas = []
    inicio_idx = None  # indice onde a sequencia atual acima do limiar comecou
    pico = 0.0

    def _fechar(fim_idx):
        # fim_idx e' o ultimo indice que ainda estava acima do limiar
        if inicio_idx is not None and (fim_idx - inicio_idx + 1) >= minimo:
            janelas.append(
                {
                    "minuto_inicio": serie[inicio_idx][0],
                    "minuto_fim": serie[fim_idx][0],
                    "pico": round(pico, 4),
                }
            )

    for i, (_minuto, desatencao) in enumerate(serie):
        if desatencao >= limiar:
            if inicio_idx is None:
                inicio_idx = i
                pico = desatencao
            else:
                pico = max(pico, desatencao)
        else:
            _fechar(i - 1)
            inicio_idx = None
            pico = 0.0

    # A serie pode terminar ainda dentro de uma janela aberta — fecha ela aqui.
    _fechar(len(serie) - 1)
    return janelas


def _media_desatencao_das_leituras(leituras):
    """Media da desatencao total sobre uma lista de leituras de engajamento.

    Devolve None se a lista estiver vazia — quem chama decide o que fazer com a
    ausencia de dado (nao inventamos 0.0, que seria "turma perfeitamente atenta").
    """
    if not leituras:
        return None
    total = sum(_desatencao_total(_percentuais_da_leitura(leitura)) for leitura in leituras)
    return total / len(leituras)


def _percentuais_da_leitura(leitura):
    """Le e desserializa o percentuais_json de uma linha da tabela engajamento."""
    return json.loads(leitura["percentuais_json"])


def _leituras_com_gente(leituras):
    """Filtra as leituras em que alguem foi detectado na sala.

    O agregador grava percentuais {} quando a janela inteira nao teve nenhuma
    pose (ver analytics/aggregator.py:_calcular_percentuais, total_amostras
    == 0) — sala vazia, camera tampada, turma que ainda nao chegou. Essas
    leituras NAO podem entrar no divisor das medias: contribuem 0.0 no
    numerador e 1 no denominador, derrubando o engajamento como se a turma
    estivesse desatenta.

    Nao e' um filtro cosmetico: no banco real eram 43,9% das leituras, e por
    causa delas o engajamento medio saia 25,7% quando a media real entre quem
    estava na sala era 45,8%.

    Leitura com gente sempre soma 1.0 entre as classes, entao depois deste
    filtro as medias sao percentuais honestos do periodo observado.
    """
    return [leitura for leitura in leituras if _percentuais_da_leitura(leitura)]


# --- Busca de dados no banco -------------------------------------------------
# get_connection() le banco.DB_PATH no momento da chamada, entao o monkeypatch de
# DB_PATH nos testes (fixture banco_temporario) funciona sem esforco aqui.

def _buscar_sessao(sessao_id):
    """Traz a sessao com o contexto da turma (nome + sala). None se nao existir."""
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT s.id, s.turma_id, s.iniciada_em, s.encerrada_em,
                   t.nome AS turma_nome, t.sala_id AS sala_id
            FROM sessoes s
            JOIN turmas t ON t.id = s.turma_id
            WHERE s.id = ?
            """,
            (sessao_id,),
        ).fetchone()


def _buscar_sessoes_encerradas_da_turma(turma_id):
    """Todas as sessoes ja encerradas da turma, da mais antiga pra mais nova."""
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT id, iniciada_em, encerrada_em
            FROM sessoes
            WHERE turma_id = ? AND encerrada_em IS NOT NULL
            ORDER BY iniciada_em
            """,
            (turma_id,),
        ).fetchall()


def _buscar_alunos_da_turma(turma_id):
    with get_connection() as conn:
        return conn.execute(
            "SELECT ra, nome FROM alunos WHERE turma_id = ? ORDER BY nome",
            (turma_id,),
        ).fetchall()


def _buscar_presenca_do_aluno(ra):
    """Junta chamada + sessao pra saber, por aula, se o aluno esteve presente.

    Devolve (presente, dia_semana) por sessao encerrada em que o aluno tem linha
    de chamada — dia_semana vem de strftime('%w', iniciada_em) (0=domingo).
    """
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT c.presente AS presente,
                   CAST(strftime('%w', s.iniciada_em) AS INTEGER) AS dia_semana
            FROM chamada c
            JOIN sessoes s ON s.id = c.sessao_id
            WHERE c.aluno_ra = ? AND s.encerrada_em IS NOT NULL
            """,
            (ra,),
        ).fetchall()


# --- Geradores de cada insight -----------------------------------------------

def _gerar_resumo_sessao(sessao, leituras):
    """tipo="resumo_sessao" — visao geral coletiva da aula.

    Payload (chaves estaveis, o site depende delas):
      - percentuais_medios: dict classe -> media do percentual na aula
      - desatencao_media: media de (desatento + usando_celular)
      - media_pessoas_por_frame: media do numero de pessoas detectadas
      - minuto_pico_desatencao: minuto da aula com maior desatencao
      - pico_desatencao: o valor desse pico
      - total_leituras: quantas leituras de engajamento entraram na conta
    """
    iniciada_em = sessao["iniciada_em"]

    # Defensivo: quem chama ja' filtra, mas a funcao nao pode depender disso —
    # leitura vazia no divisor e' o bug que subestimava o engajamento.
    leituras = _leituras_com_gente(leituras)
    total = len(leituras)

    # Soma por classe pra tirar a media de cada uma no fim.
    soma_por_classe = {}
    soma_pessoas = 0.0
    minuto_pico = None
    pico = 0.0

    for leitura in leituras:
        percentuais = _percentuais_da_leitura(leitura)
        for classe, valor in percentuais.items():
            soma_por_classe[classe] = soma_por_classe.get(classe, 0.0) + valor

        soma_pessoas += leitura["media_pessoas_por_frame"]

        desatencao = _desatencao_total(percentuais)
        if desatencao > pico:
            pico = desatencao
            minuto_pico = _minuto_da_aula(leitura["registrado_em"], iniciada_em)

    percentuais_medios = {
        classe: round(soma / total, 4) for classe, soma in soma_por_classe.items()
    }
    desatencao_media = round(
        percentuais_medios.get("desatento", 0.0) + percentuais_medios.get("usando_celular", 0.0),
        4,
    )

    return {
        "percentuais_medios": percentuais_medios,
        "desatencao_media": desatencao_media,
        "media_pessoas_por_frame": round(soma_pessoas / total, 2),
        "minuto_pico_desatencao": minuto_pico,
        "pico_desatencao": round(pico, 4),
        "total_leituras": total,
        "baseado_em": _ROTULO_COLETIVO,
    }


def _serie_desatencao_por_minuto(sessao, leituras):
    """Lista de (minuto_da_aula, desatencao_total), na ordem das leituras."""
    iniciada_em = sessao["iniciada_em"]
    return [
        (
            _minuto_da_aula(leitura["registrado_em"], iniciada_em),
            _desatencao_total(_percentuais_da_leitura(leitura)),
        )
        for leitura in leituras
    ]


def _gerar_queda_atencao(sessao, leituras):
    """tipo="queda_atencao" — janelas sustentadas de desatencao coletiva alta.

    Payload: {"janelas": [{"minuto_inicio", "minuto_fim", "pico"}, ...]}. Lista
    vazia e' valida (aula sem queda) e ainda assim gravamos o insight, pra o site
    poder mostrar "sem quedas relevantes" com confianca em vez de "sem dado".
    """
    serie = _serie_desatencao_por_minuto(sessao, leituras)
    janelas = _janelas_de_queda(serie, LIMIAR_QUEDA_ATENCAO, LEITURAS_MINIMAS_QUEDA)
    return {"janelas": janelas, "baseado_em": _ROTULO_COLETIVO}


def _gerar_recomendacao(resumo, queda):
    """tipo="recomendacao" — regras simples e transparentes sobre resumo + queda.

    De proposito e' um if/else legivel (nada de modelo caixa-preta): o professor
    consegue entender exatamente por que cada recomendacao apareceu. O texto pode
    ter acento porque e' conteudo pro professor, nao comentario de codigo.

    Payload: {"recomendacoes": [strings], "baseado_em": ...}.
    """
    recomendacoes = []

    # UMA recomendacao pra todas as quedas (01/10/2026). Antes era uma por
    # janela, e a mesma explicacao saia ate' 3 vezes seguidas no relatorio,
    # duas delas com o mesmo minuto. No maximo 3 momentos, sem repetir.
    minutos = list(dict.fromkeys(j["minuto_inicio"] for j in queda["janelas"]))[:3]
    if len(minutos) == 1:
        recomendacoes.append(
            f"Queda de atenção sustentada aos ~{minutos[0]}min. "
            f"Uma pausa de {PAUSA_RECOMENDADA_MIN} minutos nesse ponto, com os "
            "alunos comparando e completando anotações em duplas, é a "
            "intervenção mais bem documentada para isso (Ruhl et al., 1987)."
        )
    elif minutos:
        momentos = ", ".join(f"~{m}" for m in minutos[:-1]) + f" e ~{minutos[-1]}"
        recomendacoes.append(
            f"Quedas de atenção sustentadas aos {momentos}min. "
            f"Uma pausa de {PAUSA_RECOMENDADA_MIN} minutos em cada um desses "
            "pontos, com os alunos comparando e completando anotações em "
            "duplas, é a intervenção mais bem documentada para isso (Ruhl et "
            "al., 1987)."
        )

    if resumo["desatencao_media"] >= LIMIAR_DESATENCAO_MEDIA_ALTA:
        recomendacoes.append(
            "A desatenção média da turma ficou alta ao longo da aula — o ponto "
            f"não é um momento isolado. Cerca de {PAUSAS_POR_AULA} pausas curtas "
            "distribuídas na aula, e verificar o entendimento da turma inteira "
            "(mini-lousa, think-pair-share) em vez de perguntar 'alguém tem "
            "dúvida?', são as mudanças de formato com evidência mais sólida."
        )

    if not recomendacoes:
        recomendacoes.append(
            "Engajamento estável ao longo da aula — nenhuma ação necessária."
        )

    return {"recomendacoes": recomendacoes, "baseado_em": _ROTULO_COLETIVO}


def _gerar_presenca_padrao(sessao):
    """tipo="presenca_padrao" — frequencia por aluno (unico insight com RA).

    Presenca/frequencia e' dado individual permitido: serve de apoio ao professor
    (quem esta faltando muito, em quais dias), nunca pra punir. Considera TODAS as
    sessoes encerradas da turma, inclusive a que acabou de encerrar.

    Payload: {"turma": nome, "alunos": [{ra, nome, total_aulas, presencas,
    frequencia_pct, faltas_por_dia_semana}]}. faltas_por_dia_semana so' inclui
    dias que tem pelo menos uma falta.
    """
    alunos = _buscar_alunos_da_turma(sessao["turma_id"])
    resultado = []

    for aluno in alunos:
        registros = _buscar_presenca_do_aluno(aluno["ra"])
        total_aulas = len(registros)
        presencas = sum(1 for r in registros if r["presente"] == 1)

        # Conta faltas por dia da semana pra o professor ver padrao (ex.: sempre
        # falta na segunda). So' os dias com falta entram no dict.
        faltas_por_dia = {}
        for r in registros:
            if r["presente"] == 0:
                nome_dia = DIAS_SEMANA[r["dia_semana"]]
                faltas_por_dia[nome_dia] = faltas_por_dia.get(nome_dia, 0) + 1

        # frequencia_pct em 0-100 com 1 casa; 0.0 quando o aluno ainda nao teve
        # nenhuma aula encerrada (evita divisao por zero).
        frequencia_pct = round(100.0 * presencas / total_aulas, 1) if total_aulas else 0.0

        resultado.append(
            {
                "ra": aluno["ra"],
                "nome": aluno["nome"],
                "total_aulas": total_aulas,
                "presencas": presencas,
                "frequencia_pct": frequencia_pct,
                "faltas_por_dia_semana": faltas_por_dia,
            }
        )

    return {"turma": sessao["turma_nome"], "alunos": resultado}


def _gerar_comparativo_sessoes(sessao, desatencao_media_sessao):
    """tipo="comparativo_sessoes" — esta aula vs media das aulas anteriores.

    So' e' chamado quando esta sessao tem leituras (desatencao_media_sessao nao e'
    None). Compara com a media das sessoes ANTERIORES encerradas da mesma turma —
    cada uma calculada das suas proprias leituras; anteriores sem leitura ficam de
    fora (nao dinstinguimos "sem dado" de "turma perfeita").

    Payload: {"desatencao_media_sessao", "desatencao_media_historica" (None se nao
    ha historico com dado), "tendencia"}. tendencia: "primeira_sessao" |
    "melhorou" | "piorou" | "estavel". Menos desatencao = melhorou.
    """
    sala_id = sessao["sala_id"]
    encerradas = _buscar_sessoes_encerradas_da_turma(sessao["turma_id"])

    # "Anteriores" = todas as sessoes encerradas exceto esta. Como so' chamamos
    # depois de encerrar_sessao(), esta sessao ja esta na lista — filtramos por id.
    medias_historicas = []
    for anterior in encerradas:
        if anterior["id"] == sessao["id"]:
            continue
        leituras = buscar_engajamento_da_sessao(
            sala_id, anterior["iniciada_em"], anterior["encerrada_em"]
        )
        media = _media_desatencao_das_leituras(leituras)
        if media is not None:
            medias_historicas.append(media)

    if not medias_historicas:
        return {
            "desatencao_media_sessao": round(desatencao_media_sessao, 4),
            "desatencao_media_historica": None,
            "tendencia": "primeira_sessao",
            "baseado_em": _ROTULO_COLETIVO,
        }

    media_historica = sum(medias_historicas) / len(medias_historicas)
    variacao = desatencao_media_sessao - media_historica

    if abs(variacao) <= MARGEM_TENDENCIA_ESTAVEL:
        tendencia = "estavel"
    elif variacao < 0:
        # menos desatencao que o historico = a turma melhorou
        tendencia = "melhorou"
    else:
        tendencia = "piorou"

    return {
        "desatencao_media_sessao": round(desatencao_media_sessao, 4),
        "desatencao_media_historica": round(media_historica, 4),
        "tendencia": tendencia,
        "baseado_em": _ROTULO_COLETIVO,
    }


# --- Orquestrador ------------------------------------------------------------

def gerar_insights_da_sessao(sessao_id):
    """Gera e grava todos os insights de uma sessao encerrada. Devolve os tipos gerados.

    Fluxo: acha a sessao (com turma/sala), le as leituras de engajamento do
    periodo dela e vai gravando um registro por tipo de insight. Se a sessao nao
    existir, levanta ValueError. Se nao houver leitura de engajamento, grava so'
    o insight de presenca (sem dado de comportamento nao inventamos nada — nada
    de resumo/queda/recomendacao/comparativo baseados no vazio).

    A presenca sempre e' gerada porque ela vem da chamada, nao do engajamento.
    """
    sessao = _buscar_sessao(sessao_id)
    if sessao is None:
        raise ValueError(f"sessao {sessao_id} nao encontrada")

    sala_id = sessao["sala_id"]
    leituras = buscar_engajamento_da_sessao(
        sala_id, sessao["iniciada_em"], sessao["encerrada_em"]
    )

    tipos_gerados = []

    def _gravar(tipo, payload):
        registrar_insight(sala_id, sessao_id, tipo, payload)
        tipos_gerados.append(tipo)

    # Presenca sai sempre — depende so' da chamada, existe com ou sem engajamento.
    _gravar("presenca_padrao", _gerar_presenca_padrao(sessao))

    # Sem leitura de engajamento nao ha o que dizer sobre comportamento coletivo.
    # So' contam as leituras em que alguem foi detectado: uma aula inteira de
    # sala vazia nao vira "0% de engajamento" (afirmacao falsa sobre a turma),
    # vira ausencia de resumo — e o site mostra "sem dados".
    leituras_uteis = _leituras_com_gente(leituras)
    if leituras_uteis:
        resumo = _gerar_resumo_sessao(sessao, leituras_uteis)
        queda = _gerar_queda_atencao(sessao, leituras_uteis)
        _gravar("resumo_sessao", resumo)
        _gravar("queda_atencao", queda)
        _gravar("recomendacao", _gerar_recomendacao(resumo, queda))
        _gravar(
            "comparativo_sessoes",
            _gerar_comparativo_sessoes(sessao, resumo["desatencao_media"]),
        )

    return tipos_gerados
