from cupcam.audio import pos_sessao
from cupcam.audio.transcricao import ErroDeTranscricao


def test_sucesso_grava_no_banco_e_apaga_o_wav(tmp_path):
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    gravado = {}

    def transcrever_falso(caminho):
        return {"texto": "aula sobre mitose", "modelo": "falso", "trechos": []}

    def gravar_falso(**kwargs):
        gravado.update(kwargs)
        return 123

    resultado = pos_sessao.processar_audio_da_sessao(
        9, str(wav), transcrever=transcrever_falso, gravar=gravar_falso
    )

    assert resultado == 123
    assert gravado["texto"] == "aula sobre mitose"
    assert gravado["sessao_id"] == 9
    assert gravado["modelo"] == "falso"
    # O audio e' apagado assim que a transcricao sai — mesmo principio que o
    # projeto ja aplica a foto original do aluno.
    assert not wav.exists()


def test_falha_na_transcricao_mantem_o_wav(tmp_path):
    """Perder a aula por erro transitorio seria pior que manter o arquivo um
    pouco mais: com o WAV no lugar da' pra tentar de novo."""
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")

    def transcrever_quebrado(caminho):
        raise ErroDeTranscricao("modelo nao carregou")

    resultado = pos_sessao.processar_audio_da_sessao(
        9, str(wav), transcrever=transcrever_quebrado, gravar=lambda **k: 1
    )

    assert resultado is None
    assert wav.exists()


def test_falha_ao_gravar_no_banco_mantem_o_wav(tmp_path):
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")

    def gravar_quebrado(**kwargs):
        raise RuntimeError("banco travado")

    resultado = pos_sessao.processar_audio_da_sessao(
        9,
        str(wav),
        transcrever=lambda c: {"texto": "x", "modelo": "falso", "trechos": []},
        gravar=gravar_quebrado,
    )

    assert resultado is None
    assert wav.exists()


def test_wav_ausente_devolve_none_sem_estourar(tmp_path):
    resultado = pos_sessao.processar_audio_da_sessao(
        9,
        str(tmp_path / "nao_existe.wav"),
        transcrever=lambda c: {"texto": "x", "modelo": "f", "trechos": []},
        gravar=lambda **k: 1,
    )

    assert resultado is None


def test_texto_vazio_nao_grava_transcricao(tmp_path):
    """Aula em silencio (ou microfone mudo) nao vira linha no banco: transcricao
    vazia nao serve pro chat nem pro resumo, e ocuparia espaco com nada."""
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    chamou_gravar = []

    resultado = pos_sessao.processar_audio_da_sessao(
        9,
        str(wav),
        transcrever=lambda c: {"texto": "   ", "modelo": "falso", "trechos": []},
        gravar=lambda **k: chamou_gravar.append(k) or 1,
    )

    assert resultado is None
    assert chamou_gravar == []
    assert not wav.exists()  # nao ha o que tentar de novo: o audio nao tinha fala


def test_manter_audio_preserva_o_wav_apos_transcrever(tmp_path, monkeypatch):
    """Com MANTER_AUDIO ligado, o WAV sobrevive ao sucesso — pro usuario poder
    escutar o audio e conferir contra o texto durante os testes."""
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", True)
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")

    resultado = pos_sessao.processar_audio_da_sessao(
        9,
        str(wav),
        transcrever=lambda c: {"texto": "aula", "modelo": "falso", "trechos": []},
        gravar=lambda **k: 123,
    )

    assert resultado == 123
    assert wav.exists()


def test_manter_audio_tambem_preserva_quando_nao_ha_fala(tmp_path, monkeypatch):
    """Audio sem fala reconhecida tambem fica: durante um teste, e' justamente
    esse o arquivo que o usuario quer escutar pra entender por que deu vazio."""
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", True)
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")

    resultado = pos_sessao.processar_audio_da_sessao(
        9,
        str(wav),
        transcrever=lambda c: {"texto": "   ", "modelo": "falso", "trechos": []},
        gravar=lambda **k: 1,
    )

    assert resultado is None
    assert wav.exists()
