"""Le a camera numa thread propria e entrega sempre o frame mais recente.

POR QUE: a webcam entrega 30 fps (medido em 28/09/2026, 29,6-30,0 fps pelo
backend padrao). Lendo em fila, se o processamento de um frame passa um pouco
de 33 ms o `read()` seguinte perde a janela do proximo quadro e o loop cai pra
~15 fps; e quando o driver guarda quadros num buffer, o loop processa imagem
velha e o video fica atrasado em relacao a sala. Com a leitura numa thread, o
loop sempre pega o ultimo quadro que chegou e nunca espera mais que um quadro.

Embrulha qualquer objeto com `ler_frame()`/`liberar()` (a Camera real ou a
falsa dos testes), entao o resto do main nao muda.
"""

import logging
import threading

logger = logging.getLogger("cupcam")


class LeitorContinuo:
    """Mesma interface da Camera: ler_frame() e liberar()."""

    def __init__(self, camera):
        self._camera = camera
        self._condicao = threading.Condition()
        self._frame = None
        self._numero = 0  # quantos frames ja chegaram
        self._entregue = 0  # numero do ultimo frame devolvido por ler_frame()
        self._acabou = False
        self._parar = False
        self._thread = threading.Thread(target=self._ler_sem_parar, name="camera", daemon=True)
        self._thread.start()

    def ler_frame(self):
        """Devolve o frame mais novo ainda nao entregue; None quando a camera acabou.

        Espera o proximo frame se o ultimo ja foi entregue — o loop nunca
        processa o mesmo quadro duas vezes, o que faria o FPS mentir.
        """
        with self._condicao:
            while self._numero == self._entregue and not self._acabou:
                # Com timeout, e nao wait() puro: no Windows uma espera sem
                # prazo pode nao acordar pro CTRL_BREAK que a API manda pra
                # desligar a camera — o handler de sinal so' roda entre
                # instrucoes Python, e o loop ficaria surdo ao botao Desligar.
                self._condicao.wait(timeout=0.1)
            if self._numero == self._entregue:
                return None
            self._entregue = self._numero
            return self._frame

    def liberar(self):
        with self._condicao:
            self._parar = True
            self._condicao.notify_all()
        # Espera a thread sair do read() antes de soltar o dispositivo: liberar
        # a captura com um read() em andamento no OpenCV pode travar o driver.
        self._thread.join(timeout=2.0)
        self._camera.liberar()

    def _ler_sem_parar(self):
        try:
            while True:
                with self._condicao:
                    if self._parar:
                        return
                frame = self._camera.ler_frame()
                with self._condicao:
                    if frame is None:
                        return
                    self._frame = frame
                    self._numero += 1
                    self._condicao.notify_all()
        except Exception as erro:
            # Mesmo desfecho de ler_frame() devolver None na leitura em fila: a
            # camera acabou e o main encerra a sessao limpo. Sem este except o
            # erro morreria calado dentro da thread, sem rastro no cupcam.log.
            logger.error(f"[camera] leitura da camera falhou: {erro!r}")
        finally:
            # finally, e nao so' no `frame is None`: uma excecao do driver tambem
            # tem que acordar o loop, senao ele esperaria pra sempre um frame
            # que nao vem mais.
            with self._condicao:
                self._acabou = True
                self._condicao.notify_all()
