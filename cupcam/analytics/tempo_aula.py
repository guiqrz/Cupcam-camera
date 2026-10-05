"""Reparte o tempo da aula em conteudo / ordem / burocracia (feature F1).

POR QUE ESTA FEATURE EXISTE
---------------------------
Hoje o app entrega uma NOTA: "a turma esteve 72% engajada". Nota nao diz o que
fazer. Este modulo troca a nota por uma REPARTICAO DO TEMPO: desta aula de 50
minutos, 34 foram conteudo, 11 foram recolocar ordem, 5 foram burocracia.

A dor que isso ataca tem numero: o TALIS 2024 (OCDE/Inep) mediu que o professor
brasileiro da conteudo em 67% do tempo — 21% vai pra manter a ordem e 13% pra
tarefa burocratica DENTRO da aula. Nenhum concorrente de gestao escolar mede
isso; eles medem nota, presenca e mensalidade. E' o angulo mais defensavel do
produto, e nao identifica ninguem.

O EIXO E' O TEMPO, NUNCA A PESSOA
---------------------------------
Este modulo le a mesma tabela `engajamento` que os insights ja usam — que NAO
tem coluna de aluno. A classificacao de comportamento continua exclusivamente
coletiva, como manda o CLAUDE.md. O que muda em relacao aos insights e' so' a
pergunta: la' e' "quanto a turma esteve atenta", aqui e' "em que o tempo foi
gasto".

COMO CADA FAIXA E' DECIDIDA
---------------------------
- BUROCRACIA: os minutos em que a chamada estava acontecendo. E' o unico trecho
  que da' pra datar com precisao, porque a propria chamada carimba quando
  comecou e terminou (feature F6). Sem esse dado, a faixa fica zerada e a aula
  reparte so' entre conteudo e ordem — melhor zerar do que estimar.
- ORDEM: janelas contiguas de desatencao coletiva alta, fora do trecho de
  chamada. Reusa `_janelas_de_queda` dos insights: o mesmo criterio que ja'
  decide "houve queda de atencao aqui" decide "aqui o professor estava
  recolocando ordem". Um criterio so', um lugar so' pra ajustar.
- CONTEUDO: o que sobra. E' deliberado que conteudo seja o RESTO e nao uma
  deteccao propria — qualquer minuto que nao foi gasto brigando por atencao nem
  preenchendo papel foi minuto de aula.

O que este modulo NAO faz: ele nao afirma que o professor estava "perdendo
tempo". Ordem e burocracia sao parte do trabalho; o valor esta em enxergar
quanto elas custam, nao em julgar quem as fez.
"""

import datetime

from cupcam.analytics.insights import (
    LEITURAS_MINIMAS_QUEDA,
    LIMIAR_QUEDA_ATENCAO,
    _desatencao_total,
    _janelas_de_queda,
    _leituras_com_gente,
    _minuto_da_aula,
    _para_datetime,
    _percentuais_da_leitura,
)
from cupcam.persistencia.banco import get_connection

# Faixas da reparticao. Ficam como constante e nao como texto solto porque o
# site le estas chaves — renomear aqui quebra a tela, e e' bom que quebre alto.
FAIXA_CONTEUDO = "conteudo"
FAIXA_ORDEM = "ordem"
FAIXA_BUROCRACIA = "burocracia"


def _duracao_em_minutos(inicio, fim):
    """Minutos entre dois timestamps do banco. Nunca negativo."""
    if not inicio or not fim:
        return 0.0
    delta = _para_datetime(fim) - _para_datetime(inicio)
    return max(0.0, delta.total_seconds() / 60)


def _buscar_sessao(sessao_id):
    with get_connection() as conn:
        return conn.execute(
            "SELECT id, turma_id, iniciada_em, encerrada_em FROM sessoes WHERE id = ?",
            (sessao_id,),
        ).fetchone()


def _buscar_leituras(sessao):
    """Leituras de engajamento dentro da janela da sessao.

    Mesmo recorte que os insights usam: `registrado_em` entre o inicio e o fim
    da sessao. Sessao ainda aberta usa o horario atual como fim.
    """
    fim = sessao["encerrada_em"] or datetime.datetime.now().strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    with get_connection() as conn:
        return conn.execute(
            """SELECT registrado_em, percentuais_json
                 FROM engajamento
                WHERE registrado_em BETWEEN ? AND ?
             ORDER BY registrado_em""",
            (sessao["iniciada_em"], fim),
        ).fetchall()


def _minutos_de_burocracia(sessao_id):
    """Minutos gastos com a chamada, quando a F6 tiver medido.

    Devolve 0.0 quando a coluna nao existe ainda ou a chamada daquela sessao
    nunca foi cronometrada. Zerar e' proposital: estimar burocracia por
    heuristica encheria a faixa com numero inventado, e o professor nao teria
    como saber que aquilo foi chute.
    """
    with get_connection() as conn:
        colunas = {linha[1] for linha in conn.execute("PRAGMA table_info(chamada)")}
        if "confirmada_em" not in colunas:
            return 0.0
        linha = conn.execute(
            """SELECT MIN(confirmada_em) AS inicio, MAX(confirmada_em) AS fim
                 FROM chamada
                WHERE sessao_id = ? AND confirmada_em IS NOT NULL""",
            (sessao_id,),
        ).fetchone()
    if not linha or not linha["inicio"]:
        return 0.0
    return _duracao_em_minutos(linha["inicio"], linha["fim"])


def _minutos_de_ordem(sessao, leituras):
    """Soma a duracao das janelas de desatencao coletiva sustentada.

    Reusa o criterio dos insights (LIMIAR_QUEDA_ATENCAO por
    LEITURAS_MINIMAS_QUEDA leituras seguidas) em vez de inventar um proprio: se
    algum dia o limiar mudar, os dois numeros que o professor ve continuam
    contando a mesma historia.

    A serie vai em MINUTO DA AULA, nao em timestamp, porque e' isso que
    `_janelas_de_queda` espera — ela devolve minuto_inicio/minuto_fim, e passar
    timestamp faria a funcao "funcionar" devolvendo texto onde o chamador espera
    numero.

    A duracao de cada janela e' (fim - inicio + 1): uma janela que comeca e
    termina no minuto 12 durou UM minuto, nao zero.
    """
    serie = [
        (
            _minuto_da_aula(leitura["registrado_em"], sessao["iniciada_em"]),
            _desatencao_total(_percentuais_da_leitura(leitura)),
        )
        for leitura in leituras
    ]
    janelas = _janelas_de_queda(serie, LIMIAR_QUEDA_ATENCAO, LEITURAS_MINIMAS_QUEDA)
    return float(
        sum(janela["minuto_fim"] - janela["minuto_inicio"] + 1 for janela in janelas)
    )


def repartir_tempo_da_sessao(sessao_id):
    """Reparte o tempo de UMA aula entre conteudo, ordem e burocracia.

    Devolve None quando a sessao nao existe. Devolve a reparticao com
    `observado=False` quando a aula nao tem leitura util nenhuma (camera
    desligada, sala vazia a aula toda) — nesse caso a duracao ainda e' real, mas
    nao ha como repartir, e dizer isso e' melhor que devolver 100% conteudo.
    """
    sessao = _buscar_sessao(sessao_id)
    if sessao is None:
        return None

    duracao = _duracao_em_minutos(sessao["iniciada_em"], sessao["encerrada_em"])
    leituras = _leituras_com_gente(_buscar_leituras(sessao))

    if not leituras or duracao <= 0:
        return {
            "sessao_id": sessao_id,
            "duracao_min": round(duracao, 1),
            "observado": False,
            "faixas": {FAIXA_CONTEUDO: 0.0, FAIXA_ORDEM: 0.0, FAIXA_BUROCRACIA: 0.0},
            "percentuais": {FAIXA_CONTEUDO: 0.0, FAIXA_ORDEM: 0.0, FAIXA_BUROCRACIA: 0.0},
        }

    burocracia = min(_minutos_de_burocracia(sessao_id), duracao)
    # A ordem nao pode invadir o que ja' foi contado como burocracia: durante a
    # chamada a turma dispersa por definicao, e sem este teto o mesmo minuto
    # entraria duas vezes e a soma passaria da duracao da aula.
    ordem = min(_minutos_de_ordem(sessao, leituras), duracao - burocracia)
    conteudo = max(0.0, duracao - burocracia - ordem)

    faixas = {
        FAIXA_CONTEUDO: round(conteudo, 1),
        FAIXA_ORDEM: round(ordem, 1),
        FAIXA_BUROCRACIA: round(burocracia, 1),
    }
    # Os percentuais saem das faixas JA ARREDONDADAS, e nao dos valores crus.
    #
    # Medido em 24/08/2026 contra o banco real: dividindo pelos valores crus, a
    # sessao 3 dava conteudo=100,2% e a 60 dava 45,7+57,1=102,8%. A faixa de
    # ordem conta minuto INTEIRO (fim - inicio + 1, porque uma janela que comeca
    # e acaba no minuto 12 durou um minuto) enquanto a duracao e' fracionaria —
    # entao a soma das partes estourava o todo por fracao de minuto.
    #
    # Uma barra empilhada que soma 102% desenha errado, e um numero que nao
    # fecha faz o professor desconfiar do resto. O denominador passa a ser a
    # soma das faixas exibidas: o que ele le sempre fecha em 100%.
    total_exibido = sum(faixas.values()) or 1.0
    return {
        "sessao_id": sessao_id,
        "duracao_min": round(duracao, 1),
        "observado": True,
        "faixas": faixas,
        "percentuais": {
            nome: round(minutos / total_exibido * 100, 1)
            for nome, minutos in faixas.items()
        },
    }


def repartir_tempo_da_turma(turma_id, limite=10, professor_id=None):
    """Tendencia das ultimas aulas encerradas de uma turma.

    O valor da F1 nao esta numa aula isolada e sim na SERIE: "voce recuperou 11
    minutos de conteudo esta semana" e' o que muda o comportamento, nao o numero
    de uma terca-feira.

    Aula sem leitura util entra na lista com `observado=False` em vez de ser
    escondida — sumir com ela faria a media parecer melhor do que foi.

    `professor_id` (papeis, 03/10/2026): so' as aulas de que ele e' dono (quem
    ligou a camera; sem isso, o dono da aula da grade).
    """
    with get_connection() as conn:
        if professor_id is None:
            sessoes = conn.execute(
                """SELECT id FROM sessoes
                    WHERE turma_id = ? AND encerrada_em IS NOT NULL
                 ORDER BY iniciada_em DESC LIMIT ?""",
                (turma_id, limite),
            ).fetchall()
        else:
            sessoes = conn.execute(
                """SELECT s.id FROM sessoes s
                     LEFT JOIN aulas a ON a.id = s.aula_id
                    WHERE s.turma_id = ? AND s.encerrada_em IS NOT NULL
                      AND COALESCE(s.professor_id, a.professor_id) = ?
                 ORDER BY s.iniciada_em DESC LIMIT ?""",
                (turma_id, professor_id, limite),
            ).fetchall()

    aulas = [repartir_tempo_da_sessao(linha["id"]) for linha in sessoes]
    # Da mais antiga pra mais nova: a tela desenha a linha do tempo da esquerda
    # pra direita. A inversao acontece AQUI, e nao so' no retorno de baixo,
    # porque os dois caminhos de saida precisam da mesma ordem — quando nenhuma
    # aula era observada, a lista voltava invertida em relacao ao caso normal.
    aulas = list(reversed([aula for aula in aulas if aula is not None]))
    observadas = [aula for aula in aulas if aula["observado"]]

    if not observadas:
        return {
            "turma_id": turma_id,
            "aulas": aulas,
            "media": None,
            "aulas_observadas": 0,
        }

    media = {
        faixa: round(
            sum(aula["percentuais"][faixa] for aula in observadas) / len(observadas), 1
        )
        for faixa in (FAIXA_CONTEUDO, FAIXA_ORDEM, FAIXA_BUROCRACIA)
    }
    return {
        "turma_id": turma_id,
        "aulas": aulas,
        "media": media,
        "aulas_observadas": len(observadas),
    }
