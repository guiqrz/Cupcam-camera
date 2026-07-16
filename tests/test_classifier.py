from types import SimpleNamespace

import numpy as np
import pytest

from cupcam.analytics.classifier import Classificador, ROTULO_INDETERMINADO


def ponto_falso(valor):
    return SimpleNamespace(x=valor, y=valor, z=valor)


def pessoa_com_pose():
    return SimpleNamespace(pose_landmarks=[ponto_falso(i / 100) for i in range(33)])


def pessoa_sem_pose():
    return SimpleNamespace(pose_landmarks=[])


class ModeloFalso:
    classes_ = np.array(["atento", "desatento", "usando_celular"])

    def predict_proba(self, X):
        return np.array(
            [
                [0.90, 0.05, 0.05],  # confiante em "atento"
                [0.40, 0.35, 0.25],  # incerto -> deve virar indeterminado
                [0.50, 0.30, 0.20],  # exatamente no limiar -> deve passar
            ]
        )


@pytest.fixture(scope="module")
def classificador():
    return Classificador()


@pytest.fixture
def classificador_falso():
    instancia = Classificador.__new__(Classificador)
    instancia.modelo = ModeloFalso()
    return instancia


def test_pessoa_sem_pose_landmarks_vira_indeterminado(classificador):
    rotulos = classificador.classificar_lote([pessoa_sem_pose()])
    assert rotulos == [ROTULO_INDETERMINADO]


def test_caixa_invalida_none_vira_indeterminado(classificador):
    rotulos = classificador.classificar_lote([None])
    assert rotulos == [ROTULO_INDETERMINADO]


def test_lista_vazia_devolve_lista_vazia(classificador):
    assert classificador.classificar_lote([]) == []


def test_pessoa_com_pose_recebe_alguma_classe_conhecida(classificador):
    rotulos = classificador.classificar_lote([pessoa_com_pose()])
    assert rotulos[0] in ("atento", "desatento", "usando_celular", ROTULO_INDETERMINADO)


def test_ordem_e_preservada_com_mistura_de_casos(classificador):
    rotulos = classificador.classificar_lote([pessoa_com_pose(), None, pessoa_sem_pose()])
    assert len(rotulos) == 3
    assert rotulos[1] == ROTULO_INDETERMINADO
    assert rotulos[2] == ROTULO_INDETERMINADO


def test_limiar_de_confianca_barra_previsao_incerta(classificador_falso):
    rotulos = classificador_falso.classificar_lote(
        [pessoa_com_pose(), pessoa_com_pose(), pessoa_com_pose()]
    )
    assert rotulos[0] == "atento"
    assert rotulos[1] == ROTULO_INDETERMINADO
    assert rotulos[2] == "atento"
