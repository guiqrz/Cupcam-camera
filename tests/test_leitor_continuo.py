"""Testes da leitura da camera em thread (cupcam/capture/leitor_continuo.py)."""

import threading
import time

from cupcam.capture.leitor_continuo import LeitorContinuo


class CameraDeTeste:
    """Entrega os frames da lista, um por chamada, e depois None (camera acabou)."""

    def __init__(self, frames, intervalo=0.0):
        self._frames = list(frames)
        self._intervalo = intervalo
        self.liberada = False

    def ler_frame(self):
        if self._intervalo:
            time.sleep(self._intervalo)
        return self._frames.pop(0) if self._frames else None

    def liberar(self):
        self.liberada = True


def test_entrega_os_frames_e_depois_none():
    leitor = LeitorContinuo(CameraDeTeste(["f1", "f2", "f3"], intervalo=0.02))
    lidos = []
    while True:
        frame = leitor.ler_frame()
        if frame is None:
            break
        lidos.append(frame)
    leitor.liberar()

    # Cada frame chega no maximo uma vez e na ordem; o ultimo nunca se perde.
    assert lidos == sorted(set(lidos), key=lidos.index)
    assert lidos[-1] == "f3"


def test_nunca_entrega_o_mesmo_frame_duas_vezes():
    """Repetir frame faria o loop processar a mesma imagem e o FPS mentir."""
    leitor = LeitorContinuo(CameraDeTeste(["unico"]))

    assert leitor.ler_frame() == "unico"
    assert leitor.ler_frame() is None
    leitor.liberar()


def test_loop_lento_pula_pro_frame_mais_novo():
    """Se o loop demora, ele recebe o quadro mais recente, nao o mais velho da fila."""
    leitor = LeitorContinuo(CameraDeTeste([f"f{i}" for i in range(5)]))
    time.sleep(0.3)  # a thread le os 5 enquanto o "loop" esta ocupado

    assert leitor.ler_frame() == "f4"
    assert leitor.ler_frame() is None
    leitor.liberar()


def test_excecao_do_driver_encerra_em_vez_de_travar():
    class CameraQueQuebra(CameraDeTeste):
        def ler_frame(self):
            raise OSError("driver da webcam caiu (simulado)")

    leitor = LeitorContinuo(CameraQueQuebra([]))

    assert leitor.ler_frame() is None
    leitor.liberar()


def test_liberar_solta_a_camera_e_para_a_thread():
    camera = CameraDeTeste(["f"] * 1000, intervalo=0.01)
    leitor = LeitorContinuo(camera)
    leitor.ler_frame()

    leitor.liberar()

    assert camera.liberada is True
    assert not any(t.name == "camera" and t.is_alive() for t in threading.enumerate())
