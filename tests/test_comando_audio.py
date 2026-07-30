from cupcam.audio import comando_audio


def test_escrever_e_ler_comando(tmp_path):
    caminho = str(tmp_path / "comando_audio.json")

    assert comando_audio.escrever_comando_audio(True, caminho) is True
    assert comando_audio.ler_comando_audio(caminho) is True

    comando_audio.escrever_comando_audio(False, caminho)
    assert comando_audio.ler_comando_audio(caminho) is False


def test_arquivo_ausente_cai_no_padrao_desligado(tmp_path):
    """Sem comando nenhum, o microfone fica DESLIGADO. Um canal quebrado nunca
    pode resultar em gravacao que o professor nao pediu."""
    caminho = str(tmp_path / "nao_existe.json")

    assert comando_audio.ler_comando_audio(caminho) is False


def test_arquivo_corrompido_cai_no_padrao_desligado(tmp_path):
    caminho = tmp_path / "comando_audio.json"
    caminho.write_text("{lixo nao json", encoding="utf-8")

    assert comando_audio.ler_comando_audio(str(caminho)) is False


def test_escrita_nao_deixa_arquivo_temporario(tmp_path):
    caminho = str(tmp_path / "comando_audio.json")

    comando_audio.escrever_comando_audio(True, caminho)

    assert not (tmp_path / "comando_audio.json.tmp").exists()


def test_limpar_comando_e_idempotente(tmp_path):
    caminho = str(tmp_path / "comando_audio.json")
    comando_audio.escrever_comando_audio(True, caminho)

    comando_audio.limpar_comando_audio(caminho)
    comando_audio.limpar_comando_audio(caminho)  # nao levanta

    assert comando_audio.ler_comando_audio(caminho) is False
