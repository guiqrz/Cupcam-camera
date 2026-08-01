import pytest

from cupcam.audio import transcricao


def test_transcrever_usa_a_implementacao_registrada(tmp_path):
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"nao importa, a implementacao e' falsa")

    def falsa(caminho):
        return {
            "texto": "Hoje falamos de mitose.",
            "trechos": [
                {"segundo_inicio": 0, "segundo_fim": 3, "texto": "Hoje falamos de mitose."}
            ],
        }

    transcricao.registrar_implementacao("falsa", falsa)
    resultado = transcricao.transcrever(str(wav), modelo="falsa")

    assert resultado["texto"] == "Hoje falamos de mitose."
    # O nome do modelo volta no resultado pra ficar gravado no banco: saber QUEM
    # gerou o texto importa quando trocarmos de modelo depois do teste na sala.
    assert resultado["modelo"] == "falsa"
    assert resultado["trechos"][0]["segundo_fim"] == 3


def test_modelo_desconhecido_levanta_erro(tmp_path):
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"x")

    with pytest.raises(transcricao.ErroDeTranscricao, match="desconhecid"):
        transcricao.transcrever(str(wav), modelo="modelo-que-nao-existe")


def test_arquivo_inexistente_levanta_erro():
    transcricao.registrar_implementacao("falsa", lambda caminho: {"texto": "x"})

    with pytest.raises(transcricao.ErroDeTranscricao, match="nao encontrado"):
        transcricao.transcrever("/caminho/que/nao/existe.wav", modelo="falsa")


def test_trechos_ausentes_viram_lista_vazia(tmp_path):
    """Implementacao que devolve so' o texto continua valida: os trechos sao
    opcionais no contrato, e lista vazia e' resultado legitimo (audio sem fala)."""
    wav = tmp_path / "aula.wav"
    wav.write_bytes(b"x")
    transcricao.registrar_implementacao("so_texto", lambda caminho: {"texto": "oi"})

    resultado = transcricao.transcrever(str(wav), modelo="so_texto")

    assert resultado["trechos"] == []
