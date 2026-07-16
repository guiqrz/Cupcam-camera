import random
from types import SimpleNamespace

from cupcam.analytics.aggregator import Agregador
from cupcam.analytics.classifier import Classificador, ROTULO_INDETERMINADO


def ponto_falso():
    return SimpleNamespace(x=random.random(), y=random.random(), z=random.random())


def pessoa_com_pose():
    return SimpleNamespace(pose_landmarks=[ponto_falso() for _ in range(33)])


def pessoa_sem_pose():
    return SimpleNamespace(pose_landmarks=[])


def test_classificador_e_agregador_funcionam_juntos_com_modelo_real(relogio):
    classificador = Classificador()
    agregador = Agregador()

    agregador.adicionar(classificador.classificar_lote([]))
    agregador.adicionar(classificador.classificar_lote([pessoa_com_pose()]))
    agregador.adicionar(classificador.classificar_lote([pessoa_sem_pose()]))

    assert agregador.calcular_se_pronto() is None

    relogio["agora"] = 1.0
    resultado = agregador.calcular_se_pronto()

    assert resultado["frames_processados"] == 3
    assert resultado["total_amostras"] == 2  # frame vazio nao contribui amostra
    assert ROTULO_INDETERMINADO in resultado["percentuais"]


def test_quatro_pessoas_por_frame_com_modelo_real(relogio):
    """Fase 8: o pipeline de comportamento precisa lidar com uma turma de verdade
    (>= 4 pessoas por frame), nao so' com o cenario de 1 pessoa dos testes acima.

    Usa o modelo .pkl real: 4 poses por frame, varios frames — a media de pessoas
    por frame tem que sair exatamente 4, cada pessoa tem que receber um rotulo
    valido, e os percentuais precisam somar ~100% (nenhuma amostra some no caminho).
    """
    classificador = Classificador()
    agregador = Agregador()
    rotulos_validos = set(classificador.modelo.classes_) | {ROTULO_INDETERMINADO}

    frames = 5
    for _ in range(frames):
        rotulos = classificador.classificar_lote([pessoa_com_pose() for _ in range(4)])
        assert len(rotulos) == 4
        assert all(rotulo in rotulos_validos for rotulo in rotulos)
        agregador.adicionar(rotulos)

    relogio["agora"] = 1.0
    resultado = agregador.calcular_se_pronto()

    assert resultado["frames_processados"] == frames
    assert resultado["total_amostras"] == frames * 4
    assert resultado["media_pessoas_por_frame"] == 4.0
    assert abs(sum(resultado["percentuais"].values()) - 1.0) < 1e-9
