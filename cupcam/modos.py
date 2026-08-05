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

O modo LOUSA (04/08/2026) e' de outra natureza: os outros tres decidem o que
medir NA TURMA, e ele vira a atencao do sistema pro QUADRO. Enquanto esta
ativo, a camera e' um instrumento de captura do que o professor escreveu — por
isso as medicoes de comportamento ficam desligadas, como no Descanso.

Trocar de modo muda o que se grava DAQUI PRA FRENTE e nunca apaga o que
passou: o engajamento ja registrado da aula continua no banco quando o
professor entra na Lousa e volta. Isso e' requisito explicito do usuario, nao
detalhe de implementacao.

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
LOUSA = "lousa"

PADRAO = AULA

# Ordem de exibicao no site. Aula primeiro por ser o padrao; Lousa por ultimo
# por ser o unico que nao mede a turma — e' uma ferramenta de captura do quadro,
# nao um jeito de acompanhar a aula.
MODOS = (AULA, DESCANSO, PROVA, LOUSA)

# Textos na lingua do professor — o site consome isto na tela de Camera em vez
# de repetir os textos no frontend, pra descricao e comportamento nunca
# divergirem.
#
# Sao tres niveis, cada um com um papel:
#   rotulo   — o nome no cartao.
#   resumo   — uma linha CURTA, lida de relance abaixo do nome.
#   detalhe  — o texto do balao de ajuda (o "?" do cartao), pra quem quer saber
#              exatamente o que muda. E' o unico lugar onde cabe explicar o que
#              deixa de ser gravado.
#
# ACENTUADO de proposito, ao contrario do resto do codigo: isto nao e' comentario
# nem identificador, e' texto que aparece na tela do professor. "Presenca e
# atencao" sem acento passaria por descuido pra quem le o app. A API ja responde
# com ensure_ascii=False.
DESCRICOES = {
    AULA: {
        "rotulo": "Aula",
        "resumo": "Presença e atenção.",
        "detalhe": (
            "O modo normal de uma aula expositiva. A câmera marca a presença "
            "e mede a atenção da turma, gerando o engajamento que aparece nos "
            "relatórios."
        ),
    },
    DESCANSO: {
        "rotulo": "Descanso",
        "resumo": "Só a presença.",
        "detalhe": (
            "Para aula livre, trabalho em grupo ou intervalo — momentos em que "
            "você não está passando conteúdo. A presença continua sendo "
            "marcada, mas a atenção não é medida nem gravada, porque não "
            "haveria aula para se distrair dela."
        ),
    },
    PROVA: {
        "rotulo": "Prova",
        "resumo": "Presença e celular.",
        "detalhe": (
            "Para avaliações. A presença é marcada e o celular continua sendo "
            "detectado, mas a atenção não é medida: durante uma prova o aluno "
            "olha para baixo porque está escrevendo, e isso seria contado "
            "como distração."
        ),
    },
    LOUSA: {
        "rotulo": "Lousa",
        "resumo": "Guarda o quadro.",
        "detalhe": (
            "Para registrar o que você escreveu no quadro. Ao apertar "
            "\"Capturar quadro\", a câmera guarda uma foto do quadro na aula e "
            "lê o que está escrito nela. A presença continua sendo marcada, "
            "mas a atenção não é medida enquanto este modo está ativo — a "
            "câmera está olhando para o quadro, não para a turma. O "
            "engajamento já registrado da aula não é apagado."
        ),
    },
}

# Cor de cada modo, como ID de paleta — nunca valor CSS. O site resolve o tom
# exato em cada tema; aqui so' dizemos QUAL cor identifica o modo. Os ids sao
# os MESMOS de CORES_MATERIA (cupcam/gestao/materias.py), pra o projeto ter um
# vocabulario de cor so'.
#
# So' aparece no cartao ATIVO: tres cores fortes lado a lado competiriam entre
# si e "qual esta valendo agora" e' a informacao mais importante da faixa.
CORES = {
    AULA: "roxo",
    DESCANSO: "ambar",
    PROVA: "azul",
    LOUSA: "verde",
}

# Modos que rodam a classificacao de pose e gravam engajamento. Fora deles a
# etapa inteira (MediaPipe + classificador) e' pulada no ciclo.
_MODOS_COM_ENGAJAMENTO = frozenset({AULA})

# Modos que detectam celular. Na prova isso e' justamente o que importa
# vigiar; no descanso nao ha o que fiscalizar, e o professor nao pediu. Na
# lousa o alvo e' o quadro: apontar celular ali seria vigilancia sem proposito
# pedagogico, que este projeto nao faz.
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
