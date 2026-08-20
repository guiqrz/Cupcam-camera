from types import SimpleNamespace

import numpy as np
import pytest

from cupcam.analytics.classifier import Classificador, ROTULO_INDETERMINADO
from cupcam.analytics.features_pose import (
    LANDMARK_OMBRO_DIREITO,
    LANDMARK_OMBRO_ESQUERDO,
)


def ponto_falso(valor):
    return SimpleNamespace(x=valor, y=valor, z=valor)


def pessoa_com_pose():
    """Pose com ombros separados de verdade — pontos identicos em x/y/z zerariam a
    largura dos ombros e testariam so o caminho degenerado da normalizacao."""
    pontos = [SimpleNamespace(x=0.5 + i / 100, y=0.4 + i / 90, z=i / 200) for i in range(33)]
    pontos[LANDMARK_OMBRO_ESQUERDO] = SimpleNamespace(x=0.62, y=0.45, z=0.02)
    pontos[LANDMARK_OMBRO_DIREITO] = SimpleNamespace(x=0.38, y=0.46, z=0.03)
    return SimpleNamespace(pose_landmarks=pontos)


def pessoa_sem_pose():
    return SimpleNamespace(pose_landmarks=[])


class ModeloFalso:
    classes_ = np.array(["atento", "desatento"])

    def predict_proba(self, X):
        return np.array(
            [
                [0.90, 0.10],  # confiante em "atento"
                [0.45, 0.55],  # incerto -> deve virar indeterminado
                [0.60, 0.40],  # exatamente no limiar -> deve passar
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
    assert rotulos[0] in ("atento", "desatento", ROTULO_INDETERMINADO)


def test_modelo_em_producao_nao_classifica_celular(classificador):
    """Uso de celular e' decidido pelo YOLO em cupcam/analytics/celular.py, que
    sobrescreve o rotulo depois. Se o .pkl voltar a ter essa classe, o
    classificador de pose passa a opinar sobre celular por conta propria."""
    assert set(classificador.modelo.classes_) == {"atento", "desatento"}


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
