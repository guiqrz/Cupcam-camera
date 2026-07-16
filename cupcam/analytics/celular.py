from cupcam.config import MARGEM_CELULAR_PIXELS

LANDMARK_PULSO_ESQUERDO = 15
LANDMARK_PULSO_DIREITO = 16


def _landmark_para_pixel(ponto, caixa_pessoa):
    x1, y1, x2, y2 = caixa_pessoa
    return (x1 + ponto.x * (x2 - x1), y1 + ponto.y * (y2 - y1))


def _ponto_perto_da_caixa(ponto, caixa, margem):
    px, py = ponto
    x1, y1, x2, y2 = caixa
    return (x1 - margem) <= px <= (x2 + margem) and (y1 - margem) <= py <= (y2 + margem)


def _pessoa_segura_celular(caixa_pessoa, resultado_pose, caixa_celular):
    if resultado_pose is None or not resultado_pose.pose_landmarks:
        return False

    pontos = resultado_pose.pose_landmarks
    if len(pontos) <= LANDMARK_PULSO_DIREITO:
        return False

    for indice_pulso in (LANDMARK_PULSO_ESQUERDO, LANDMARK_PULSO_DIREITO):
        pulso = _landmark_para_pixel(pontos[indice_pulso], caixa_pessoa)
        if _ponto_perto_da_caixa(pulso, caixa_celular, MARGEM_CELULAR_PIXELS):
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
