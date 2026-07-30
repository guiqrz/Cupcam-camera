import os
import wave

from cupcam.audio.gravacao import GravadorDeAudio, caminho_do_wav


class BackendFalso:
    """Dubles do sounddevice: guarda o que foi pedido e devolve silencio.

    Teste de audio nao pode depender de microfone real — na maquina de CI nao
    existe nenhum, e no Windows abrir o dispositivo trava se outro processo o
    esta usando.
    """

    def __init__(self, blocos=2):
        self.blocos = blocos
        self.iniciou = False
        self.parou = False
        self.taxa_pedida = None

    def gravar(self, taxa):
        self.iniciou = True
        self.taxa_pedida = taxa

    def ler_bloco(self):
        if self.blocos <= 0:
            return None
        self.blocos -= 1
        return b"\x00\x00" * 1600  # 0,1s de silencio em 16 bits mono

    def encerrar(self):
        self.parou = True


def test_caminho_do_wav_usa_o_id_da_sessao(tmp_path):
    caminho = caminho_do_wav(42, str(tmp_path))

    assert caminho.endswith("sessao-42.wav")


def test_gravar_e_parar_produz_wav_valido(tmp_path):
    backend = BackendFalso()
    gravador = GravadorDeAudio(7, str(tmp_path), taxa=16000, backend=backend)

    gravador.iniciar()
    assert gravador.gravando is True
    caminho = gravador.parar()

    assert gravador.gravando is False
    assert backend.parou is True
    assert os.path.exists(caminho)
    with wave.open(caminho) as arquivo:
        assert arquivo.getnchannels() == 1
        assert arquivo.getframerate() == 16000
        assert arquivo.getsampwidth() == 2


def test_taxa_de_amostragem_chega_no_backend(tmp_path):
    backend = BackendFalso()
    GravadorDeAudio(1, str(tmp_path), taxa=16000, backend=backend).iniciar()

    assert backend.taxa_pedida == 16000


def test_parar_sem_iniciar_devolve_none(tmp_path):
    gravador = GravadorDeAudio(1, str(tmp_path), backend=BackendFalso())

    assert gravador.parar() is None


def test_parar_sem_nenhum_bloco_nao_cria_arquivo(tmp_path):
    """Microfone ligado que nao entregou audio nenhum: melhor nao criar WAV
    vazio, senao a transcricao roda de graca em cima de nada."""
    gravador = GravadorDeAudio(1, str(tmp_path), backend=BackendFalso(blocos=0))
    gravador.iniciar()

    assert gravador.parar() is None
    assert list(tmp_path.iterdir()) == []


def test_diretorio_e_criado_se_nao_existir(tmp_path):
    destino = tmp_path / "audio" / "sub"
    gravador = GravadorDeAudio(1, str(destino), backend=BackendFalso())

    gravador.iniciar()
    caminho = gravador.parar()

    assert os.path.exists(caminho)
