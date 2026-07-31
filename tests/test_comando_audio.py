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


def test_pedido_distingue_ausencia_de_desligado(tmp_path):
    """None (sem pedido) e False (pediu desligado) sao coisas diferentes.

    `ligar()` apaga este arquivo a cada captura, entao ausencia significa "o
    professor nao pediu nada agora". Ler isso como um "desliga" era o que matava
    a escolha inicial da tela no primeiro ciclo do loop (bug de 31/07/2026).
    """
    caminho = str(tmp_path / "comando_audio.json")

    assert comando_audio.ler_comando_audio_pedido(caminho) is None

    comando_audio.escrever_comando_audio(False, caminho)
    assert comando_audio.ler_comando_audio_pedido(caminho) is False

    comando_audio.escrever_comando_audio(True, caminho)
    assert comando_audio.ler_comando_audio_pedido(caminho) is True


def test_pedido_corrompido_e_ausencia_de_pedido(tmp_path):
    """Lixo em disco nao e' pedido: devolve None pra captura seguir como estava,
    em vez de trocar o microfone por causa de um arquivo quebrado."""
    caminho = tmp_path / "comando_audio.json"
    caminho.write_text("{lixo nao json", encoding="utf-8")

    assert comando_audio.ler_comando_audio_pedido(str(caminho)) is None


def test_pedido_com_valor_fora_do_formato_e_ausencia_de_pedido(tmp_path):
    """JSON valido mas com 'ativo' que nao e' bool (ex.: string "1") tambem e'
    None: aceitar valor truthy aqui ligaria audio por interpretacao livre."""
    caminho = tmp_path / "comando_audio.json"
    caminho.write_text('{"ativo": "sim"}', encoding="utf-8")

    assert comando_audio.ler_comando_audio_pedido(str(caminho)) is None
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
