from ultralytics import YOLO

from cupcam.config import (
    MODELO_YOLO_PATH,
    YOLO_CLASSE_CELULAR,
    YOLO_CLASSE_PESSOA,
    YOLO_CONFIANCA_MINIMA,
    YOLO_CONFIANCA_MINIMA_CELULAR,
)


class Detector:
    def __init__(self):
        self.modelo = YOLO(MODELO_YOLO_PATH)

    def detectar_pessoas_e_celulares(self, frame, confianca_minima=YOLO_CONFIANCA_MINIMA):
        # Pedir as duas classes na mesma chamada nao dobra o custo: a imagem passa
        # pela rede uma unica vez, "classes" so filtra o que sai no resultado.
        resultados = self.modelo(
            frame,
            classes=[YOLO_CLASSE_PESSOA, YOLO_CLASSE_CELULAR],
            conf=confianca_minima,
            verbose=False,
        )
        pessoas = []
        celulares = []
        for r in resultados:
            for box in r.boxes:
                classe = int(box.cls[0])
                confianca = float(box.conf[0])
                x1, y1, x2, y2 = map(int, box.xyxy[0])
                if classe == YOLO_CLASSE_PESSOA:
                    pessoas.append((x1, y1, x2, y2))
                elif classe == YOLO_CLASSE_CELULAR and confianca >= YOLO_CONFIANCA_MINIMA_CELULAR:
                    # Celular exige mais confianca que pessoa: um falso positivo aqui
                    # forca o rotulo "usando_celular", entao o custo de errar e maior.
                    celulares.append((x1, y1, x2, y2))
        return pessoas, celulares
