"""Converte landmarks de pose em features para o classificador.

Modulo unico compartilhado entre a inferencia (cupcam/analytics/classifier.py)
e o treino (tools/train_model.py). Se as duas pontas calculassem as features
separadamente, qualquer divergencia faria o modelo ler lixo em producao sem
levantar erro nenhum — por isso ha um so lugar.

As features sao RELATIVAS AO OMBRO, nao coordenadas brutas: a origem vai pro
centro dos ombros e tudo e' dividido pela largura dos ombros. Isso remove a
translacao (onde a pessoa esta dentro do recorte do YOLO) e a escala (quao
perto da camera ela esta), sobrando so a postura. Medido em 19/08/2026 com
validacao por pessoa (treina numa pessoa, testa em outra): 54,8% com
coordenadas brutas contra 67,8% com features relativas, nas mesmas 3 classes.
"""

from cupcam.config import LANDMARKS_POSE_PERNAS

LANDMARK_OMBRO_ESQUERDO = 11
LANDMARK_OMBRO_DIREITO = 12

# Ombros sobrepostos (pessoa de perfil) zerariam o divisor.
_ESCALA_MINIMA = 1e-6

INDICES_TRONCO = [i for i in range(33) if i not in LANDMARKS_POSE_PERNAS]

COLUNAS_FEATURES = [f"pose_{eixo}{i}" for i in INDICES_TRONCO for eixo in ("x", "y", "z")]


def calcular_features(pontos):
    """Recebe a lista de 33 landmarks de pose e devolve o vetor de features.

    A ordem do vetor casa com COLUNAS_FEATURES.
    """
    ombro_esquerdo = pontos[LANDMARK_OMBRO_ESQUERDO]
    ombro_direito = pontos[LANDMARK_OMBRO_DIREITO]

    origem_x = (ombro_esquerdo.x + ombro_direito.x) / 2
    origem_y = (ombro_esquerdo.y + ombro_direito.y) / 2
    origem_z = (ombro_esquerdo.z + ombro_direito.z) / 2

    delta_x = ombro_esquerdo.x - ombro_direito.x
    delta_y = ombro_esquerdo.y - ombro_direito.y
    escala = max((delta_x**2 + delta_y**2) ** 0.5, _ESCALA_MINIMA)

    valores = []
    for i in INDICES_TRONCO:
        ponto = pontos[i]
        valores.extend(
            [
                (ponto.x - origem_x) / escala,
                (ponto.y - origem_y) / escala,
                (ponto.z - origem_z) / escala,
            ]
        )
    return valores


def calcular_features_dataframe(dados):
    """Mesma transformacao de calcular_features, para um DataFrame do CSV de coleta.

    Usada so pelo treino, onde processar linha a linha seria lento demais.
    Devolve um DataFrame com as colunas COLUNAS_FEATURES. O teste
    tests/test_features_pose.py trava a equivalencia com calcular_features —
    se as duas divergirem, o modelo treinado le lixo em producao.
    """
    import pandas as pd

    origem = {}
    for eixo in ("x", "y", "z"):
        origem[eixo] = (
            dados[f"pose_{eixo}{LANDMARK_OMBRO_ESQUERDO}"]
            + dados[f"pose_{eixo}{LANDMARK_OMBRO_DIREITO}"]
        ) / 2

    delta_x = (
        dados[f"pose_x{LANDMARK_OMBRO_ESQUERDO}"] - dados[f"pose_x{LANDMARK_OMBRO_DIREITO}"]
    )
    delta_y = (
        dados[f"pose_y{LANDMARK_OMBRO_ESQUERDO}"] - dados[f"pose_y{LANDMARK_OMBRO_DIREITO}"]
    )
    escala = ((delta_x**2 + delta_y**2) ** 0.5).clip(lower=_ESCALA_MINIMA)

    colunas = {
        f"pose_{eixo}{i}": (dados[f"pose_{eixo}{i}"] - origem[eixo]) / escala
        for i in INDICES_TRONCO
        for eixo in ("x", "y", "z")
    }
    return pd.DataFrame(colunas)[COLUNAS_FEATURES]
