import csv
from pathlib import Path

import cv2

from cupcam.capture.camera import Camera
from cupcam.vision.detector import Detector
from cupcam.vision.landmarks import ExtractorLandmarks

CONFIGURACAO = "pose"  # "pose", "pose_maos" ou "completo"

ROTULOS = {ord("1"): "atento", ord("2"): "desatento", ord("3"): "usando_celular"}


def _obter_csv_path():
    nome = input("Nome do coletor (Enter para usar padrao): ").strip()
    sufixo = f"_{nome}" if nome else ""
    return Path(f"tools/coords_{CONFIGURACAO}{sufixo}.csv")


def _extrair_valores(landmarks_lista):
    valores = []
    for ponto in landmarks_lista:
        valores.extend([ponto.x, ponto.y, ponto.z])
    return valores


def _montar_linha(resultado):
    linha = _extrair_valores(resultado.pose_landmarks)
    if CONFIGURACAO in ("pose_maos", "completo"):
        linha += _extrair_valores(resultado.left_hand_landmarks)
        linha += _extrair_valores(resultado.right_hand_landmarks)
    if CONFIGURACAO == "completo":
        linha += _extrair_valores(resultado.face_landmarks)
    return linha


def _gerar_cabecalho():
    cabecalho = ["classe"]
    cabecalho += [f"pose_{eixo}{i}" for i in range(33) for eixo in ("x", "y", "z")]
    if CONFIGURACAO in ("pose_maos", "completo"):
        cabecalho += [f"mao_esq_{eixo}{i}" for i in range(21) for eixo in ("x", "y", "z")]
        cabecalho += [f"mao_dir_{eixo}{i}" for i in range(21) for eixo in ("x", "y", "z")]
    if CONFIGURACAO == "completo":
        cabecalho += [f"rosto_{eixo}{i}" for i in range(478) for eixo in ("x", "y", "z")]
    return cabecalho


def main():
    csv_path = _obter_csv_path()

    camera = None
    extrator = None
    arquivo_csv = None
    rotulo_ativo = None
    total_gravado = 0

    try:
        camera = Camera()
        detector = Detector()
        extrator = ExtractorLandmarks()

        arquivo_existe = csv_path.exists()
        arquivo_csv = open(csv_path, mode="a", newline="")
        escritor = csv.writer(arquivo_csv)
        if not arquivo_existe:
            escritor.writerow(_gerar_cabecalho())

        while True:
            frame = camera.ler_frame()
            if frame is None:
                break

            # Usa o mesmo YOLO do cupcam/main.py para recortar a pessoa antes do
            # MediaPipe — se a coleta usasse o frame inteiro (como antes), o
            # modelo aprenderia um enquadramento diferente do que ve em producao.
            boxes, _ = detector.detectar_pessoas_e_celulares(frame)
            resultado = None
            if boxes:
                resultado = extrator.extrair(frame, [boxes[0]])[0]

            if rotulo_ativo and resultado is not None and resultado.pose_landmarks:
                linha = [rotulo_ativo] + _montar_linha(resultado)
                escritor.writerow(linha)
                total_gravado += 1

            if boxes:
                x1, y1, x2, y2 = boxes[0]
                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)

            status_pessoa = "sim" if boxes else "nao"
            texto = (
                f"Rotulo: {rotulo_ativo or '-'} | Gravados: {total_gravado} "
                f"| Pessoa detectada: {status_pessoa}"
            )
            cv2.putText(frame, texto, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
            cv2.imshow("CUPCAM - Coleta de Dados", frame)

            tecla = cv2.waitKey(1) & 0xFF
            if tecla in ROTULOS:
                rotulo_ativo = ROTULOS[tecla]
            elif tecla == ord(" "):
                rotulo_ativo = None
            elif tecla == ord("q"):
                break

    finally:
        if arquivo_csv is not None:
            arquivo_csv.close()
        if camera is not None:
            camera.liberar()
        if extrator is not None:
            extrator.liberar()
        cv2.destroyAllWindows()
        print(f"Coleta encerrada. Total de linhas gravadas: {total_gravado} em {csv_path}")


if __name__ == "__main__":
    main()
