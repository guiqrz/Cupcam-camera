"""Cruza a fala do professor com a atencao coletiva da turma, minuto a minuto.

O que este modulo responde: "a turma dispersou em que ponto da MINHA aula?".
Ate' agora o assistente via a transcricao (o que foi dito) e os insights viam o
engajamento (quando a turma caiu), mas nada ligava as duas coisas — os dois
relogios eram diferentes.

Os dois relogios:
- `transcricao_trechos` conta em tempo RELATIVO a' gravacao ("segundo 40").
- `engajamento.registrado_em` e' horario ABSOLUTO de relogio.

A ponte e' `transcricoes.gravacao_iniciada_em` (o instante em que o microfone
abriu). Sem ela a conversao e' impossivel, e este modulo devolve "indisponivel"
em vez de estimar: uma frase confiante sobre o minuto errado da aula e' pior que
nao dizer nada.

Privacidade (regra inegociavel do CLAUDE.md): tudo aqui e' COLETIVO. A
transcricao e' a fala do professor e o engajamento ja chega anonimo do banco
(nao ha coluna de aluno), entao o cruzamento nao tem como vincular
comportamento a uma pessoa nem quando o texto da aula cita nomes.

Este resultado alimenta o Cup AI (chat do professor). Ele NAO vira insight
gravado: a leitura mais afiada sobre a aula do professor e' dele, e nenhuma
tela de coordenacao mostra transcricao.
"""

import datetime
import json

from cupcam.persistencia.banco import buscar_engajamento_da_sessao, get_connection

# Aula de 50 min viraria 50 linhas no prompt, empurrando a transcricao pra fora
# do contexto pra dizer, na maior parte, "atencao normal". Mandamos os minutos
# que INTERESSAM (maior desatencao primeiro), nao a aula inteira.
MAXIMO_MINUTOS_NO_PROMPT = 12

# Mesma definicao de "desatencao" usada em analytics/insights.py: desatento +
# usando_celular. Se as duas divergirem, o chat e o relatorio contam historias
# diferentes sobre a mesma aula.
_CLASSES_DE_DESATENCAO = ("desatento", "usando_celular")

_FORMATO_TIMESTAMP = "%Y-%m-%d %H:%M:%S"

# Enunciado que vai junto do bloco no prompt, deixando explicito pro modelo que
# o dado nao pertence a ninguem em particular. Conteudo pro professor ler, por
# isso pode ter acento.
_ROTULO_COLETIVO = "dados coletivos e anônimos da turma"


# --- Leitura do banco --------------------------------------------------------

def _buscar_sessao(sessao_id):
    """Sessao com a sala da turma (a sala e' a chave do engajamento)."""
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT s.id, s.iniciada_em, s.encerrada_em, t.sala_id AS sala_id
            FROM sessoes s
            JOIN turmas t ON t.id = s.turma_id
            WHERE s.id = ?
            """,
            (sessao_id,),
        ).fetchone()


def _buscar_transcricao_com_trechos(sessao_id):
    """A transcricao mais recente da sessao + seus trechos com tempo.

    Devolve (linha_da_transcricao, lista_de_trechos) ou (None, []). Pega a mais
    recente porque um "tentar de novo" na tela pode deixar mais de uma linha
    para a mesma sessao.
    """
    with get_connection() as conn:
        transcricao = conn.execute(
            "SELECT id, gravacao_iniciada_em FROM transcricoes "
            "WHERE sessao_id = ? ORDER BY id DESC LIMIT 1",
            (sessao_id,),
        ).fetchone()
        if transcricao is None:
            return None, []

        trechos = conn.execute(
            "SELECT segundo_inicio, texto FROM transcricao_trechos "
            "WHERE transcricao_id = ? ORDER BY segundo_inicio",
            (transcricao["id"],),
        ).fetchall()
        return transcricao, trechos


# --- Conversao de tempo ------------------------------------------------------

def _para_datetime(texto):
    """Converte "YYYY-MM-DD HH:MM:SS" num datetime, ou None se nao parsear.

    Devolve None em vez de levantar: um timestamp corrompido no banco nao pode
    derrubar o chat inteiro do professor (mesmo principio de `_estado_efetivo`
    em persistencia/consultas.py).
    """
    try:
        return datetime.datetime.strptime(texto, _FORMATO_TIMESTAMP)
    except (ValueError, TypeError):
        return None


def _minuto_da_aula(instante, inicio_da_aula):
    """Em qual minuto da AULA caiu um instante absoluto.

    O minuto e' contado do inicio da SESSAO, nao do inicio da gravacao, porque e'
    esse o minuto que o relatorio e os insights ja usam ("queda aos ~15min"). O
    professor liga o microfone quando quer; a aula comeca quando a camera liga.
    """
    return int((instante - inicio_da_aula).total_seconds() // 60)


def _desatencao_da_leitura(leitura):
    """desatento + usando_celular de uma linha de engajamento.

    Um percentuais_json ilegivel devolve None: a leitura e' ignorada em vez de
    entrar como 0.0, que o modelo leria como "turma inteira atenta".
    """
    try:
        percentuais = json.loads(leitura["percentuais_json"])
    except (ValueError, TypeError):
        return None
    if not isinstance(percentuais, dict):
        return None
    return sum(percentuais.get(classe, 0.0) for classe in _CLASSES_DE_DESATENCAO)


# --- Agregacao ---------------------------------------------------------------

def _desatencao_por_minuto(leituras, inicio_da_aula):
    """{minuto_da_aula: desatencao_media} a partir das leituras de engajamento.

    O engajamento sai ~1x por segundo; o minuto reporta a MEDIA das leituras
    dele, nao a ultima — uma leitura isolada de pico daria um retrato falso do
    minuto inteiro.
    """
    somas = {}
    for leitura in leituras:
        instante = _para_datetime(leitura["registrado_em"])
        desatencao = _desatencao_da_leitura(leitura)
        if instante is None or desatencao is None:
            continue
        minuto = _minuto_da_aula(instante, inicio_da_aula)
        soma, quantidade = somas.get(minuto, (0.0, 0))
        somas[minuto] = (soma + desatencao, quantidade + 1)

    return {minuto: soma / quantidade for minuto, (soma, quantidade) in somas.items()}


def _fala_por_minuto(trechos, inicio_da_gravacao, inicio_da_aula):
    """{minuto_da_aula: fala junta daquele minuto}.

    Os trechos do Parakeet sao pedacos de poucos segundos: 55 deles no prompt
    seriam ruido. Juntar por minuto da' a unidade em que o professor pensa a aula
    ("aos 20 minutos eu estava explicando X") e casa com a granularidade do
    engajamento.
    """
    falas = {}
    for trecho in trechos:
        texto = (trecho["texto"] or "").strip()
        if not texto:
            continue
        instante = inicio_da_gravacao + datetime.timedelta(seconds=trecho["segundo_inicio"])
        minuto = _minuto_da_aula(instante, inicio_da_aula)
        falas.setdefault(minuto, []).append(texto)

    return {minuto: " ".join(partes) for minuto, partes in falas.items()}


# --- API do modulo -----------------------------------------------------------

def cruzar_fala_e_atencao(sessao_id):
    """Liga o que o professor falou a' atencao da turma, minuto a minuto.

    Devolve sempre um dict com a mesma forma, pra quem chama nao ter que
    distinguir caminho feliz de caminho vazio:

      {"disponivel": bool,
       "motivo": str | None,     # por que nao deu, quando disponivel=False
       "momentos": [{"minuto", "desatencao", "fala"}, ...]}

    `motivo` e' um dos: "sessao_inexistente", "sem_transcricao", "sem_ancora"
    (transcricao anterior a' coluna gravacao_iniciada_em, ou com timestamp
    ilegivel), "sem_engajamento", "sem_sobreposicao" (havia os dois lados, mas
    nenhum minuto falado tem leitura de atencao).

    Um minuto so' entra na lista quando tem os DOIS lados. Minuto falado sem
    leitura de atencao fica de fora — acontece quando a camera nao detecta
    ninguem, e reportar 0.0 ali seria afirmar "turma inteira atenta".
    """
    vazio = lambda motivo: {"disponivel": False, "motivo": motivo, "momentos": []}

    sessao = _buscar_sessao(sessao_id)
    if sessao is None:
        return vazio("sessao_inexistente")

    transcricao, trechos = _buscar_transcricao_com_trechos(sessao_id)
    if transcricao is None or not trechos:
        return vazio("sem_transcricao")

    inicio_da_gravacao = _para_datetime(transcricao["gravacao_iniciada_em"])
    if inicio_da_gravacao is None:
        # Transcricao gravada antes da ancora existir. O cruzamento e'
        # impossivel — e chutar aqui e' exatamente o que nao pode acontecer.
        return vazio("sem_ancora")

    inicio_da_aula = _para_datetime(sessao["iniciada_em"])
    if inicio_da_aula is None:
        return vazio("sem_ancora")

    leituras = buscar_engajamento_da_sessao(
        sessao["sala_id"], sessao["iniciada_em"], sessao["encerrada_em"]
    )
    if not leituras:
        return vazio("sem_engajamento")

    atencao = _desatencao_por_minuto(leituras, inicio_da_aula)
    falas = _fala_por_minuto(trechos, inicio_da_gravacao, inicio_da_aula)

    momentos = [
        {
            "minuto": minuto,
            "desatencao": round(atencao[minuto], 4),
            "fala": falas[minuto],
        }
        for minuto in sorted(falas)
        if minuto in atencao
    ]
    if not momentos:
        return vazio("sem_sobreposicao")

    return {"disponivel": True, "motivo": None, "momentos": momentos}


_MOTIVOS_EM_PORTUGUES = {
    "sessao_inexistente": "esta aula não foi encontrada",
    "sem_transcricao": "esta aula não tem transcrição com marcação de tempo",
    "sem_ancora": (
        "esta aula foi gravada antes de o sistema registrar quando o microfone "
        "abriu, então não dá para dizer o que estava sendo falado em cada momento"
    ),
    "sem_engajamento": "não há leitura de atenção gravada nesta aula",
    "sem_sobreposicao": (
        "a fala e as leituras de atenção não coincidem em nenhum minuto desta aula"
    ),
}


def formatar_para_prompt(cruzamento):
    """Transforma o resultado num bloco de texto pro prompt do assistente.

    Quando nao ha cruzamento, devolve uma frase dizendo isso em vez de string
    vazia. O silencio seria pior: o modelo preencheria a lacuna com suposicao —
    e essa e' a alucinacao que este bloco existe pra evitar.

    Manda no maximo MAXIMO_MINUTOS_NO_PROMPT minutos, os de MAIOR desatencao,
    reordenados cronologicamente. Sao esses que respondem a pergunta do
    professor; os minutos tranquilos so' gastariam contexto.
    """
    if not cruzamento.get("disponivel"):
        motivo = _MOTIVOS_EM_PORTUGUES.get(
            cruzamento.get("motivo"), "não há esse dado para esta aula"
        )
        return (
            "<atencao_da_turma_durante_a_fala>\n"
            f"Indisponível: {motivo}. Não estime esses números — diga ao "
            "professor que este cruzamento não existe para esta aula.\n"
            "</atencao_da_turma_durante_a_fala>\n"
        )

    momentos = cruzamento["momentos"]
    if len(momentos) > MAXIMO_MINUTOS_NO_PROMPT:
        destaques = sorted(momentos, key=lambda m: m["desatencao"], reverse=True)
        momentos = sorted(destaques[:MAXIMO_MINUTOS_NO_PROMPT], key=lambda m: m["minuto"])
        nota = (
            f"Mostrando os {MAXIMO_MINUTOS_NO_PROMPT} minutos de maior desatenção "
            f"de um total de {len(cruzamento['momentos'])} minutos com fala.\n"
        )
    else:
        nota = ""

    linhas = [
        f"min {m['minuto']}: {round(m['desatencao'] * 100)}% de desatenção "
        f'enquanto o professor dizia "{m["fala"]}"'
        for m in momentos
    ]

    return (
        "<atencao_da_turma_durante_a_fala>\n"
        f"Atenção medida pela câmera, cruzada com a fala do professor — "
        f"{_ROTULO_COLETIVO}. A desatenção soma quem estava desatento e quem "
        "estava no celular.\n"
        f"{nota}" + "\n".join(linhas) + "\n"
        "</atencao_da_turma_durante_a_fala>\n"
    )
