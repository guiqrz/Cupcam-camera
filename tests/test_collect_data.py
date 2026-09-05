import csv
from types import SimpleNamespace

import numpy as np
import pytest

import tools.collect_data as cd


class CameraFalsa:
    def __init__(self):
        self.liberada = False

    def ler_frame(self):
        return None

    def liberar(self):
        self.liberada = True


def test_camera_e_liberada_mesmo_se_detector_falhar_na_inicializacao(monkeypatch, tmp_path):
    """Bug real (07/07/2026): Camera()/Detector()/ExtractorLandmarks() eram criados
    fora do try/finally — se Detector() falhasse depois da Camera() ja ter aberto,
    a webcam nunca era liberada. Mesmo padrao ja corrigido e testado em cupcam/main.py,
    aplicado aqui."""
    camera_falsa = CameraFalsa()
    monkeypatch.setattr(cd, "Camera", lambda: camera_falsa)
    monkeypatch.setattr(cd, "_obter_csv_path", lambda: tmp_path / "coords_teste.csv")

    def detector_quebrado():
        raise RuntimeError("modelo YOLO corrompido (simulado)")

    monkeypatch.setattr(cd, "Detector", detector_quebrado)

    with pytest.raises(RuntimeError, match="modelo YOLO corrompido"):
        cd.main()

    assert camera_falsa.liberada is True


class ExtratorFalso:
    """Devolve um resultado por caixa, como o ExtractorLandmarks real."""

    def __init__(self, poses_por_caixa):
        self.poses_por_caixa = poses_por_caixa
        self.liberado = False
        self.caixas_recebidas = []

    def extrair(self, frame, boxes):
        self.caixas_recebidas.append(list(boxes))
        return [self.poses_por_caixa.get(caixa) for caixa in boxes]

    def liberar(self):
        self.liberado = True


class DetectorFalso:
    def __init__(self, boxes):
        self.boxes = boxes

    def detectar_pessoas_e_celulares(self, frame):
        return list(self.boxes), []


def resultado_com_pose():
    pontos = [SimpleNamespace(x=0.5, y=0.5, z=0.0) for _ in range(33)]
    return SimpleNamespace(pose_landmarks=pontos)


def resultado_sem_pose():
    return SimpleNamespace(pose_landmarks=[])


class CameraDeFrames:
    """Entrega N frames e depois acaba, encerrando o loop de coleta."""

    def __init__(self, quantidade):
        self.restantes = quantidade
        self.liberada = False

    def ler_frame(self):
        if self.restantes <= 0:
            return None
        self.restantes -= 1
        return np.zeros((240, 320, 3), dtype=np.uint8)

    def liberar(self):
        self.liberada = True


def montar_coleta(monkeypatch, tmp_path, boxes, poses_por_caixa, frames, tecla):
    """Roda cd.main() com camera/detector/extrator/OpenCV falsos e devolve o CSV."""
    csv_path = tmp_path / "coords_teste.csv"
    extrator = ExtratorFalso(poses_por_caixa)

    monkeypatch.setattr(cd, "Camera", lambda: CameraDeFrames(frames))
    monkeypatch.setattr(cd, "Detector", lambda: DetectorFalso(boxes))
    monkeypatch.setattr(cd, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(cd, "_obter_csv_path", lambda: csv_path)

    monkeypatch.setattr(cd.cv2, "rectangle", lambda *a, **k: None)
    monkeypatch.setattr(cd.cv2, "putText", lambda *a, **k: None)
    monkeypatch.setattr(cd.cv2, "imshow", lambda *a, **k: None)
    monkeypatch.setattr(cd.cv2, "destroyAllWindows", lambda: None)
    monkeypatch.setattr(cd.cv2, "waitKey", lambda _: tecla)

    cd.main()
    return csv_path, extrator


def ler_classes(csv_path):
    """Os rotulos gravados, ou [] quando a coleta nao gravou nada.

    Arquivo ausente conta como lista vazia desde 04/09/2026: uma coleta que nao
    grava linha nenhuma agora APAGA o CSV que ela mesma criou, em vez de deixar
    pra tras um cadaver so' com cabecalho, indistinguivel de uma coleta de
    verdade. Ver `_encerrar` em tools/collect_data.py.
    """
    if not csv_path.exists():
        return []
    with open(csv_path, newline="") as f:
        linhas = list(csv.reader(f))
    return [linha[0] for linha in linhas[1:]]  # pula o cabecalho


def test_todas_as_pessoas_do_frame_viram_linha(monkeypatch, tmp_path):
    """Antes de 19/08/2026 a coleta tinha [boxes[0]] e jogava fora todo mundo menos
    a primeira pessoa — coletar com a sala cheia gravava so um aluno."""
    boxes = [(0, 0, 10, 20), (20, 0, 30, 20), (40, 0, 50, 20)]
    poses = {caixa: resultado_com_pose() for caixa in boxes}

    # 2 frames: a tecla so e' lida no fim do frame (waitKey), entao o rotulo passa
    # a valer no segundo — que e' o unico que grava aqui.
    csv_path, extrator = montar_coleta(
        monkeypatch, tmp_path, boxes, poses, frames=2, tecla=ord("1")
    )

    assert ler_classes(csv_path) == ["atento", "atento", "atento"]
    # Todas as caixas vao pro extrator em todo frame, nao so a primeira.
    assert extrator.caixas_recebidas == [boxes, boxes]


def test_pessoa_sem_pose_nao_vira_linha(monkeypatch, tmp_path):
    """Quem o YOLO ve mas o MediaPipe nao consegue ler (de costas, cortado pela
    borda) nao pode entrar no CSV como linha vazia."""
    com, sem = (0, 0, 10, 20), (20, 0, 30, 20)
    poses = {com: resultado_com_pose(), sem: resultado_sem_pose()}

    csv_path, _ = montar_coleta(
        monkeypatch, tmp_path, [com, sem], poses, frames=2, tecla=ord("1")
    )

    assert ler_classes(csv_path) == ["atento"]


def test_sem_rotulo_ativo_nada_e_gravado(monkeypatch, tmp_path):
    boxes = [(0, 0, 10, 20)]
    poses = {boxes[0]: resultado_com_pose()}

    csv_path, _ = montar_coleta(
        monkeypatch, tmp_path, boxes, poses, frames=5, tecla=255  # 255 = nenhuma tecla
    )

    assert ler_classes(csv_path) == []


def test_grava_1_frame_a_cada_n(monkeypatch, tmp_path):
    """Frames vizinhos a 15 FPS sao quase identicos: gravar todos incha o CSV sem
    acrescentar sinal."""
    boxes = [(0, 0, 10, 20)]
    poses = {boxes[0]: resultado_com_pose()}
    frames = 9

    csv_path, _ = montar_coleta(
        monkeypatch, tmp_path, boxes, poses, frames=frames, tecla=ord("2")
    )

    # O primeiro frame com rotulo grava, e dai 1 a cada N: teto da divisao.
    esperado = -(-frames // cd.GRAVAR_1_FRAME_A_CADA)
    assert ler_classes(csv_path) == ["desatento"] * esperado


def test_subamostragem_conta_por_pessoa_no_frame(monkeypatch, tmp_path):
    """A peneira e' por FRAME, nao por linha: no frame que passa, todas as pessoas
    entram."""
    boxes = [(0, 0, 10, 20), (20, 0, 30, 20)]
    poses = {caixa: resultado_com_pose() for caixa in boxes}
    frames = 6

    csv_path, _ = montar_coleta(
        monkeypatch, tmp_path, boxes, poses, frames=frames, tecla=ord("1")
    )

    frames_gravados = -(-frames // cd.GRAVAR_1_FRAME_A_CADA)
    assert len(ler_classes(csv_path)) == frames_gravados * len(boxes)


def test_nao_ha_tecla_para_celular(monkeypatch, tmp_path):
    """Uso de celular e' decidido pelo YOLO em cupcam/analytics/celular.py — rotular
    a mao so confundia o classificador de pose (medido em 19/08/2026)."""
    assert set(cd.ROTULOS.values()) == {"atento", "desatento"}

    boxes = [(0, 0, 10, 20)]
    poses = {boxes[0]: resultado_com_pose()}

    csv_path, _ = montar_coleta(
        monkeypatch, tmp_path, boxes, poses, frames=6, tecla=ord("3")
    )

    assert ler_classes(csv_path) == []  # tecla 3 nao ativa rotulo nenhum


# ---------------------------------------------------------------------------
# A coleta que nao grava nada (04/09/2026)
#
# Duas das cinco gravacoes de 02/09/2026 sairam com zero frames e ninguem
# percebeu na hora: o CSV nasce com cabecalho assim que a coleta abre, entao o
# arquivo vazio parecia uma coleta de verdade ate' o dia de treinar. Os testes
# abaixo prendem as duas metades do conserto — o arquivo some, e o de outra
# rodada NAO some.
# ---------------------------------------------------------------------------


def test_coleta_sem_nenhuma_linha_apaga_o_csv_que_criou(monkeypatch, tmp_path):
    """Sem rotulo, a coleta grava zero linhas e nao pode deixar cadaver pra tras."""
    boxes = [(0, 0, 10, 20)]
    poses = {boxes[0]: resultado_com_pose()}

    csv_path, _ = montar_coleta(
        monkeypatch, tmp_path, boxes, poses, frames=5, tecla=255  # nenhuma tecla
    )

    assert not csv_path.exists()


def test_coleta_com_linhas_preserva_o_csv(monkeypatch, tmp_path):
    """O contrapeso do teste acima: gravou, o arquivo FICA."""
    boxes = [(0, 0, 10, 20)]
    poses = {boxes[0]: resultado_com_pose()}

    csv_path, _ = montar_coleta(
        monkeypatch, tmp_path, boxes, poses, frames=6, tecla=ord("1")
    )

    assert csv_path.exists()
    assert ler_classes(csv_path) != []


def test_coleta_vazia_nao_apaga_o_csv_de_outra_rodada(tmp_path):
    """O modo append existe pra somar rodadas: uma coleta vazia depois de uma boa
    nao pode levar embora as linhas da anterior."""
    csv_path = tmp_path / "coords_teste.csv"
    csv_path.write_text("classe,x\natento,1\n")

    cd._encerrar(csv_path, total_gravado=0, criou_o_arquivo=False)

    assert csv_path.exists()
    assert csv_path.read_text() == "classe,x\natento,1\n"
