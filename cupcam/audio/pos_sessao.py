"""Depois que a sessao encerra: transcreve, grava no banco, apaga o audio.

Roda FORA do loop de visao, em processo separado. Se rodasse dentro do main,
disputaria CPU e memoria com YOLO + MediaPipe exatamente durante a aula — e a
captura, que ja esta em producao, nao pode regredir por causa de feature nova.

Regra do ciclo de vida do audio:
- sucesso  -> apaga o WAV (mesmo principio da foto original do aluno)
- falha    -> MANTEM o WAV, pra tentar de novo, marca a linha como falhou e loga
- sem fala -> apaga o WAV e marca a linha como falhou (nao ha o que tentar de novo)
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


def processar_audio_da_sessao(
    sessao_id, caminho_wav, transcrever=None, iniciar=None, concluir=None, falhar=None
):
    """Transcreve o audio da sessao. Devolve o id da transcricao, ou None.

    O ciclo de vida mudou em 30/07/2026: a linha nasce em 'transcrevendo' ANTES
    de o modelo rodar, e vira 'pronta' ou 'falhou' depois. Antes ela so' existia
    no sucesso, e a tela nao tinha como distinguir "processando" de "esta aula
    nao teve audio".

    Os callbacks sao injetaveis pro teste rodar sem modelo de centenas de MB e
    sem banco. Em producao ficam None e o modulo usa os de verdade.
    """
    from cupcam.persistencia.banco import (
        concluir_transcricao,
        falhar_transcricao,
        iniciar_transcricao,
    )

    transcrever = transcrever or modulo_transcricao.transcrever
    iniciar = iniciar or iniciar_transcricao
    concluir = concluir or concluir_transcricao
    falhar = falhar or falhar_transcricao

    if not os.path.exists(caminho_wav):
        # Sem audio nao ha o que rastrear: criar a linha faria a tela dizer
        # "transcrevendo" pra uma aula que nunca gravou nada.
        logger.warning(f"[audio] nada a transcrever: {caminho_wav} nao existe")
        return None

    duracao = _duracao_do_wav(caminho_wav)

    try:
        transcricao_id = iniciar(sessao_id)
    except Exception as erro:
        logger.warning(f"[audio] falha ao abrir a transcricao da sessao {sessao_id}: {erro!r}")
        return None

    try:
        resultado = transcrever(caminho_wav)
    except Exception as erro:
        # WAV preservado de proposito: e' o que torna o "tentar de novo" possivel.
        logger.warning(f"[audio] falha ao transcrever a sessao {sessao_id}: {erro!r}")
        _marcar_falha(falhar, transcricao_id, erro)
        return None

    if not resultado.get("texto", "").strip():
        logger.info(f"[audio] sessao {sessao_id} sem fala reconhecida; audio descartado")
        _marcar_falha(falhar, transcricao_id, "nenhuma fala reconhecida no audio")
        _apagar(caminho_wav)
        return None

    try:
        concluir(
            transcricao_id=transcricao_id,
            texto=resultado["texto"],
            modelo=resultado["modelo"],
            duracao_seg=duracao,
            trechos=resultado["trechos"],
        )
    except Exception as erro:
        logger.warning(
            f"[audio] falha ao gravar a transcricao da sessao {sessao_id}: {erro!r}"
        )
        _marcar_falha(falhar, transcricao_id, erro)
        return None

    _apagar(caminho_wav)
    logger.info(f"[audio] sessao {sessao_id} transcrita (transcricao {transcricao_id})")
    return transcricao_id


def _marcar_falha(falhar, transcricao_id, erro):
    """Registra a falha sem deixar um erro AQUI mascarar o erro original.

    Se o proprio banco estiver fora, o log ja tem o motivo verdadeiro — perder o
    rastro dele por causa de uma excecao secundaria seria pior.
    """
    try:
        falhar(transcricao_id, erro)
    except Exception as erro_ao_falhar:
        logger.warning(f"[audio] nao consegui marcar a falha: {erro_ao_falhar!r}")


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
