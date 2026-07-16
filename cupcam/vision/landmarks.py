import contextlib
import os
import urllib.request
from pathlib import Path
import cv2
import mediapipe as mp
from mediapipe.tasks.python import vision
from mediapipe.tasks.python.core.base_options import BaseOptions
from mediapipe.tasks.python.vision.core.vision_task_running_mode import VisionTaskRunningMode

from cupcam.config import MODELO_HOLISTIC_PATH

_MODELO_URL = (
    "https://storage.googleapis.com/mediapipe-models/"
    "holistic_landmarker/holistic_landmarker/float16/latest/holistic_landmarker.task"
)


@contextlib.contextmanager
def _silenciar_stderr_nativo():
    """Abafa o log nativo (C++) do MediaPipe (XNNPACK, NORM_RECT, etc.).

    GLOG_minloglevel/TF_CPP_MIN_LOG_LEVEL nao tem efeito nesse build do
    MediaPipe pro Windows — a saida vai direto pro file descriptor do stderr,
    contornando o sys.stderr do Python. Redirecionar o fd e' o unico jeito
    confirmado de suprimir sem perder nossos proprios prints (que vao pro stdout).
    """
    stderr_fd = 2
    salvo = os.dup(stderr_fd)
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, stderr_fd)
        yield
    finally:
        os.dup2(salvo, stderr_fd)
        os.close(devnull)
        os.close(salvo)


def _garantir_modelo():
    caminho = Path(MODELO_HOLISTIC_PATH)
    if not caminho.exists():
        caminho.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(_MODELO_URL, caminho)


class ExtractorLandmarks:
    def __init__(self):
        _garantir_modelo()
        options = vision.HolisticLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=MODELO_HOLISTIC_PATH),
            running_mode=VisionTaskRunningMode.IMAGE,
        )
        with _silenciar_stderr_nativo():
            self.holistic = vision.HolisticLandmarker.create_from_options(options)

    def extrair(self, frame, boxes):
        resultados = []
        for (x1, y1, x2, y2) in boxes:
            recorte = frame[y1:y2, x1:x2]
            if recorte.size == 0:
                resultados.append(None)
                continue
            recorte_rgb = cv2.cvtColor(recorte, cv2.COLOR_BGR2RGB)
            recorte_rgb = cv2.resize(recorte_rgb, (256, 256))
            mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=recorte_rgb)
            with _silenciar_stderr_nativo():
                resultado = self.holistic.detect(mp_image)
            resultados.append(resultado)
        return resultados

    def liberar(self):
        self.holistic.close()
