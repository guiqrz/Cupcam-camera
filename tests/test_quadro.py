"""Codificacao do frame do quadro em JPEG (modo Lousa)."""

import numpy as np

from cupcam.capture import quadro


def _frame_de_teste(largura=64, altura=48):
    """Imagem sintetica com conteudo variado.

    Nao usa um retangulo de cor unica: JPEG comprime area chapada a quase
    nada, e um teste que so' passasse com isso nao diria nada sobre foto de
    quadro de verdade.
    """
    gradiente = np.linspace(0, 255, largura, dtype=np.uint8)
    return np.tile(gradiente, (altura, 1))[:, :, np.newaxis].repeat(3, axis=2)


def test_codifica_o_frame_em_jpeg():
    """Bytes com a assinatura de JPEG — e' o que vai pro banco e pro Gemini."""
    dados = quadro.codificar_jpeg(_frame_de_teste())

    assert isinstance(dados, bytes)
    assert dados[:2] == b"\xff\xd8"  # SOI, o marcador de inicio de JPEG
    assert dados[-2:] == b"\xff\xd9"  # EOI: a imagem esta completa


def test_frame_none_devolve_none():
    """None em vez de excecao: quem chama e' o ciclo da captura, e ali o certo
    e' registrar e seguir, nunca interromper a aula."""
    assert quadro.codificar_jpeg(None) is None


def test_qualidade_maior_gera_arquivo_maior():
    """Prova que o parametro de qualidade chega ao encoder de verdade.

    Importa porque a leitura do quadro depende de o texto continuar legivel:
    se a qualidade fosse ignorada, o padrao poderia estar comprimindo demais
    sem ninguem perceber.
    """
    frame = _frame_de_teste()

    pequeno = quadro.codificar_jpeg(frame, qualidade=20)
    grande = quadro.codificar_jpeg(frame, qualidade=95)

    assert len(grande) > len(pequeno)


def test_qualidade_padrao_preserva_legibilidade():
    """85 e' o padrao escolhido pra o tracado do giz sobreviver a compressao.

    O teste trava o VALOR porque ele foi decidido por um motivo (ver a
    docstring do modulo), e baixa-lo em silencio degradaria a leitura do quadro
    sem quebrar teste nenhum.
    """
    assert quadro.QUALIDADE_JPEG == 85
