import cv2
from cupcam.config import CAMERA_INDEX, RESOLUCAO_PROCESSAMENTO


class Camera:
    def __init__(self):
        self.captura = cv2.VideoCapture(CAMERA_INDEX)
        if not self.captura.isOpened():
            raise RuntimeError(
                f"Nao foi possivel abrir a camera (indice {CAMERA_INDEX}). "
                "Verifique se ela esta conectada e se nao esta sendo usada por outro programa."
            )
        largura, altura = RESOLUCAO_PROCESSAMENTO
        self.captura.set(cv2.CAP_PROP_FRAME_WIDTH, largura)
        self.captura.set(cv2.CAP_PROP_FRAME_HEIGHT, altura)

    def ler_frame(self):
        ok, frame = self.captura.read()
        if not ok:
            return None
        return frame

    def liberar(self):
        self.captura.release()
