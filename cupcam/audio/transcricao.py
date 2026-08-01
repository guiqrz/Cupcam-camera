"""Transcricao de audio pra texto, local.

Interface TROCAVEL de proposito: o usuario vai comparar Parakeet e
faster-whisper com o audio da sala real dele, e o vencedor entra por
config.MODELO_ASR sem reescrever nada.

Padrao: Parakeet TDT 0.6B v3. O motivo nao e' velocidade, e' o SILENCIO — o
Whisper inventa frases em trechos sem fala (problema documentado do modelo), e
numa aula com prova, exercicio e pausa isso encheria o resumo de coisa que
ninguem disse. O Parakeet e' transducer/CTC: emite vazio em vez de forcar token.
Por isso o VAD, que seria obrigatorio com Whisper, aqui e' so' otimizacao.

Ver docs/superpowers/specs/2026-07-29-audio-transcricao-e-chat-design.md.
"""

import os


class ErroDeTranscricao(Exception):
    """Falha ao transcrever. Quem chama decide se tenta de novo ou desiste —
    mas o WAV nao pode ser apagado depois disso."""


_IMPLEMENTACOES = {}


def registrar_implementacao(nome, funcao):
    """Registra uma implementacao de ASR sob `nome`.

    Existe pro teste injetar um duble (transcrever de verdade exigiria baixar
    ~670 MB de modelo na CI) e pra trocar de modelo sem editar este arquivo.
    """
    _IMPLEMENTACOES[nome] = funcao


def _parakeet(caminho_wav):
    """Transcreve com Parakeet TDT 0.6B v3 via onnxruntime.

    Import tardio: quem nao vai transcrever nao precisa do modelo baixado, e o
    resto do projeto (inclusive os testes) nao paga o custo do import.

    O runtime real vive em cupcam/audio/parakeet_runtime.py. A primeira chamada
    baixa ~670 MB (int8) e leva segundos pra carregar o modelo — por isso isto
    roda em processo separado, depois da aula.
    """
    from cupcam.audio import parakeet_runtime

    return parakeet_runtime.transcrever_wav(caminho_wav)


registrar_implementacao("parakeet", _parakeet)


def transcrever(caminho_wav, modelo=None):
    """Transcreve o WAV. Devolve {texto, modelo, trechos}.

    `trechos` sao pedacos com tempo (segundo_inicio/segundo_fim), usados depois
    pra cruzar o que estava sendo dito com a queda de atencao daquele minuto.
    Implementacao que nao entrega trechos devolve lista vazia — contrato aceita.
    """
    from cupcam.config import MODELO_ASR

    nome = modelo if modelo is not None else MODELO_ASR

    if nome not in _IMPLEMENTACOES:
        raise ErroDeTranscricao(
            f"modelo de transcricao desconhecido: {nome!r} "
            f"(registrados: {sorted(_IMPLEMENTACOES)})"
        )
    if not os.path.exists(caminho_wav):
        raise ErroDeTranscricao(f"audio nao encontrado: {caminho_wav}")

    bruto = _IMPLEMENTACOES[nome](caminho_wav)
    return {
        "texto": bruto.get("texto", ""),
        "modelo": nome,
        "trechos": bruto.get("trechos") or [],
    }
