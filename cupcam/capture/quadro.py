"""Codificacao do frame do quadro em JPEG, pro modo Lousa.

Mora aqui, e nao no main, porque mexer em pixel e' trabalho da camada de
captura — o main orquestra e nao importa cv2 em lugar nenhum. Separado da
classe Camera porque nao depende de dispositivo: recebe um array e devolve
bytes, entao da' pra testar sem camera ligada.

Qualidade 85: a leitura do quadro depende de o texto continuar legivel, e
compressao agressiva come justamente o tracado fino do giz. 85 e' o ponto onde
o arquivo ainda e' pequeno o bastante pra viver no banco sem incomodar.
"""

import cv2

# Qualidade JPEG da foto do quadro. Ver a nota do modulo sobre por que nao
# comprimimos mais que isso.
QUALIDADE_JPEG = 85


def codificar_jpeg(frame, qualidade=QUALIDADE_JPEG):
    """Devolve o frame como bytes JPEG, ou None se a codificacao falhar.

    None em vez de excecao: quem chama e' o ciclo da captura, e ali o
    comportamento certo pra uma foto que nao deu certo e' registrar e seguir,
    nunca interromper a aula.
    """
    if frame is None:
        return None

    ok, buffer = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), qualidade])
    if not ok:
        return None
    return buffer.tobytes()
