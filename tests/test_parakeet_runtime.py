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

import pytest

from cupcam.audio import parakeet_runtime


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


def test_transcrever_wav_devolve_texto_e_trechos(tmp_path, monkeypatch):
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"nao importa: o modelo e' duble")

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
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"x")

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
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"x")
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
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"x")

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
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"x")
    # Simula a lib ausente: import de 'onnx_asr' passa a falhar.
    monkeypatch.setitem(sys.modules, "onnx_asr", None)

    with pytest.raises(parakeet_runtime.ErroDeTranscricao, match="onnx-asr"):
        parakeet_runtime.transcrever_wav(str(wav))


def test_falha_ao_carregar_modelo_vira_erro_de_transcricao(tmp_path, monkeypatch):
    """Modelo nao baixado / arquivo corrompido: erro tratado, nao excecao crua.
    pos_sessao.py depende disso pra PRESERVAR o WAV em vez de perder a aula."""
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"x")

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
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"x")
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
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"x")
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
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"x")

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
