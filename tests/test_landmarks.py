import numpy as np
import pytest

from cupcam.vision.landmarks import ExtractorLandmarks


@pytest.fixture(scope="module")
def extrator():
    instancia = ExtractorLandmarks()
    yield instancia
    instancia.liberar()


def test_caixa_invalida_vira_none_mas_preserva_a_contagem(extrator):
    frame = np.random.randint(0, 255, (480, 640, 3), dtype=np.uint8)
    boxes = [
        (10, 10, 10, 10),  # caixa degenerada (largura e altura zero)
        (0, 0, 100, 100),  # caixa valida
    ]

    resultados = extrator.extrair(frame, boxes)

    assert len(resultados) == 2
    assert resultados[0] is None
    assert resultados[1] is not None


def test_lista_de_caixas_vazia_devolve_lista_vazia(extrator):
    frame = np.random.randint(0, 255, (480, 640, 3), dtype=np.uint8)
    assert extrator.extrair(frame, []) == []
