import os
import wave

from cupcam.audio.gravacao import (
    GravadorDeAudio,
    caminho_do_wav,
    listar_wavs_da_sessao,
)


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


def test_caminho_do_wav_usa_o_id_da_sessao_e_o_trecho(tmp_path):
    caminho = caminho_do_wav(42, str(tmp_path))

    assert caminho.endswith("sessao-42-1.wav")


def test_religar_o_microfone_nao_sobrescreve_o_trecho_anterior(tmp_path):
    """O bug: o WAV era um arquivo fixo por sessao, aberto com wave.open(..., "wb"),
    que TRUNCA. O professor gravava, desligava o microfone (o que ja dispara a
    transcricao), religava — e o segundo gravador destruia o audio do primeiro.

    Agora cada periodo de gravacao tem seu proprio arquivo, e os dois sobrevivem.
    """
    primeiro = GravadorDeAudio(7, str(tmp_path), taxa=16000, backend=BackendFalso())
    primeiro.iniciar()
    primeiro._thread.join(timeout=5)
    caminho_primeiro = primeiro.parar()

    segundo = GravadorDeAudio(7, str(tmp_path), taxa=16000, backend=BackendFalso())
    segundo.iniciar()
    segundo._thread.join(timeout=5)
    caminho_segundo = segundo.parar()

    assert caminho_primeiro != caminho_segundo
    assert os.path.exists(caminho_primeiro)
    assert os.path.exists(caminho_segundo)
    assert caminho_primeiro.endswith("sessao-7-1.wav")
    assert caminho_segundo.endswith("sessao-7-2.wav")
    # O primeiro continua com audio de verdade dentro, nao truncado a zero.
    with wave.open(caminho_primeiro) as arquivo:
        assert arquivo.getnframes() > 0


def test_numeracao_do_trecho_sobrevive_a_reinicio_do_processo(tmp_path):
    """A contagem vem do DISCO, nao de um contador em memoria: um gravador novo
    (processo reiniciado no meio da aula) precisa continuar de onde parou, senao
    voltaria a 1 e sobrescreveria o primeiro trecho."""
    (tmp_path / "sessao-7-1.wav").write_bytes(b"trecho antigo de outro processo")
    (tmp_path / "sessao-7-2.wav").write_bytes(b"outro trecho antigo")

    gravador = GravadorDeAudio(7, str(tmp_path), taxa=16000, backend=BackendFalso())
    gravador.iniciar()
    gravador._thread.join(timeout=5)
    caminho = gravador.parar()

    assert caminho.endswith("sessao-7-3.wav")
    assert (tmp_path / "sessao-7-1.wav").read_bytes() == b"trecho antigo de outro processo"


def test_listar_wavs_ordena_por_trecho_e_inclui_o_nome_antigo(tmp_path):
    """O nome sem sufixo existe em disco nas maquinas que rodaram a versao
    anterior — as rotas de audio precisam continuar achando esses arquivos.

    A ordem tem que ser numerica, nao alfabetica: '10' vem depois de '2'.
    """
    for nome in ("sessao-7.wav", "sessao-7-1.wav", "sessao-7-2.wav", "sessao-7-10.wav"):
        (tmp_path / nome).write_bytes(b"x")
    (tmp_path / "sessao-70-1.wav").write_bytes(b"outra sessao")

    caminhos = [os.path.basename(c) for c in listar_wavs_da_sessao(7, str(tmp_path))]

    assert caminhos == ["sessao-7.wav", "sessao-7-1.wav", "sessao-7-2.wav", "sessao-7-10.wav"]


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
