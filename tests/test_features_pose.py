"""As features de pose sao calculadas em dois lugares: linha a linha na inferencia
(calcular_features) e vetorizada no treino (calcular_features_dataframe). Se as
duas divergirem, o modelo treinado le lixo em producao e nada levanta erro —
por isso a equivalencia esta travada em teste."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from cupcam.analytics.features_pose import (
    COLUNAS_FEATURES,
    INDICES_TRONCO,
    LANDMARK_OMBRO_DIREITO,
    LANDMARK_OMBRO_ESQUERDO,
    calcular_features,
    calcular_features_dataframe,
)


def pose_aleatoria(semente):
    gerador = np.random.default_rng(semente)
    return [
        SimpleNamespace(x=float(x), y=float(y), z=float(z))
        for x, y, z in gerador.random((33, 3))
    ]


def para_dataframe(poses):
    linhas = []
    for pontos in poses:
        linha = {}
        for i, ponto in enumerate(pontos):
            linha[f"pose_x{i}"] = ponto.x
            linha[f"pose_y{i}"] = ponto.y
            linha[f"pose_z{i}"] = ponto.z
        linhas.append(linha)
    return pd.DataFrame(linhas)


def test_as_duas_implementacoes_dao_o_mesmo_vetor():
    poses = [pose_aleatoria(semente) for semente in range(5)]

    esperado = np.array([calcular_features(pontos) for pontos in poses])
    obtido = calcular_features_dataframe(para_dataframe(poses)).to_numpy()

    np.testing.assert_allclose(obtido, esperado, rtol=1e-9, atol=1e-12)


def test_colunas_do_dataframe_estao_na_ordem_do_vetor():
    resultado = calcular_features_dataframe(para_dataframe([pose_aleatoria(0)]))
    assert list(resultado.columns) == COLUNAS_FEATURES


def test_pernas_ficam_de_fora():
    assert len(COLUNAS_FEATURES) == len(INDICES_TRONCO) * 3
    assert all(i < 25 for i in INDICES_TRONCO)


def test_mesma_postura_em_posicoes_e_escalas_diferentes_da_o_mesmo_vetor():
    """O ponto da normalizacao: onde a pessoa esta no recorte e quao perto da
    camera ela esta nao podem mudar a classificacao — so a postura pode."""
    base = pose_aleatoria(7)
    deslocada_e_maior = [
        SimpleNamespace(x=p.x * 3 + 0.4, y=p.y * 3 - 0.2, z=p.z * 3 + 0.1) for p in base
    ]

    np.testing.assert_allclose(
        calcular_features(deslocada_e_maior), calcular_features(base), rtol=1e-9, atol=1e-12
    )


def test_ombros_sobrepostos_nao_dividem_por_zero():
    """Pessoa exatamente de perfil zera a largura dos ombros."""
    pontos = pose_aleatoria(3)
    pontos[LANDMARK_OMBRO_ESQUERDO] = SimpleNamespace(x=0.5, y=0.5, z=0.0)
    pontos[LANDMARK_OMBRO_DIREITO] = SimpleNamespace(x=0.5, y=0.5, z=0.0)

    vetor = calcular_features(pontos)
    assert len(vetor) == len(COLUNAS_FEATURES)
    assert all(np.isfinite(vetor))

    vetorizado = calcular_features_dataframe(para_dataframe([pontos])).to_numpy()[0]
    assert np.all(np.isfinite(vetorizado))
    np.testing.assert_allclose(vetorizado, vetor, rtol=1e-9, atol=1e-12)


def test_centro_dos_ombros_vira_a_origem():
    pontos = pose_aleatoria(11)
    vetor = np.array(calcular_features(pontos))

    posicao_esquerdo = INDICES_TRONCO.index(LANDMARK_OMBRO_ESQUERDO) * 3
    posicao_direito = INDICES_TRONCO.index(LANDMARK_OMBRO_DIREITO) * 3

    # Os dois ombros sao simetricos em torno da origem por construcao.
    for deslocamento in range(3):
        assert vetor[posicao_esquerdo + deslocamento] == pytest.approx(
            -vetor[posicao_direito + deslocamento], abs=1e-12
        )
