"""Testes do runtime do Parakeet.

NENHUM teste aqui carrega o modelo de verdade (~670 MB) — a CI nao pode depender
de download, e o import de onnx_asr e' tardio de proposito. O que se testa e' o
CONTRATO: o que entra, o que sai, e o que acontece quando a lib nao esta
instalada ou o modelo nao esta baixado.

A validacao com voz real e' manual, com audio da sala — nenhum teste
automatizado substitui isso.
"""

import sys
import types
import wave

import numpy as np
import pytest

from cupcam.audio import parakeet_runtime

TAXA = 16000


def _escrever_wav(caminho, segundos, silencios=(), semente=0):
    """Grava um WAV no formato que cupcam/audio/gravacao.py produz (int16 mono
    16 kHz). O conteudo e' ruido — "fala" pro corte por silencio — com zeros nos
    intervalos de `silencios` [(inicio_seg, fim_seg), ...]."""
    gerador = np.random.default_rng(semente)
    amostras = (gerador.standard_normal(int(segundos * TAXA)) * 8000).astype(np.int16)
    for inicio, fim in silencios:
        amostras[int(inicio * TAXA):int(fim * TAXA)] = 0
    with wave.open(str(caminho), "wb") as arquivo:
        arquivo.setnchannels(1)
        arquivo.setsampwidth(2)
        arquivo.setframerate(TAXA)
        arquivo.writeframes(amostras.tobytes())
    return str(caminho)


@pytest.fixture(autouse=True)
def _limpar_modelo_em_cache():
    """Zera o modelo memoizado entre testes.

    O runtime guarda o modelo carregado num global (carregar custa segundos e
    centenas de MB); sem zerar, um teste veria o duble do anterior.
    """
    parakeet_runtime.descarregar_modelo()
    yield
    parakeet_runtime.descarregar_modelo()


class _ResultadoFalso:
    """Imita o TimestampedResult do onnx-asr: texto + tokens + timestamps."""

    def __init__(self, text, tokens=None, timestamps=None):
        self.text = text
        self.tokens = tokens or []
        self.timestamps = timestamps or []


class _ModeloFalso:
    """Duble do modelo do onnx-asr, incluindo o encadeamento with_timestamps()."""

    def __init__(self, resultado):
        self._resultado = resultado
        self.recebeu = None

    def with_timestamps(self):
        return self

    def recognize(self, caminho, **kwargs):
        self.recebeu = caminho
        return self._resultado


class _ModeloQueRegistraPedacos(_ModeloFalso):
    """Duble que guarda cada pedaco recebido e responde um resultado por vez."""

    def __init__(self, resultados):
        super().__init__(None)
        self._resultados = list(resultados)
        self.pedacos = []
        self.taxas = []

    def recognize(self, pedaco, **kwargs):
        self.pedacos.append(pedaco)
        self.taxas.append(kwargs.get("sample_rate"))
        indice = len(self.pedacos) - 1
        if indice < len(self._resultados):
            return self._resultados[indice]
        return _ResultadoFalso("")


def test_transcrever_wav_devolve_texto_e_trechos(tmp_path, monkeypatch):
    wav = _escrever_wav(tmp_path / "aula.wav", 3)

    modelo = _ModeloFalso(
        _ResultadoFalso(
            "Hoje vamos falar de mitose.",
            tokens=["Hoje", " vamos", " falar", " de", " mitose."],
            timestamps=[0.0, 0.5, 1.0, 1.4, 1.8],
        )
    )
    monkeypatch.setattr(parakeet_runtime, "_carregar_modelo", lambda: modelo)

    resultado = parakeet_runtime.transcrever_wav(str(wav))

    assert resultado["texto"] == "Hoje vamos falar de mitose."
    assert resultado["trechos"], "trechos nao podem vir vazios quando ha timestamps"
    # Contrato de cupcam/audio/transcricao.py: cada trecho tem as 3 chaves.
    for trecho in resultado["trechos"]:
        assert set(trecho) == {"segundo_inicio", "segundo_fim", "texto"}
        assert isinstance(trecho["segundo_inicio"], int)
        assert isinstance(trecho["segundo_fim"], int)


def test_trechos_ficam_em_ordem_e_nao_retrocedem(tmp_path, monkeypatch):
    """segundo_fim de um trecho nunca pode ser menor que seu segundo_inicio.

    A feature R cruza estes tempos com o minuto do engajamento; um intervalo
    invertido apontaria pro trecho errado da aula."""
    wav = _escrever_wav(tmp_path / "aula.wav", 3)

    modelo = _ModeloFalso(
        _ResultadoFalso(
            "um dois tres quatro",
            tokens=["um", " dois", " tres", " quatro"],
            timestamps=[0.0, 3.0, 7.0, 12.0],
        )
    )
    monkeypatch.setattr(parakeet_runtime, "_carregar_modelo", lambda: modelo)

    trechos = parakeet_runtime.transcrever_wav(str(wav))["trechos"]

    anterior = -1
    for trecho in trechos:
        assert trecho["segundo_fim"] >= trecho["segundo_inicio"]
        assert trecho["segundo_inicio"] >= anterior
        anterior = trecho["segundo_inicio"]


def test_sem_timestamps_ainda_devolve_texto(tmp_path, monkeypatch):
    """Trechos sao OPCIONAIS no contrato. Se o modelo nao devolver timestamps,
    a transcricao continua valida — so' perde a feature R."""
    wav = _escrever_wav(tmp_path / "aula.wav", 3)
    monkeypatch.setattr(
        parakeet_runtime,
        "_carregar_modelo",
        lambda: _ModeloFalso(_ResultadoFalso("texto sem tempo")),
    )

    resultado = parakeet_runtime.transcrever_wav(str(wav))

    assert resultado["texto"] == "texto sem tempo"
    assert resultado["trechos"] == []


def test_resultado_em_texto_puro_e_aceito(tmp_path, monkeypatch):
    """Versao da lib que devolva str em vez do dataclass nao pode quebrar o
    encerramento da aula."""
    wav = _escrever_wav(tmp_path / "aula.wav", 3)

    class ModeloTextoPuro(_ModeloFalso):
        def recognize(self, caminho, **kwargs):
            return "so uma string"

    monkeypatch.setattr(
        parakeet_runtime, "_carregar_modelo", lambda: ModeloTextoPuro(None)
    )

    resultado = parakeet_runtime.transcrever_wav(str(wav))

    assert resultado["texto"] == "so uma string"
    assert resultado["trechos"] == []


def test_lib_ausente_vira_erro_de_transcricao(tmp_path, monkeypatch):
    """Sem onnx-asr instalado, a mensagem tem que dizer COMO resolver — este
    erro vai aparecer no log de uma aula que ja terminou, longe de quem instala."""
    wav = _escrever_wav(tmp_path / "aula.wav", 3)
    # Simula a lib ausente: import de 'onnx_asr' passa a falhar.
    monkeypatch.setitem(sys.modules, "onnx_asr", None)

    with pytest.raises(parakeet_runtime.ErroDeTranscricao, match="onnx-asr"):
        parakeet_runtime.transcrever_wav(str(wav))


def test_falha_ao_carregar_modelo_vira_erro_de_transcricao(tmp_path, monkeypatch):
    """Modelo nao baixado / arquivo corrompido: erro tratado, nao excecao crua.
    pos_sessao.py depende disso pra PRESERVAR o WAV em vez de perder a aula."""
    wav = _escrever_wav(tmp_path / "aula.wav", 3)

    modulo_falso = types.SimpleNamespace(
        load_model=lambda *a, **k: (_ for _ in ()).throw(OSError("modelo ausente"))
    )
    monkeypatch.setitem(sys.modules, "onnx_asr", modulo_falso)

    with pytest.raises(parakeet_runtime.ErroDeTranscricao):
        parakeet_runtime.transcrever_wav(str(wav))


def test_modelo_e_carregado_quantizado_em_int8(tmp_path, monkeypatch):
    """int8 nao e' detalhe de tamanho: sao 670 MB contra 2,55 GB do fp32, e a
    maquina tem 7,7 GB com YOLO + MediaPipe + insightface ja dentro. Quantizado
    tambem e' mais rapido em CPU, que e' onde isto roda."""
    wav = _escrever_wav(tmp_path / "aula.wav", 3)
    recebido = {}

    modelo = _ModeloFalso(_ResultadoFalso("oi"))

    def load_model_falso(nome, path=None, **kwargs):
        recebido.update(kwargs)
        return modelo

    monkeypatch.setitem(
        sys.modules, "onnx_asr", types.SimpleNamespace(load_model=load_model_falso)
    )

    parakeet_runtime.transcrever_wav(str(wav))

    assert recebido.get("quantization") == "int8"


def test_modelo_e_carregado_uma_vez_so(tmp_path, monkeypatch):
    """Carregar custa segundos e centenas de MB. Duas aulas seguidas no mesmo
    processo nao podem pagar isso duas vezes."""
    wav = _escrever_wav(tmp_path / "aula.wav", 3)
    carregamentos = []

    modelo = _ModeloFalso(_ResultadoFalso("oi"))
    modulo_falso = types.SimpleNamespace(
        load_model=lambda *a, **k: (carregamentos.append(1), modelo)[1]
    )
    monkeypatch.setitem(sys.modules, "onnx_asr", modulo_falso)

    parakeet_runtime.transcrever_wav(str(wav))
    parakeet_runtime.transcrever_wav(str(wav))

    assert len(carregamentos) == 1


def test_erro_do_reconhecimento_vira_erro_de_transcricao(tmp_path, monkeypatch):
    wav = _escrever_wav(tmp_path / "aula.wav", 3)

    class ModeloQuebrado(_ModeloFalso):
        def recognize(self, caminho, **kwargs):
            raise RuntimeError("onnxruntime falhou no meio")

    monkeypatch.setattr(
        parakeet_runtime, "_carregar_modelo", lambda: ModeloQuebrado(None)
    )

    with pytest.raises(parakeet_runtime.ErroDeTranscricao, match="falha ao transcrever"):
        parakeet_runtime.transcrever_wav(str(wav))


def test_fala_corrida_e_quebrada_pelo_teto_de_tokens():
    """Fala sem pausa nenhuma nao pode virar UM trecho de 10 minutos: a feature
    R ("a turma travou quando voce explicava X") precisa apontar um pedaco da
    aula, e um trecho unico apontaria pra aula inteira."""
    tokens = [f" p{i}" for i in range(100)]
    tempos = [i * 0.3 for i in range(100)]  # 0,3s entre tokens: sem pausa

    trechos = parakeet_runtime._agrupar_em_trechos(tokens, tempos)

    assert len(trechos) == 3  # 40 + 40 + 20
    for trecho in trechos:
        assert len(trecho["texto"].split()) <= parakeet_runtime.MAX_TOKENS_POR_TRECHO


def test_pausa_longa_separa_as_frases():
    """O corte por pausa e' o que faz o trecho corresponder a uma frase falada."""
    tokens = ["Hoje", " vamos", " falar", " de", " mitose.", "Isso", " cai", " na", " prova."]
    tempos = [0.0, 0.4, 0.8, 1.2, 1.6, 5.0, 5.4, 5.8, 6.2]

    trechos = parakeet_runtime._agrupar_em_trechos(tokens, tempos)

    assert len(trechos) == 2
    assert trechos[0]["texto"] == "Hoje vamos falar de mitose."
    assert trechos[1]["texto"] == "Isso cai na prova."
    assert trechos[1]["segundo_inicio"] == 5


def test_um_token_so_nao_quebra():
    trechos = parakeet_runtime._agrupar_em_trechos(["oi"], [0.0])

    assert trechos == [{"segundo_inicio": 0, "segundo_fim": 0, "texto": "oi"}]


def test_listas_de_tamanhos_diferentes_nao_estouram():
    """Se uma versao da lib mandar tokens e tempos em tamanhos diferentes, o
    resultado encolhe mas continua coerente — IndexError aqui aconteceria no
    encerramento de uma aula real, quando ninguem esta olhando."""
    trechos = parakeet_runtime._agrupar_em_trechos(["a", "b", "c"], [0.0, 1.0])

    assert len(trechos) == 2
    assert all(t["segundo_fim"] >= t["segundo_inicio"] for t in trechos)


def test_trecho_so_de_pontuacao_gruda_no_anterior():
    """Um ponto final sozinho nao e' um trecho da aula.

    Visto no audio real da sessao 21 (30/07/2026): 3 dos 20 trechos eram so'
    ".". O modelo da' um tempo proprio a pontuacao, e uma pausa antes dela
    disparava o corte. Isso nao afeta o texto, mas polui a feature R, que vai
    apontar trechos pro professor — "a turma travou em ." nao diz nada.
    """
    tokens = ["Bom", " dia", ".", "Vamos", " comecar"]
    #                          ^ 2s de pausa antes do ponto
    tempos = [0.0, 0.4, 2.5, 5.0, 5.4]

    trechos = parakeet_runtime._agrupar_em_trechos(tokens, tempos)

    assert [t["texto"] for t in trechos] == ["Bom dia.", "Vamos comecar"]


def test_trecho_de_pontuacao_no_fim_nao_vira_entrada_propria():
    tokens = ["Acabou", "."]
    tempos = [0.0, 3.0]

    trechos = parakeet_runtime._agrupar_em_trechos(tokens, tempos)

    assert len(trechos) == 1
    assert trechos[0]["texto"] == "Acabou."
    # O tempo de fim acompanha a pontuacao colada, nao para no token anterior.
    assert trechos[0]["segundo_fim"] == 3


def test_pontuacao_no_inicio_absoluto_nao_quebra():
    """Caso degenerado: a transcricao comeca com pontuacao e nao ha trecho
    anterior pra colar."""
    trechos = parakeet_runtime._agrupar_em_trechos([".", "Oi"], [0.0, 3.0])

    assert [t["texto"] for t in trechos] == [".", "Oi"]


# --- Audio longo: corte em pedacos (30/09/2026) -----------------------------
#
# A sessao 73 (34 min) falhou com o onnxruntime pedindo 6,7 GB de uma vez: o
# arquivo inteiro ia numa chamada so' pro modelo, e a memoria dele cresce muito
# mais rapido que a duracao. Aulas de 3 min passavam; aula real de 50 min nao
# passaria nunca.


def test_audio_curto_vai_numa_chamada_so(tmp_path, monkeypatch):
    wav = _escrever_wav(tmp_path / "aula.wav", 10)
    modelo = _ModeloQueRegistraPedacos([_ResultadoFalso("oi")])
    monkeypatch.setattr(parakeet_runtime, "_carregar_modelo", lambda: modelo)

    parakeet_runtime.transcrever_wav(wav)

    assert len(modelo.pedacos) == 1
    assert len(modelo.pedacos[0]) == 10 * TAXA
    assert modelo.taxas == [TAXA]


def test_audio_longo_e_cortado_sem_perder_nem_repetir_amostra(tmp_path, monkeypatch):
    wav = _escrever_wav(tmp_path / "aula.wav", 150)
    modelo = _ModeloQueRegistraPedacos([])
    monkeypatch.setattr(parakeet_runtime, "_carregar_modelo", lambda: modelo)

    parakeet_runtime.transcrever_wav(wav)

    limite = parakeet_runtime.DURACAO_MAX_PEDACO_SEG * TAXA
    assert len(modelo.pedacos) >= 3
    assert all(len(p) <= limite for p in modelo.pedacos)
    # Emendados de volta, os pedacos sao o audio original, amostra por amostra.
    with wave.open(wav, "rb") as arquivo:
        original = np.frombuffer(arquivo.readframes(arquivo.getnframes()), dtype=np.int16)
    emendado = np.concatenate(modelo.pedacos)
    assert len(emendado) == len(original)
    np.testing.assert_allclose(emendado, original.astype(np.float32) / 32768.0)


def test_pedaco_e_float32_normalizado(tmp_path, monkeypatch):
    """O onnx-asr aceita array float32 em [-1, 1] — int16 cru seria lido como
    volume 32 mil vezes maior."""
    wav = _escrever_wav(tmp_path / "aula.wav", 2)
    modelo = _ModeloQueRegistraPedacos([_ResultadoFalso("oi")])
    monkeypatch.setattr(parakeet_runtime, "_carregar_modelo", lambda: modelo)

    parakeet_runtime.transcrever_wav(wav)

    pedaco = modelo.pedacos[0]
    assert pedaco.dtype == np.float32
    assert np.abs(pedaco).max() <= 1.0


def test_corte_cai_no_silencio_antes_do_limite(tmp_path, monkeypatch):
    """Cortar exatamente no segundo 60 partiria uma palavra no meio. O corte
    procura o trecho mais quieto na janela antes do limite."""
    wav = _escrever_wav(tmp_path / "aula.wav", 70, silencios=[(57.0, 57.5)])
    modelo = _ModeloQueRegistraPedacos([])
    monkeypatch.setattr(parakeet_runtime, "_carregar_modelo", lambda: modelo)

    parakeet_runtime.transcrever_wav(wav)

    fim_do_primeiro = len(modelo.pedacos[0]) / TAXA
    assert 57.0 <= fim_do_primeiro <= 57.5


def test_tempos_do_pedaco_seguinte_sao_deslocados(tmp_path, monkeypatch):
    """O modelo devolve tempos relativos AO PEDACO. Sem somar o inicio dele, o
    "segundo 1" do segundo pedaco apareceria no comeco da aula, e a feature R
    apontaria o trecho errado."""
    wav = _escrever_wav(tmp_path / "aula.wav", 70, silencios=[(57.0, 57.5)])
    modelo = _ModeloQueRegistraPedacos([
        _ResultadoFalso("primeiro", tokens=["primeiro"], timestamps=[1.0]),
        _ResultadoFalso("segundo", tokens=["segundo"], timestamps=[1.0]),
    ])
    monkeypatch.setattr(parakeet_runtime, "_carregar_modelo", lambda: modelo)

    trechos = parakeet_runtime.transcrever_wav(wav)["trechos"]

    inicio_do_segundo = len(modelo.pedacos[0]) / TAXA
    assert [t["texto"] for t in trechos] == ["primeiro", "segundo"]
    assert trechos[0]["segundo_inicio"] == 1
    assert trechos[1]["segundo_inicio"] == int(inicio_do_segundo + 1.0)


def test_texto_dos_pedacos_e_emendado_em_ordem(tmp_path, monkeypatch):
    wav = _escrever_wav(tmp_path / "aula.wav", 130)
    modelo = _ModeloQueRegistraPedacos([
        _ResultadoFalso("Hoje vamos falar"),
        _ResultadoFalso(""),  # pedaco so' de silencio
        _ResultadoFalso("de mitose."),
    ])
    monkeypatch.setattr(parakeet_runtime, "_carregar_modelo", lambda: modelo)

    resultado = parakeet_runtime.transcrever_wav(wav)

    assert resultado["texto"] == "Hoje vamos falar de mitose."


def test_primeiro_token_do_pedaco_nao_gruda_no_anterior(tmp_path, monkeypatch):
    """O modelo manda a 1a palavra de cada chamada sem espaco na frente. Se o
    corte cair no meio de uma frase (pausa curta), o trecho sairia "falarde"
    em vez de "falar de"."""
    wav = _escrever_wav(tmp_path / "aula.wav", 70, silencios=[(59.8, 60.0)])
    modelo = _ModeloQueRegistraPedacos([
        _ResultadoFalso("vamos falar", tokens=["vamos", " falar"], timestamps=[59.0, 59.5]),
        _ResultadoFalso("de mitose", tokens=["de", " mitose"], timestamps=[0.0, 0.4]),
    ])
    monkeypatch.setattr(parakeet_runtime, "_carregar_modelo", lambda: modelo)

    trechos = parakeet_runtime.transcrever_wav(wav)["trechos"]

    assert [t["texto"] for t in trechos] == ["vamos falar de mitose"]


def test_arquivo_que_nao_e_wav_vira_erro_de_transcricao(tmp_path, monkeypatch):
    """pos_sessao.py so' preserva o WAV pra nova tentativa se a falha vier como
    ErroDeTranscricao."""
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"isto nao e' um wav")
    monkeypatch.setattr(
        parakeet_runtime, "_carregar_modelo", lambda: _ModeloQueRegistraPedacos([])
    )

    with pytest.raises(parakeet_runtime.ErroDeTranscricao, match="ler"):
        parakeet_runtime.transcrever_wav(str(wav))


def test_wav_estereo_vira_erro_de_transcricao(tmp_path, monkeypatch):
    caminho = tmp_path / "aula.wav"
    with wave.open(str(caminho), "wb") as arquivo:
        arquivo.setnchannels(2)
        arquivo.setsampwidth(2)
        arquivo.setframerate(TAXA)
        arquivo.writeframes(np.zeros(TAXA * 2, dtype=np.int16).tobytes())
    monkeypatch.setattr(
        parakeet_runtime, "_carregar_modelo", lambda: _ModeloQueRegistraPedacos([])
    )

    with pytest.raises(parakeet_runtime.ErroDeTranscricao, match="mono"):
        parakeet_runtime.transcrever_wav(str(caminho))
