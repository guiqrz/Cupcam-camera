from ultralytics import YOLO

from cupcam.config import (
    CONFIANCA_MINIMA_CELULAR_MEDIO,
    MODELO_YOLO_PATH,
    TAMANHO_MINIMO_ABSOLUTO_CELULAR_PIXELS,
    YOLO_CLASSE_CELULAR,
    YOLO_CLASSE_PESSOA,
    YOLO_CONFIANCA_MINIMA,
    YOLO_CONFIANCA_MINIMA_CELULAR,
    TAMANHO_MINIMO_CELULAR_PIXELS,
)


def _e_celular_plausivel(confianca, x1, y1, x2, y2):
    """Filtra a deteccao de celular cruzando tamanho da caixa com confianca.

    Um falso positivo aqui forca o rotulo "usando_celular" num aluno atento,
    que e' o erro caro — dai nunca aceitar so' pela confianca.

    A exigencia de confianca ESCALA com o tamanho, em vez de um corte seco de
    tamanho. Medido em 1841 amostras de camera real (19/08, quatro distancias):

      - abaixo de 40px  -> confianca maxima observada 0.33, e' so' ruido; e' a
        faixa do falso positivo do cenario (39x19px). Rejeitar sempre.
      - 40px a 80px     -> celular real a distancia de sala. Aqui os dois grupos
        se separam pela confianca: 147 amostras com >= 0.60 eram celular de
        verdade, 143 com < 0.40 eram ruido. O corte antigo de 80px jogava as
        duas coisas fora junto, perdendo 125 frames de celular legitimo com
        confianca mediana de 0.84.
      - acima de 80px   -> celular perto da camera; o YOLO acerta a caixa mesmo
        de capinha virada, entao a confianca frouxa (0.40) basta.

    Usa o LADO MENOR, nao a media, porque o falso positivo era deitado (39x19px)
    e uma media generosa deixaria passar caixa comprida e fina.
    """
    lado_menor = min(x2 - x1, y2 - y1)
    if lado_menor < TAMANHO_MINIMO_ABSOLUTO_CELULAR_PIXELS:
        return False
    if lado_menor < TAMANHO_MINIMO_CELULAR_PIXELS:
        return confianca >= CONFIANCA_MINIMA_CELULAR_MEDIO
    return confianca >= YOLO_CONFIANCA_MINIMA_CELULAR


class Detector:
    def __init__(self):
        self.modelo = YOLO(MODELO_YOLO_PATH)

    def detectar_pessoas_e_celulares(self, frame, confianca_minima=YOLO_CONFIANCA_MINIMA):
        # Pedir as duas classes na mesma chamada nao dobra o custo: a imagem passa
        # pela rede uma unica vez, "classes" so filtra o que sai no resultado.
        #
        # O "conf" vai no MENOR dos dois limiares porque ele corta na origem, antes
        # de sabermos a classe: com o limiar de pessoa (mais alto) o YOLO engolia
        # 7% do celular real medido antes de qualquer filtro nosso rodar. Cada
        # classe reaplica o seu limiar proprio no laco abaixo.
        conf_yolo = min(confianca_minima, YOLO_CONFIANCA_MINIMA_CELULAR)
        resultados = self.modelo(
            frame,
            classes=[YOLO_CLASSE_PESSOA, YOLO_CLASSE_CELULAR],
            conf=conf_yolo,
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
                    if confianca < confianca_minima:
                        continue
                    pessoas.append((x1, y1, x2, y2))
                elif classe == YOLO_CLASSE_CELULAR and _e_celular_plausivel(
                    confianca, x1, y1, x2, y2
                ):
                    celulares.append((x1, y1, x2, y2))
        return pessoas, celulares
