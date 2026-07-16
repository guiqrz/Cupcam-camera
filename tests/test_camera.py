import pytest

import cupcam.capture.camera as camera_mod


class CapturaFalsa:
    """Substitui cv2.VideoCapture — nunca deve tocar hardware real nos testes."""

    def __init__(self, aberta):
        self._aberta = aberta
        self.propriedades_definidas = {}
        self.liberada = False

    def isOpened(self):
        return self._aberta

    def set(self, prop, valor):
        self.propriedades_definidas[prop] = valor

    def read(self):
        return True, "frame_falso"

    def release(self):
        self.liberada = True


def test_camera_levanta_erro_claro_se_nao_abrir(monkeypatch):
    monkeypatch.setattr(camera_mod.cv2, "VideoCapture", lambda indice: CapturaFalsa(aberta=False))

    with pytest.raises(RuntimeError, match="[Nn]ao foi possivel abrir a camera"):
        camera_mod.Camera()


def test_camera_configura_resolucao_quando_abre_normalmente(monkeypatch):
    captura_falsa = CapturaFalsa(aberta=True)
    monkeypatch.setattr(camera_mod.cv2, "VideoCapture", lambda indice: captura_falsa)

    camera_mod.Camera()

    largura, altura = camera_mod.RESOLUCAO_PROCESSAMENTO
    assert captura_falsa.propriedades_definidas[camera_mod.cv2.CAP_PROP_FRAME_WIDTH] == largura
    assert captura_falsa.propriedades_definidas[camera_mod.cv2.CAP_PROP_FRAME_HEIGHT] == altura


def test_ler_frame_devolve_none_se_read_falhar(monkeypatch):
    class CapturaQueFalhaNaLeitura(CapturaFalsa):
        def read(self):
            return False, None

    monkeypatch.setattr(camera_mod.cv2, "VideoCapture", lambda indice: CapturaQueFalhaNaLeitura(aberta=True))

    camera = camera_mod.Camera()

    assert camera.ler_frame() is None


def test_liberar_chama_release(monkeypatch):
    captura_falsa = CapturaFalsa(aberta=True)
    monkeypatch.setattr(camera_mod.cv2, "VideoCapture", lambda indice: captura_falsa)
    camera = camera_mod.Camera()

    camera.liberar()

    assert captura_falsa.liberada is True
