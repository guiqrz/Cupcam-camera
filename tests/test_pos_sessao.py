from cupcam.audio import pos_sessao
from cupcam.audio.transcricao import ErroDeTranscricao


class _Espia:
    """Guarda o que cada callback recebeu, pro teste conferir o ciclo de vida."""

    def __init__(self):
        self.iniciou = []
        self.concluiu = []
        self.falhou = []

    def iniciar(self, sessao_id):
        self.iniciou.append(sessao_id)
        return 77  # id da transcricao

    def concluir(self, **kwargs):
        self.concluiu.append(kwargs)

    def falhar(self, transcricao_id, erro):
        self.falhou.append((transcricao_id, str(erro)))


def _processar(wav, espia, transcrever):
    return pos_sessao.processar_audio_da_sessao(
        9, str(wav),
        transcrever=transcrever,
        iniciar=espia.iniciar,
        concluir=espia.concluir,
        falhar=espia.falhar,
    )


def test_sucesso_conclui_a_transcricao_e_apaga_o_wav(tmp_path):
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    resultado = _processar(
        wav, espia,
        lambda c: {"texto": "aula sobre mitose", "modelo": "falso", "trechos": []},
    )

    assert resultado == 77
    assert espia.iniciou == [9]
    assert espia.concluiu[0]["texto"] == "aula sobre mitose"
    assert espia.falhou == []
    # O audio e' apagado assim que a transcricao sai — mesmo principio que o
    # projeto ja aplica a foto original do aluno.
    assert not wav.exists()


def test_falha_na_transcricao_marca_falhou_e_mantem_o_wav(tmp_path):
    """A linha vira 'falhou' com o motivo, e o WAV FICA — e' o que torna o botao
    "tentar de novo" da tela possivel."""
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    def quebrado(caminho):
        raise ErroDeTranscricao("modelo nao carregou")

    resultado = _processar(wav, espia, quebrado)

    assert resultado is None
    assert espia.falhou == [(77, "modelo nao carregou")]
    assert espia.concluiu == []
    assert wav.exists()


def test_falha_ao_gravar_no_banco_mantem_o_wav(tmp_path):
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    def concluir_quebrado(**kwargs):
        raise RuntimeError("banco travado")

    espia.concluir = concluir_quebrado

    resultado = _processar(
        wav, espia, lambda c: {"texto": "x", "modelo": "f", "trechos": []}
    )

    assert resultado is None
    assert wav.exists()


def test_wav_ausente_nao_cria_linha_nenhuma(tmp_path):
    """Sem audio nao ha transcricao pra rastrear: criar a linha faria a tela
    dizer "transcrevendo" pra uma aula que nunca gravou nada."""
    espia = _Espia()

    resultado = pos_sessao.processar_audio_da_sessao(
        9, str(tmp_path / "nao_existe.wav"),
        transcrever=lambda c: {"texto": "x", "modelo": "f", "trechos": []},
        iniciar=espia.iniciar, concluir=espia.concluir, falhar=espia.falhar,
    )

    assert resultado is None
    assert espia.iniciou == []


def test_texto_vazio_marca_falhou_com_motivo_claro(tmp_path):
    """Aula em silencio agora VIRA linha, com motivo — antes sumia sem rastro e o
    professor nao sabia se o microfone tinha funcionado."""
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    resultado = _processar(
        wav, espia, lambda c: {"texto": "   ", "modelo": "falso", "trechos": []}
    )

    assert resultado is None
    assert espia.concluiu == []
    assert len(espia.falhou) == 1
    assert "fala" in espia.falhou[0][1].lower()
    assert not wav.exists()  # nao ha o que tentar de novo: o audio nao tinha fala


def test_manter_audio_preserva_o_wav_apos_transcrever(tmp_path, monkeypatch):
    """Com MANTER_AUDIO ligado, o WAV sobrevive ao sucesso — pro usuario poder
    escutar o audio e conferir contra o texto durante os testes."""
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", True)
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    resultado = _processar(
        wav, espia, lambda c: {"texto": "aula", "modelo": "falso", "trechos": []}
    )

    assert resultado == 77
    assert wav.exists()


def test_manter_audio_tambem_preserva_quando_nao_ha_fala(tmp_path, monkeypatch):
    """Audio sem fala reconhecida tambem fica: durante um teste, e' justamente
    esse o arquivo que o usuario quer escutar pra entender por que deu vazio.

    Com a linha de estado (Task 1), esse caso agora tambem marca a transcricao
    como falhou com o motivo — o WAV sobreviver nao muda isso, sao as duas
    coisas acontecendo juntas: rastro no banco E arquivo preservado.
    """
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", True)
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    resultado = _processar(
        wav, espia, lambda c: {"texto": "   ", "modelo": "falso", "trechos": []}
    )

    assert resultado is None
    assert wav.exists()
    assert len(espia.falhou) == 1
    assert "fala" in espia.falhou[0][1].lower()
