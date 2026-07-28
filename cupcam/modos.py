"""Modos de operacao da camera: o que cada um liga e desliga na captura.

O professor escolhe o modo na tela de Camera do site. Nao e' enfeite visual —
cada modo muda de verdade o que roda no ciclo do main e o que vai pro banco,
entao o que esta descrito aqui e' a fonte unica da verdade e main.py apenas
obedece.

Por que existem modos: a classificacao de pose ("atento"/"desatento") so' faz
sentido quando ha de fato uma aula sendo dada. Em aula livre o professor nao
esta passando conteudo, e numa prova o aluno olha pra baixo porque esta
escrevendo — nos dois casos "desatento" mediria a coisa errada, e gravar esse
numero sujaria a media historica da turma com um periodo que nao era aula.

Ganho de desempenho e' consequencia, nao objetivo: pose (MediaPipe + o
classificador do .pkl) e' a etapa mais cara do ciclo depois do YOLO, entao
desliga-la sobra CPU pro reconhecimento facial no hardware limitado do projeto
(ver CLAUDE.md, "Ambiente do usuario").

O que NENHUM modo desliga: deteccao de pessoas (YOLO), reconhecimento facial e
a chamada. A presenca e' o dado que o professor precisa em qualquer cenario, e
o reconhecimento depende das caixas de pessoa que o YOLO produz.
"""

AULA = "aula"
DESCANSO = "descanso"
PROVA = "prova"

PADRAO = AULA

# Ordem de exibicao no site. Aula primeiro por ser o padrao.
MODOS = (AULA, DESCANSO, PROVA)

# Rotulo e explicacao de uma linha, na lingua do professor — o site consome
# isto na tela de Camera em vez de repetir os textos no frontend, pra descricao
# e comportamento nunca divergirem.
DESCRICOES = {
    AULA: {
        "rotulo": "Aula",
        "resumo": "Presenca e atencao da turma.",
    },
    DESCANSO: {
        "rotulo": "Descanso",
        "resumo": "So' a presenca. Para aula livre.",
    },
    PROVA: {
        "rotulo": "Prova",
        "resumo": "Presenca e celular, sem medir atencao.",
    },
}

# Modos que rodam a classificacao de pose e gravam engajamento. Fora deles a
# etapa inteira (MediaPipe + classificador) e' pulada no ciclo.
_MODOS_COM_ENGAJAMENTO = frozenset({AULA})

# Modos que detectam celular. Na prova isso e' justamente o que importa
# vigiar; no descanso nao ha o que fiscalizar, e o professor nao pediu.
_MODOS_COM_CELULAR = frozenset({AULA, PROVA})


def valido(modo):
    """True se `modo` e' um dos modos conhecidos."""
    return modo in MODOS


def normalizar(modo):
    """Devolve o modo se for valido, senao o PADRAO.

    Existe porque o modo entra por fonte externa (arquivo de comando escrito
    pela API, variavel de ambiente) e um valor invalido nunca pode derrubar a
    captura: cair no padrao e' o comportamento seguro.
    """
    return modo if valido(modo) else PADRAO


def grava_engajamento(modo):
    """True se este modo mede atencao e grava na tabela `engajamento`."""
    return modo in _MODOS_COM_ENGAJAMENTO


def detecta_celular(modo):
    """True se este modo publica eventos de celular detectado."""
    return modo in _MODOS_COM_CELULAR
