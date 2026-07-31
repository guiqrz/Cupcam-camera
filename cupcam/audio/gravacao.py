"""Gravacao do audio da aula pra WAV, durante a sessao.

Este modulo NAO transcreve e nao sabe que IA existe: grava e para. Quem
transcreve e' cupcam/audio/pos_sessao.py, depois que a sessao encerra.

Por que WAV em disco e nao no banco: audio de 50 min tem dezenas de MB, e o
SQLite do projeto e' lido pelo site em cada tela. O arquivo e' temporario de
qualquer forma — apagado assim que a transcricao sai.

O `backend` e' injetavel pra o teste nao precisar de microfone: na CI nao existe
dispositivo, e no Windows abrir um ja em uso trava o processo.
"""

import glob
import os
import re
import threading
import wave

# Nome do WAV de um trecho: sessao-{id}-{n}.wav, com n comecando em 1.
_PADRAO_TRECHO = re.compile(r"^sessao-(\d+)-(\d+)\.wav$")


def caminho_do_wav(sessao_id, diretorio, trecho=1):
    """Caminho do WAV de UM TRECHO de gravacao da sessao.

    Passou a ser numerado em 31/07/2026. Antes era um arquivo fixo por sessao
    (`sessao-{id}.wav`), e como o WAV e' aberto em modo "wb" (que TRUNCA), o
    toggle do microfone no meio da aula — feature declarada da tela de Camera —
    destruia a gravacao anterior: o professor gravava 20 min, desligava, religava,
    e o `parar()` do segundo gravador sobrescrevia o arquivo do primeiro.

    Cada periodo de gravacao vira seu proprio arquivo e sua propria transcricao.
    E' a leitura honesta do que aconteceu: sao dois periodos distintos, com um
    intervalo no meio, nao uma aula continua.
    """
    return os.path.join(diretorio, f"sessao-{sessao_id}-{trecho}.wav")


def listar_wavs_da_sessao(sessao_id, diretorio):
    """WAVs de todos os trechos da sessao, do primeiro ao ultimo.

    Inclui o nome ANTIGO sem sufixo (`sessao-{id}.wav`) porque ele existe em
    disco nas maquinas que ja rodaram a versao anterior — as rotas de audio e de
    reprocessar precisam continuar achando esses arquivos.
    """
    numerados = []
    for caminho in glob.glob(os.path.join(diretorio, f"sessao-{sessao_id}-*.wav")):
        encontrado = _PADRAO_TRECHO.match(os.path.basename(caminho))
        # O glob com `-*` casa 'sessao-2-1.wav' quando a sessao e' 2, mas tambem
        # casaria coisas como 'sessao-2-old.wav': so' o regex confirma o formato.
        if encontrado and int(encontrado.group(1)) == sessao_id:
            numerados.append((int(encontrado.group(2)), caminho))

    caminhos = [caminho for _, caminho in sorted(numerados)]

    legado = os.path.join(diretorio, f"sessao-{sessao_id}.wav")
    if os.path.exists(legado):
        caminhos.insert(0, legado)
    return caminhos


def _proximo_trecho(sessao_id, diretorio):
    """Numero do proximo trecho, contando o que ja existe EM DISCO.

    Contar arquivos em vez de manter um contador no gravador e' de proposito: o
    contador nasceria em 1 a cada processo novo, e um reinicio do main no meio da
    aula faria o trecho seguinte sobrescrever o primeiro — exatamente o bug que
    esta numeracao existe pra evitar.
    """
    maior = 0
    for caminho in glob.glob(os.path.join(diretorio, f"sessao-{sessao_id}-*.wav")):
        encontrado = _PADRAO_TRECHO.match(os.path.basename(caminho))
        if encontrado and int(encontrado.group(1)) == sessao_id:
            maior = max(maior, int(encontrado.group(2)))
    return maior + 1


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
        # O numero do trecho e' resolvido AQUI, na hora de escrever, e nao no
        # __init__: e' o unico momento em que sabemos que este gravador de fato
        # produziu audio, e garante que dois periodos da mesma aula nunca
        # disputem o mesmo arquivo.
        caminho = caminho_do_wav(
            self._sessao_id, self._diretorio, _proximo_trecho(self._sessao_id, self._diretorio)
        )
        with wave.open(caminho, "wb") as arquivo:
            arquivo.setnchannels(1)
            arquivo.setsampwidth(2)  # int16
            arquivo.setframerate(self._taxa)
            arquivo.writeframes(b"".join(self._blocos))
        self._blocos = []
        return caminho
