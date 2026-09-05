import csv
from pathlib import Path

import cv2

from cupcam.capture.camera import Camera
from cupcam.vision.detector import Detector
from cupcam.vision.landmarks import ExtractorLandmarks

CONFIGURACAO = "pose"  # "pose", "pose_maos" ou "completo"

# Nao ha tecla para "usando_celular": quem decide uso de celular e' o YOLO, em
# cupcam/analytics/celular.py, que sobrescreve o rotulo quando ve um celular perto
# do pulso. Medido em 19/08/2026: pro esqueleto, "desatento" e "usando_celular"
# sao a mesma postura, entao rotular a mao so confundia o classificador de pose.
ROTULOS = {ord("1"): "atento", ord("2"): "desatento"}

# Grava 1 frame a cada N, nao todos. A camera roda a ~15 FPS, entao frames
# vizinhos sao quase identicos: gravar todos incha o CSV sem acrescentar sinal
# (e' a mesma redundancia que fazia o train_test_split aleatorio imprimir 96,75%
# pra um modelo que acertava 51% em pessoa nova). Medido em 19/08/2026
# subamostrando o dataset existente: 1 a cada 5 frames da' 84,4% contra 84,2% com
# todos os frames — 80% das linhas eram redundancia pura. 3 e' margem de
# seguranca sobre esse 5, e ainda corta dois tercos do volume. So em 1 a cada 10
# o acerto comeca a cair (81,9%).
GRAVAR_1_FRAME_A_CADA = 3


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


def _encerrar(csv_path, total_gravado, criou_o_arquivo):
    """Fecha a coleta dizendo alto quando ela nao gravou nada.

    Apaga o CSV so' quando ESTA execucao o criou e nao gravou linha nenhuma: o
    arquivo nasce com cabecalho assim que a coleta abre, entao um encerramento
    vazio deixava pra tras um cadaver de 869 bytes indistinguivel de uma coleta
    de verdade. Um arquivo que ja' existia antes nunca e' apagado — ele carrega
    as linhas das rodadas anteriores, e o modo append e' justamente pra isso.
    """
    if total_gravado > 0:
        print(f"Coleta encerrada. Total de linhas gravadas: {total_gravado} em {csv_path}")
        return

    print("\n" + "!" * 70)
    print("ATENCAO: a coleta terminou SEM GRAVAR NENHUMA LINHA.")
    print("Causas comuns: nao apertar 1 ou 2 pra escolher o rotulo, ou o")
    print("MediaPipe nao ler pose nenhuma nos recortes do YOLO.")
    if criou_o_arquivo:
        csv_path.unlink(missing_ok=True)
        print(f"O arquivo vazio foi apagado: {csv_path}")
    else:
        print(f"O arquivo anterior foi preservado: {csv_path}")
    print("!" * 70)


def main():
    csv_path = _obter_csv_path()

    camera = None
    extrator = None
    arquivo_csv = None
    rotulo_ativo = None
    total_gravado = 0
    frames_com_rotulo = 0
    criou_o_arquivo = False

    try:
        camera = Camera()
        detector = Detector()
        extrator = ExtractorLandmarks()

        arquivo_existe = csv_path.exists()
        criou_o_arquivo = not arquivo_existe
        arquivo_csv = open(csv_path, mode="a", newline="")
        escritor = csv.writer(arquivo_csv)
        if not arquivo_existe:
            escritor.writerow(_gerar_cabecalho())

        while True:
            frame = camera.ler_frame()
            if frame is None:
                break

            # Usa o mesmo YOLO do cupcam/main.py para recortar as pessoas antes do
            # MediaPipe — se a coleta usasse o frame inteiro (como antes), o
            # modelo aprenderia um enquadramento diferente do que ve em producao.
            boxes, _ = detector.detectar_pessoas_e_celulares(frame)

            # TODAS as pessoas do frame sao gravadas, nao so a primeira caixa: cada
            # uma vira uma linha propria com o mesmo rotulo. E' o que permite coletar
            # com uma sala inteira de uma vez, e de quebra da' variacao de
            # enquadramento (distancia e angulo diferentes) de graca.
            resultados = extrator.extrair(frame, boxes) if boxes else []

            gravados_no_frame = 0
            # O contador so anda com rotulo ativo, entao pausar e voltar nao muda
            # quais frames caem na peneira. O teste do resto e' feito ANTES de
            # incrementar para que o primeiro frame de cada rotulo ja grave — se
            # apertar a tecla nao gravasse nada por dois frames, a coleta pareceria
            # travada.
            deve_gravar = rotulo_ativo and frames_com_rotulo % GRAVAR_1_FRAME_A_CADA == 0
            if rotulo_ativo:
                frames_com_rotulo += 1
            if deve_gravar:
                for resultado in resultados:
                    # Pessoa muito cortada pela borda ou de costas nao produz pose;
                    # gravar isso encheria o CSV de linha sem sinal nenhum.
                    if resultado is None or not resultado.pose_landmarks:
                        continue
                    escritor.writerow([rotulo_ativo] + _montar_linha(resultado))
                    gravados_no_frame += 1
                total_gravado += gravados_no_frame

            for indice, (x1, y1, x2, y2) in enumerate(boxes):
                # Verde = pose lida (esta sendo gravada); vermelho = detectada mas sem
                # pose, entao essa pessoa NAO entra no CSV. Sem essa distincao da' pra
                # coletar uma sessao inteira achando que dez pessoas estao entrando
                # quando so tres estao.
                tem_pose = (
                    indice < len(resultados)
                    and resultados[indice] is not None
                    and resultados[indice].pose_landmarks
                )
                cor = (0, 255, 0) if tem_pose else (0, 0, 255)
                cv2.rectangle(frame, (x1, y1), (x2, y2), cor, 2)

            com_pose = sum(
                1 for r in resultados if r is not None and r.pose_landmarks
            )
            texto = (
                f"Rotulo: {rotulo_ativo or '-'} | Gravados: {total_gravado} "
                f"| Pessoas: {com_pose}/{len(boxes)} com pose"
            )
            cv2.putText(frame, texto, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)

            # Dois motivos DIFERENTES pra nada ser gravado, e o segundo era
            # invisivel ate' 04/09/2026: sem apertar 1 ou 2 o rotulo fica None, o
            # aviso antigo (preso a `rotulo_ativo`) nunca disparava, e a tela so'
            # mostrava "Rotulo: - | Gravados: 0" — facil de nao notar enquanto se
            # posiciona gente na sala. Duas das cinco gravacoes de 02/09/2026 se
            # perderam assim, e a falha so' apareceu na hora de treinar.
            if boxes and rotulo_ativo and com_pose == 0:
                aviso = "NADA SENDO GRAVADO - nenhuma pose lida"
            elif boxes and not rotulo_ativo:
                aviso = "NADA SENDO GRAVADO - aperte 1 ou 2 pra escolher o rotulo"
            else:
                aviso = None
            if aviso is not None:
                cv2.putText(
                    frame,
                    aviso,
                    (10, 60),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 0, 255),
                    2,
                )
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
        _encerrar(csv_path, total_gravado, criou_o_arquivo)


if __name__ == "__main__":
    main()
