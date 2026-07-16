from cupcam.config import YOLO_CLASSE_CELULAR, YOLO_CLASSE_PESSOA
from cupcam.vision.detector import Detector


class CaixaFalsa:
    def __init__(self, xyxy, classe, confianca):
        self.xyxy = [xyxy]
        self.cls = [classe]
        self.conf = [confianca]


class ResultadoFalso:
    def __init__(self, boxes):
        self.boxes = boxes


def _detector_com_deteccoes(caixas):
    detector = Detector.__new__(Detector)
    detector.modelo = lambda frame, classes, conf, verbose: [ResultadoFalso(caixas)]
    return detector


def test_separa_pessoas_e_celulares_por_classe():
    caixas = [
        CaixaFalsa((0, 0, 50, 50), YOLO_CLASSE_PESSOA, 0.9),
        CaixaFalsa((10, 10, 30, 30), YOLO_CLASSE_CELULAR, 0.9),
    ]
    detector = _detector_com_deteccoes(caixas)

    pessoas, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert pessoas == [(0, 0, 50, 50)]
    assert celulares == [(10, 10, 30, 30)]


def test_celular_com_confianca_abaixo_do_limiar_especifico_e_descartado():
    caixas = [
        CaixaFalsa((0, 0, 50, 50), YOLO_CLASSE_PESSOA, 0.55),
        CaixaFalsa((10, 10, 30, 30), YOLO_CLASSE_CELULAR, 0.55),  # < YOLO_CONFIANCA_MINIMA_CELULAR (0.65)
    ]
    detector = _detector_com_deteccoes(caixas)

    pessoas, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert pessoas == [(0, 0, 50, 50)]
    assert celulares == []


def test_sem_deteccoes_devolve_listas_vazias():
    detector = _detector_com_deteccoes([])

    pessoas, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert pessoas == []
    assert celulares == []
