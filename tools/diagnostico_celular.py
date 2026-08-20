"""Diagnostico do porque "usando_celular" nao pega (19/08/2026, rodada 3).

Roda a camera e mede, frame a frame, ONDE a deteccao morre. O sistema real
aplica tres filtros em serie sobre o que o YOLO viu; qualquer um deles sozinho
derruba o rotulo, e ate' agora estavamos adivinhando qual:

  1. lado menor >= TAMANHO_MINIMO_ABSOLUTO_CELULAR_PIXELS (piso absoluto)
  2. confianca >= o exigido PARA O TAMANHO da caixa (escala: caixa media
     exige CONFIANCA_MINIMA_CELULAR_MEDIO, caixa grande so' o limiar frouxo)
  3. pulso perto da caixa (FATOR_DISTANCIA_CELULAR x tamanho do celular)

⚠️ Estes filtros espelham cupcam/vision/detector.py:_e_celular_plausivel. Se um
mudar, mudar o outro junto — um diagnostico defasado aponta o limiar errado.

Cada frame e' classificado pelo PRIMEIRO filtro que o reprova, entao o resumo
final diz diretamente qual limiar mexer. Alem disso separa "pose nao extraida"
de "pulso longe": sem landmarks o filtro 3 nunca pode aprovar, e os relatorios
anteriores confundiam as duas causas, que tem conserto diferente.

Descartavel: e' ferramenta de medicao, nao faz parte do sistema.
"""

import csv
import time
from collections import Counter

import cv2
from ultralytics import YOLO

from cupcam.capture.camera import Camera
from cupcam.config import (
    CONFIANCA_MINIMA_CELULAR_MEDIO,
    FATOR_DISTANCIA_CELULAR,
    MODELO_YOLO_PATH,
    TAMANHO_MINIMO_ABSOLUTO_CELULAR_PIXELS,
    TAMANHO_MINIMO_CELULAR_PIXELS,
    YOLO_CLASSE_CELULAR,
    YOLO_CLASSE_PESSOA,
    YOLO_CONFIANCA_MINIMA,
    YOLO_CONFIANCA_MINIMA_CELULAR,
)
from cupcam.vision.landmarks import ExtractorLandmarks

LANDMARK_PULSO_ESQUERDO = 15
LANDMARK_PULSO_DIREITO = 16

# Confianca baixissima de proposito: queremos ver o celular que o sistema real
# esta descartando, nao repetir o filtro dele.
CONFIANCA_DIAGNOSTICO = 0.05

# Rotulos do veredito por frame, na ordem em que os filtros rodam.
SEM_CELULAR = "1_yolo_nao_viu_celular"
SEM_PESSOA = "2_yolo_nao_viu_pessoa"
ABAIXO_DO_PISO = "3_abaixo_do_piso_de_tamanho"
REPROVOU_CONFIANCA = "4_confianca_abaixo_do_exigido"
SEM_POSE = "5_pose_nao_extraida"
REPROVOU_DISTANCIA = "6_pulso_longe"
APROVADO = "7_APROVADO_usando_celular"

EXPLICACAO = {
    SEM_CELULAR: "YOLO nao viu celular nenhum, nem com conf 0.05. Problema e' o modelo/enquadramento.",
    SEM_PESSOA: "YOLO nao viu pessoa com confianca suficiente. Sem pessoa nao ha' rotulo pra sobrescrever.",
    ABAIXO_DO_PISO: "Caixa menor que o piso absoluto — rejeitada com qualquer confianca. E' a faixa do fantasma.",
    REPROVOU_CONFIANCA: "Confianca abaixo do exigido PARA O TAMANHO da caixa (ver coluna confianca_exigida).",
    SEM_POSE: "MediaPipe nao devolveu landmarks. Sem pulso, o filtro de distancia nunca aprova.",
    REPROVOU_DISTANCIA: "Pulso longe demais da caixa. Subir FATOR_DISTANCIA_CELULAR.",
    APROVADO: "Passou em todos os filtros — o sistema real teria escrito usando_celular.",
}


def _landmark_para_pixel(ponto, caixa_pessoa):
    x1, y1, x2, y2 = caixa_pessoa
    return (x1 + ponto.x * (x2 - x1), y1 + ponto.y * (y2 - y1))


def _distancia_ponto_caixa(ponto, caixa):
    """0 se o ponto esta dentro da caixa; senao a distancia ate' a borda."""
    px, py = ponto
    x1, y1, x2, y2 = caixa
    dx = max(x1 - px, 0, px - x2)
    dy = max(y1 - py, 0, py - y2)
    return (dx**2 + dy**2) ** 0.5


def _menor_distancia_pulso(frame, pessoas, caixa_celular, extrator):
    """Menor distancia de um pulso qualquer ate' a caixa do celular.

    Devolve None quando nenhuma pose foi extraida — caso que precisa ficar
    separado de "longe", porque o conserto e' outro.
    """
    poses = extrator.extrair(frame, pessoas)
    menor = None
    for caixa_pessoa, resultado_pose in zip(pessoas, poses):
        if resultado_pose is None or not resultado_pose.pose_landmarks:
            continue
        pontos = resultado_pose.pose_landmarks
        if len(pontos) <= LANDMARK_PULSO_DIREITO:
            continue
        for indice in (LANDMARK_PULSO_ESQUERDO, LANDMARK_PULSO_DIREITO):
            pulso = _landmark_para_pixel(pontos[indice], caixa_pessoa)
            distancia = _distancia_ponto_caixa(pulso, caixa_celular)
            menor = distancia if menor is None else min(menor, distancia)
    return menor


def _classificar(frame, pessoas, celulares, extrator):
    """Veredito do frame + os numeros que sustentam ele.

    Para no PRIMEIRO filtro reprovado: e' isso que aponta o limiar a mexer.
    """
    if not celulares:
        return SEM_CELULAR, {}

    caixa, confianca = max(celulares, key=lambda item: item[1])
    largura = caixa[2] - caixa[0]
    altura = caixa[3] - caixa[1]
    lado_menor = min(largura, altura)
    tamanho_celular = (largura + altura) / 2
    dados = {
        "confianca": round(confianca, 3),
        "largura": largura,
        "altura": altura,
        "lado_menor": lado_menor,
    }

    if not pessoas:
        return SEM_PESSOA, dados

    # Espelha _e_celular_plausivel do detector real: a exigencia de confianca
    # ESCALA com o tamanho da caixa. Manter os dois em sincronia — a versao
    # anterior deste script ainda testava o corte seco de 80px e por isso
    # relatava como "caixa pequena" frames que o sistema ja' julgava por outro
    # criterio.
    if lado_menor < TAMANHO_MINIMO_ABSOLUTO_CELULAR_PIXELS:
        return ABAIXO_DO_PISO, dados
    confianca_exigida = (
        CONFIANCA_MINIMA_CELULAR_MEDIO
        if lado_menor < TAMANHO_MINIMO_CELULAR_PIXELS
        else YOLO_CONFIANCA_MINIMA_CELULAR
    )
    dados["confianca_exigida"] = confianca_exigida
    if confianca < confianca_exigida:
        return REPROVOU_CONFIANCA, dados

    distancia = _menor_distancia_pulso(frame, pessoas, caixa, extrator)
    if distancia is None:
        return SEM_POSE, dados

    dados["distancia_pulso"] = round(distancia, 1)
    # Fator que ESTE frame precisaria pra passar: mostra o quao perto de passar
    # ele ficou, em vez de so' dizer "reprovou".
    if tamanho_celular > 0:
        dados["fator_necessario"] = round(distancia / tamanho_celular, 2)
    if distancia <= FATOR_DISTANCIA_CELULAR * tamanho_celular:
        return APROVADO, dados
    return REPROVOU_DISTANCIA, dados


def _detectar(modelo, frame):
    """Caixas de pessoa (ja' filtradas pelo limiar real) e de celular (cruas)."""
    resultados = modelo(
        frame,
        classes=[YOLO_CLASSE_PESSOA, YOLO_CLASSE_CELULAR],
        conf=CONFIANCA_DIAGNOSTICO,
        verbose=False,
    )
    pessoas = []
    celulares = []
    for resultado in resultados:
        for box in resultado.boxes:
            classe = int(box.cls[0])
            confianca = float(box.conf[0])
            caixa = tuple(map(int, box.xyxy[0]))
            if classe == YOLO_CLASSE_PESSOA:
                # Pessoa reaplica o limiar dela, igual ao detector real.
                if confianca >= YOLO_CONFIANCA_MINIMA:
                    pessoas.append(caixa)
            elif classe == YOLO_CLASSE_CELULAR:
                celulares.append((caixa, confianca))
    return pessoas, celulares


def _gravar_csv(amostras, caminho):
    """Grava as amostras usando a UNIAO das chaves.

    Frames que param num filtro cedo nao tem distancia nem tamanho, entao a
    primeira amostra sozinha nao serve de cabecalho.
    """
    colunas = []
    for amostra in amostras:
        for chave in amostra:
            if chave not in colunas:
                colunas.append(chave)
    with open(caminho, "w", newline="", encoding="utf-8") as arquivo:
        escritor = csv.DictWriter(arquivo, fieldnames=colunas)
        escritor.writeheader()
        escritor.writerows(amostras)


def main():
    modelo = YOLO(MODELO_YOLO_PATH)
    camera = Camera()
    extrator = ExtractorLandmarks()

    print()
    print("Filtros do sistema real:")
    print("  lado menor  >= {}px (piso absoluto)".format(TAMANHO_MINIMO_ABSOLUTO_CELULAR_PIXELS))
    print("  caixa {}-{}px  -> confianca >= {}".format(
        TAMANHO_MINIMO_ABSOLUTO_CELULAR_PIXELS, TAMANHO_MINIMO_CELULAR_PIXELS, CONFIANCA_MINIMA_CELULAR_MEDIO))
    print("  caixa >= {}px  -> confianca >= {}".format(
        TAMANHO_MINIMO_CELULAR_PIXELS, YOLO_CONFIANCA_MINIMA_CELULAR))
    print("  distancia pulso   <= {} x tamanho do celular".format(FATOR_DISTANCIA_CELULAR))
    print()
    print("Segure o celular na mao e VARIE a distancia da camera. 'q' na JANELA pra sair.")
    print()

    frames = 0
    veredictos = Counter()
    amostras = []

    try:
        while True:
            frame = camera.ler_frame()
            if frame is None:
                break
            frames += 1

            pessoas, celulares = _detectar(modelo, frame)
            veredicto, dados = _classificar(frame, pessoas, celulares, extrator)
            veredictos[veredicto] += 1
            amostras.append({"frame": frames, "veredicto": veredicto, **dados})

            if frames % 15 == 0:
                extras = " ".join("{}={}".format(k, v) for k, v in dados.items())
                print("frame {}: {} {}".format(frames, veredicto, extras))

            cv2.imshow("diagnostico celular - 'q' sai", frame)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break
            time.sleep(0.01)
    finally:
        camera.liberar()
        extrator.liberar()
        cv2.destroyAllWindows()

    print()
    print("=" * 68)
    print("Frames analisados: {}".format(frames))
    print()
    print("ONDE A DETECCAO MORREU (primeiro filtro reprovado):")
    for veredicto, quantidade in sorted(veredictos.items()):
        pct = 100 * quantidade / max(frames, 1)
        print("  {:<28} {:>5} ({:>3.0f}%)".format(veredicto, quantidade, pct))
        print("      {}".format(EXPLICACAO[veredicto]))
    print("=" * 68)

    if amostras:
        saida = "tools/diagnostico_celular_amostras.csv"
        _gravar_csv(amostras, saida)
        print()
        print("{} amostras gravadas em {}".format(len(amostras), saida))
        print("Me avisa que eu leio o arquivo e escolho os limiares com dado.")


if __name__ == "__main__":
    main()
