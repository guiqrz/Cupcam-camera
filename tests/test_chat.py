import pytest

from cupcam.ia import chat


def test_responder_usa_o_prompt_e_devolve_texto(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    enviados = {}

    def enviar_falso(prompt, modelo, chave):
        enviados["prompt"] = prompt
        enviados["modelo"] = modelo
        return "Você falou de mitose."

    resultado = chat.responder(
        "do que eu falei?", "Hoje vimos mitose.", enviar=enviar_falso
    )

    assert resultado["resposta"] == "Você falou de mitose."
    assert "Hoje vimos mitose." in enviados["prompt"]
    assert resultado["modelo"] == chat.MODELO_PADRAO


def test_modelo_padrao_e_um_id_versionado_e_nao_um_alias_latest():
    """A API do Gemini NAO tem alias "-latest" pros Flash-Lite (conferido em
    30/07/2026): so' existem IDs versionados. Um alias inventado passaria por
    todos os testes com duble e so' quebraria na primeira chamada real."""
    assert chat.MODELO_PADRAO == "gemini-3.5-flash-lite"
    assert "latest" not in chat.MODELO_PADRAO


def test_sem_chave_configurada_nao_chama_a_api(monkeypatch):
    """Sem chave, responde "nao configurado" em vez de quebrar: o resto do app
    (chamada, relatorio) nao pode depender de o professor ter uma chave."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    chamou = []

    with pytest.raises(chat.ErroDeChat, match="não configurad"):
        chat.responder("x", "y", enviar=lambda *a, **k: chamou.append(a))

    assert chamou == []


def test_chave_configurada_reflete_o_ambiente(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert chat.chave_configurada() is False

    monkeypatch.setenv("GEMINI_API_KEY", "abc")
    assert chat.chave_configurada() is True


def test_chave_vazia_conta_como_nao_configurada(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "   ")

    assert chat.chave_configurada() is False


def test_falha_na_api_vira_erro_de_chat(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave")

    def enviar_quebrado(prompt, modelo, chave):
        raise RuntimeError("429 quota excedida")

    with pytest.raises(chat.ErroDeChat, match="quota"):
        chat.responder("x", "y", enviar=enviar_quebrado)


def test_transcricao_vazia_e_rejeitada_antes_da_api(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave")
    chamou = []

    with pytest.raises(chat.ErroDeChat, match="sem transcri"):
        chat.responder("x", "   ", enviar=lambda *a, **k: chamou.append(a))

    assert chamou == []


def test_responder_na_conversa_usa_o_modelo_da_preferencia(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    monkeypatch.setattr(
        "cupcam.ia.chat.preferencias.ler_modelo", lambda: "gemini-3.5-flash"
    )
    capturado = {}

    def enviar_falso(prompt, modelo, chave, arquivos=None):
        capturado["modelo"] = modelo
        capturado["prompt"] = prompt
        return "resposta do modelo"

    resultado = chat.responder_na_conversa(
        "e aí?", enviar=enviar_falso
    )

    assert resultado["resposta"] == "resposta do modelo"
    assert resultado["modelo"] == "gemini-3.5-flash"
    assert capturado["modelo"] == "gemini-3.5-flash"


def test_responder_na_conversa_sem_chave_levanta(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(chat.ErroDeChat):
        chat.responder_na_conversa("e aí?")


def test_responder_na_conversa_aceita_pergunta_sem_anexo(monkeypatch):
    """Diferente do chat de aula unica, aqui pergunta solta e' valida."""
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    resultado = chat.responder_na_conversa(
        "quanto é 2+2?", enviar=lambda *a, **k: "4"
    )
    assert resultado["resposta"] == "4"


def test_pergunta_vazia_e_recusada(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    with pytest.raises(chat.ErroDeChat):
        chat.responder_na_conversa("   ", enviar=lambda *a, **k: "nunca chega")
