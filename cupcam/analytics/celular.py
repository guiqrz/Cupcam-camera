from cupcam.config import FATOR_DISTANCIA_CELULAR

LANDMARK_PULSO_ESQUERDO = 15
LANDMARK_PULSO_DIREITO = 16


def _landmark_para_pixel(ponto, caixa_pessoa):
    x1, y1, x2, y2 = caixa_pessoa
    return (x1 + ponto.x * (x2 - x1), y1 + ponto.y * (y2 - y1))


def _distancia_ponto_caixa(ponto, caixa):
    """Distancia euclidiana do ponto ate' a borda da caixa; 0 se esta dentro."""
    px, py = ponto
    x1, y1, x2, y2 = caixa
    dx = max(x1 - px, 0, px - x2)
    dy = max(y1 - py, 0, py - y2)
    return (dx**2 + dy**2) ** 0.5


def _ponto_perto_da_caixa(ponto, caixa, fator):
    """Perto = a distancia cabe em "fator" vezes o tamanho da propria caixa.

    Margem fixa em pixels nao servia: a mesma mao a 1m e a 2m da camera produz
    distancias completamente diferentes. Como o celular tambem aparece maior
    quando esta mais perto, dividir a distancia pelo tamanho dele cancela a
    escala. Medido em 506 amostras de camera real: 40px fixos pegavam 64% dos
    frames com celular na mao e 30% de um falso positivo do cenario; o fator
    1.0 pega 89% e 3%.
    """
    x1, y1, x2, y2 = caixa
    tamanho_celular = ((x2 - x1) + (y2 - y1)) / 2
    if tamanho_celular <= 0:
        return False
    return _distancia_ponto_caixa(ponto, caixa) <= fator * tamanho_celular


def _pessoa_segura_celular(caixa_pessoa, resultado_pose, caixa_celular):
    if resultado_pose is None or not resultado_pose.pose_landmarks:
        return False

    pontos = resultado_pose.pose_landmarks
    if len(pontos) <= LANDMARK_PULSO_DIREITO:
        return False

    for indice_pulso in (LANDMARK_PULSO_ESQUERDO, LANDMARK_PULSO_DIREITO):
        pulso = _landmark_para_pixel(pontos[indice_pulso], caixa_pessoa)
        if _ponto_perto_da_caixa(pulso, caixa_celular, FATOR_DISTANCIA_CELULAR):
            return True

    return False


def aplicar_deteccao_celular(rotulos, boxes_pessoas, resultados_pose, boxes_celulares):
    """Sobrescreve para "usando_celular" quem tem um celular perto do pulso.

    Um celular so em cima da mesa, longe da mao, nao conta como uso.
    """
    rotulos = list(rotulos)

    for caixa_celular in boxes_celulares:
        for i, (caixa_pessoa, resultado_pose) in enumerate(zip(boxes_pessoas, resultados_pose)):
            if _pessoa_segura_celular(caixa_pessoa, resultado_pose, caixa_celular):
                rotulos[i] = "usando_celular"

    return rotulos
