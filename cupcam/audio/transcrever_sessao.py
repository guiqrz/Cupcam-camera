"""Entrada do processo separado que transcreve uma sessao.

Uso: py -m cupcam.audio.transcrever_sessao <sessao_id> <caminho_wav>

Existe pra o main poder disparar a transcricao e seguir a vida — o modelo de ASR
carrega centenas de MB e nao pode dividir processo com a visao.
"""

import logging
import sys
from logging.handlers import RotatingFileHandler

from cupcam.audio.pos_sessao import processar_audio_da_sessao
from cupcam.config import LOG_PATH
from cupcam.persistencia.banco import forcar_banco_local
from cupcam.prioridade_cpu import desligar_limitacao_de_energia


def _configurar_logging():
    """Manda o log deste processo pro MESMO cupcam.log do main.

    POR QUE EXISTE (21/08/2026): este modulo roda num processo SEPARADO, e
    logging nao atravessa fronteira de processo — o `logging.getLogger("cupcam")`
    de pos_sessao nascia aqui sem handler nenhum. Tudo o que ele registrava,
    inclusive falha, ia pro vazio.

    Somado ao Popen do main, que nao captura stdout nem stderr, o resultado era
    uma transcricao que simplesmente nao acontecia sem deixar rastro: o
    cupcam.log terminava nos insights, o .wav ficava parado no disco, e a aula
    nunca subia pro Turso (com audio, quem sincroniza e' este processo). Foi o
    que aconteceu com as sessoes 56 e 57 — as duas aulas sumiram do relatorio.

    Espelha _configurar_logging do main de proposito: mesmo arquivo, mesma
    rotacao, mesmo formato. Assim a transcricao aparece na linha do tempo da
    aula a que pertence, e nao num log separado que ninguem abre.
    """
    logger = logging.getLogger("cupcam")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.handlers.clear()

    arquivo = RotatingFileHandler(LOG_PATH, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    arquivo.setLevel(logging.INFO)
    arquivo.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(arquivo)

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(console)
    return logger


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("uso: py -m cupcam.audio.transcrever_sessao <sessao_id> <caminho_wav>")
        raise SystemExit(2)

    logger = _configurar_logging()

    # Mesmo freio que a captura desliga (ver cupcam/prioridade_cpu.py): este
    # processo nasce sem janela, e o Windows o joga pros nucleos lentos. O
    # filho NAO herda o que o main desligou. Medido em 29/09/2026 no WAV real
    # da aula 66: carregar o Parakeet caiu de 36,7s pra 14,9s.
    if desligar_limitacao_de_energia():
        logger.info("[cpu] limitacao de energia do Windows desligada para a transcricao")

    # ESTE PROCESSO GRAVA NO ARQUIVO LOCAL, igual a captura que o disparou.
    #
    # cupcam.main chama forcar_banco_local() no topo, mas isto roda num processo
    # SEPARADO (ver disparar_pos_sessao) — a trava nao atravessa fronteira de
    # processo, e aqui CUPCAM_TURSO_URL do ambiente voltava a valer.
    #
    # O estrago era silencioso e pior que nao gravar: a transcricao ia parar na
    # NUVEM, e a sincronizacao local->nuvem que roda logo depois (dentro do
    # proprio processar_audio_da_sessao) sobrescrevia a tabela com o conteudo do
    # banco LOCAL — que nao tem a transcricao. Ela se apagava sozinha, e o log
    # dizia "sessao 57 transcrita" com sucesso. Medido em 21/08/2026: as
    # transcricoes 27 e 28 sumiram dos DOIS bancos.
    #
    # Com a trava, a escrita vai pro local e a sincronizacao a leva pra nuvem —
    # que e' a ordem certa, e a mesma da captura.
    forcar_banco_local()

    sessao_id = int(sys.argv[1])
    # try/except em volta de TUDO: sem ele, uma excecao aqui morre com o
    # processo filho e nao chega a lugar nenhum — o Popen do main nao le a
    # saida, e o pai ja' seguiu a vida. Registrar e' o unico jeito de a falha
    # ser descoberta antes de o professor dar falta da aula no relatorio.
    try:
        logger.info(f"[audio] iniciando a transcricao da sessao {sessao_id}")
        resultado = processar_audio_da_sessao(sessao_id, sys.argv[2])
        if resultado is None:
            logger.warning(
                f"[audio] a transcricao da sessao {sessao_id} terminou sem "
                "produzir nada — a aula NAO subiu pro Turso por este caminho"
            )
    except Exception:
        logger.exception(f"[audio] falha ao transcrever a sessao {sessao_id}")
        raise SystemExit(1)
