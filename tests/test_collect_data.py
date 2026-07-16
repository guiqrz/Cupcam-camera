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
