"""Canal de comando do modo da camera: API escreve, cupcam.main le.

A API nunca fala direto com a captura — main.py e' um processo separado,
disparado por subprocess (ver camera_control.py). Pra trocar o modo com a
camera JA rodando, precisamos de um canal entre os dois, e o projeto ja tem um
padrao pra isso na direcao contraria: o main escreve estado_camera.json e a API
le. Aqui e' o mesmo mecanismo invertido, sem dependencia nova (nada de socket,
fila ou MQTT so' pra isso).

Escrita atomica (.tmp + os.replace), igual escrever_estado: o main pode ler
exatamente no instante em que a API escreve, e um JSON lido pela metade
derrubaria o ciclo da captura.

Leitura tolerante: arquivo ausente, ilegivel ou com modo desconhecido devolve
o modo PADRAO. Um comando corrompido nunca pode parar a aula — no pior caso a
camera segue no modo normal, que e' o comportamento esperado.

Ciclo de vida: o arquivo e' apagado quando a camera liga, entao cada captura
comeca em AULA (decisao do usuario em 28/07/2026: modo e' estado do momento,
um Descanso esquecido de ontem nao pode calar o engajamento de hoje). A escolha
manual de modo inicial NAO passa por aqui — vai por variavel de ambiente no
disparo do processo, como CUPCAM_TURMA_ID.
"""

import json
import os

from cupcam import modos
from cupcam.config import MODO_CAMERA_PATH


def escrever_modo(modo, caminho=MODO_CAMERA_PATH):
    """Grava o modo pedido pelo professor. Devolve o modo efetivamente gravado.

    Levanta ValueError num modo desconhecido: aqui a origem e' a API, e um modo
    invalido vindo dela e' erro de programacao ou requisicao malformada, que
    merece 4xx em vez de virar silenciosamente "aula".
    """
    if not modos.valido(modo):
        raise ValueError(f"modo desconhecido: {modo!r}")

    temporario = f"{caminho}.tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump({"modo": modo}, arquivo, ensure_ascii=False)
    os.replace(temporario, caminho)
    return modo


def ler_modo_pedido(caminho=MODO_CAMERA_PATH):
    """Modo pedido no arquivo, ou None quando NAO ha pedido nenhum.

    A diferenca entre None e "aula" e' o que corrige um bug real: `ligar()`
    apaga este arquivo a cada captura nova, entao ausencia significa "o
    professor nao pediu nada agora" — nunca "ele pediu Aula". Com ler_modo(),
    que devolvia o PADRAO nos dois casos, uma camera ligada em Descanso pela
    tela era jogada de volta pra Aula no primeiro ciclo de polling, ~1s depois
    de subir: o main comparava o modo em vigor com esse "aula" fabricado e
    concluia que houve troca.

    Arquivo corrompido ou modo desconhecido tambem devolvem None: no pior caso
    a captura segue no modo em que ja estava, em vez de trocar por causa de
    lixo em disco.
    """
    try:
        with open(caminho, encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None

    if not isinstance(dados, dict):
        return None
    pedido = dados.get("modo")
    return pedido if modos.valido(pedido) else None


def ler_modo(caminho=MODO_CAMERA_PATH):
    """Modo pedido no arquivo de comando, ou o PADRAO quando nao ha nenhum.

    Chamada pelo main uma vez por ciclo de agregacao (nao por frame): a troca
    leva alguns segundos pra valer, o que e' aceitavel pra uma acao que o
    professor faz poucas vezes por aula, e evita I/O na taxa de quadros.

    Preferir ler_modo_pedido() em codigo novo que precise saber se houve pedido:
    esta funcao nao distingue "sem comando" de "comando pedindo Aula".
    """
    pedido = ler_modo_pedido(caminho)
    return pedido if pedido is not None else modos.PADRAO


def limpar_modo(caminho=MODO_CAMERA_PATH):
    """Apaga o comando pendente. Idempotente.

    Chamada ao ligar a camera, pra a captura nova nao herdar o modo da anterior.
    """
    try:
        os.remove(caminho)
    except FileNotFoundError:
        pass
