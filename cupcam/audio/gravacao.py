"""Gravacao do audio da aula pra WAV, durante a sessao.

Este modulo NAO transcreve e nao sabe que IA existe: grava e para. Quem
transcreve e' cupcam/audio/pos_sessao.py, depois que a sessao encerra.

Por que WAV em disco e nao no banco: audio de 50 min tem dezenas de MB, e o
SQLite do projeto e' lido pelo site em cada tela. O arquivo e' temporario de
qualquer forma — apagado assim que a transcricao sai.

O `backend` e' injetavel pra o teste nao precisar de microfone: na CI nao existe
dispositivo, e no Windows abrir um ja em uso trava o processo.
"""

import os
import threading
import wave


def caminho_do_wav(sessao_id, diretorio):
    """Caminho do WAV daquela sessao. Um arquivo por sessao, nome previsivel."""
    return os.path.join(diretorio, f"sessao-{sessao_id}.wav")


class _BackendSounddevice:
    """Captura real. Importa sounddevice so' quando usado, pra o resto do
    projeto (e os testes) nao exigirem a lib instalada."""

    def __init__(self, blocos_por_leitura=1600):
        self._blocos = blocos_por_leitura
        self._stream = None

    def gravar(self, taxa):
        import sounddevice

        self._stream = sounddevice.RawInputStream(
            samplerate=taxa, channels=1, dtype="int16"
        )
        self._stream.start()

    def ler_bloco(self):
        dados, _ = self._stream.read(self._blocos)
        return bytes(dados)

    def encerrar(self):
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None


class GravadorDeAudio:
    """Grava o microfone num WAV enquanto a sessao roda.

    A leitura acontece em thread separada: o loop de visao do main nao pode
    esperar por I/O de audio, senao o FPS da chamada cai.
    """

    def __init__(self, sessao_id, diretorio, taxa=16000, backend=None):
        self._sessao_id = sessao_id
        self._diretorio = diretorio
        self._taxa = taxa
        self._backend = backend if backend is not None else _BackendSounddevice()
        self._blocos = []
        self._thread = None
        self._parar_pedido = threading.Event()
        self.gravando = False

    def iniciar(self):
        """Comeca a capturar. Idempotente: chamar duas vezes nao duplica."""
        if self.gravando:
            return
        self._backend.gravar(self._taxa)
        self.gravando = True
        self._parar_pedido.clear()
        self._thread = threading.Thread(target=self._consumir, daemon=True)
        self._thread.start()

    def _consumir(self):
        while not self._parar_pedido.is_set():
            bloco = self._backend.ler_bloco()
            if bloco is None:
                break
            self._blocos.append(bloco)

    def parar(self):
        """Encerra a captura e escreve o WAV. Devolve o caminho, ou None.

        None quando nunca gravou, ou quando nao chegou audio nenhum — WAV vazio
        faria a transcricao rodar em cima de nada.
        """
        if not self.gravando:
            return None

        self._parar_pedido.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._backend.encerrar()
        self.gravando = False

        if not self._blocos:
            return None

        os.makedirs(self._diretorio, exist_ok=True)
        caminho = caminho_do_wav(self._sessao_id, self._diretorio)
        with wave.open(caminho, "wb") as arquivo:
            arquivo.setnchannels(1)
            arquivo.setsampwidth(2)  # int16
            arquivo.setframerate(self._taxa)
            arquivo.writeframes(b"".join(self._blocos))
        self._blocos = []
        return caminho
