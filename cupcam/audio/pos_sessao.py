"""Depois que a sessao encerra: transcreve, grava no banco, apaga o audio.

Roda FORA do loop de visao, em processo separado. Se rodasse dentro do main,
disputaria CPU e memoria com YOLO + MediaPipe exatamente durante a aula — e a
captura, que ja esta em producao, nao pode regredir por causa de feature nova.

Regra do ciclo de vida do audio:
- sucesso  -> apaga o WAV (mesmo principio da foto original do aluno)
- falha    -> MANTEM o WAV, pra tentar de novo, e loga
- sem fala -> apaga o WAV e nao grava nada (nao ha o que tentar de novo)
"""

import logging
import os
import wave

from cupcam.audio import transcricao as modulo_transcricao
from cupcam.config import MANTER_AUDIO

logger = logging.getLogger("cupcam")


def _duracao_do_wav(caminho):
    """Duracao em segundos, ou None se o arquivo nao for um WAV legivel.

    Duracao e' informacao ACESSORIA: sem ela a transcricao ainda vale. Por isso
    qualquer defeito no arquivo vira None em vez de excecao.

    EOFError entra na lista junto com wave.Error porque o modulo `wave` levanta
    EOFError (nao wave.Error) num arquivo cortado no meio — o caso real de uma
    queda de energia durante a aula. Deixar escapar mataria o pos-sessao inteiro
    e o audio nunca seria transcrito.
    """
    try:
        with wave.open(caminho) as arquivo:
            taxa = arquivo.getframerate()
            return int(arquivo.getnframes() / taxa) if taxa else None
    except (wave.Error, EOFError, OSError):
        return None


def processar_audio_da_sessao(sessao_id, caminho_wav, transcrever=None, gravar=None):
    """Transcreve o audio da sessao e grava. Devolve o id, ou None se nao gravou.

    `transcrever` e `gravar` sao injetaveis pro teste rodar sem modelo de centenas de MB
    e sem banco. Em producao ficam None e o modulo usa os de verdade.
    """
    from cupcam.persistencia.banco import gravar_transcricao

    transcrever = transcrever or modulo_transcricao.transcrever
    gravar = gravar or gravar_transcricao

    if not os.path.exists(caminho_wav):
        logger.warning(f"[audio] nada a transcrever: {caminho_wav} nao existe")
        return None

    duracao = _duracao_do_wav(caminho_wav)

    try:
        resultado = transcrever(caminho_wav)
    except Exception as erro:
        # WAV preservado de proposito: da' pra rodar de novo depois.
        logger.warning(f"[audio] falha ao transcrever a sessao {sessao_id}: {erro!r}")
        return None

    if not resultado.get("texto", "").strip():
        logger.info(f"[audio] sessao {sessao_id} sem fala reconhecida; audio descartado")
        _apagar(caminho_wav)
        return None

    try:
        transcricao_id = gravar(
            sessao_id=sessao_id,
            texto=resultado["texto"],
            modelo=resultado["modelo"],
            duracao_seg=duracao,
            trechos=resultado["trechos"],
        )
    except Exception as erro:
        logger.warning(
            f"[audio] falha ao gravar a transcricao da sessao {sessao_id}: {erro!r}"
        )
        return None

    _apagar(caminho_wav)
    logger.info(f"[audio] sessao {sessao_id} transcrita (transcricao {transcricao_id})")
    return transcricao_id


def _apagar(caminho):
    """Apaga o WAV, a menos que MANTER_AUDIO peca pra guardar.

    A flag e' de TESTE (ver cupcam/config.py): serve pra escutar o audio e
    conferir contra o texto enquanto o microfone e o modelo sao calibrados. Em
    producao fica desligada, e o audio some assim que a transcricao sai.
    """
    if MANTER_AUDIO:
        logger.info(f"[audio] CUPCAM_MANTER_AUDIO ligado: {caminho} preservado")
        return
    try:
        os.remove(caminho)
    except OSError as erro:
        logger.warning(f"[audio] nao consegui apagar {caminho}: {erro!r}")
