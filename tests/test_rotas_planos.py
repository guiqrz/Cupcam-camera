"""Planos de aula ligados a' conversa + rotas /planos-de-aula (29/09/2026)."""

import pytest
from fastapi.testclient import TestClient

import cupcam.gestao.turmas as gestao_turmas
import cupcam.persistencia.banco as banco
import cupcam.web.api as api
from cupcam.ia import conversas
from cupcam.planejamento import planos

CHAVE_TESTE = "chave-de-teste"
HEADERS = {"X-API-Key": CHAVE_TESTE}
_CAMPOS = {"objetivos": ["Explicar"], "metodologia": [{"etapa": "A", "minutos": 10, "descricao": "d"}],
           "recomendacoes": [{"texto": "Retome a clorofila", "base": "onde_parou"}]}


@pytest.fixture
def cliente(banco_temporario, monkeypatch):
    monkeypatch.setattr(api, "API_KEY", CHAVE_TESTE)
    return TestClient(api.app)


@pytest.fixture
def turma_com_terca(banco_temporario):
    turma_id = gestao_turmas.cadastrar_turma("1A", "sala_1A")
    with banco.get_connection() as conn:
        aula_id = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) VALUES (?, 2, '08:00', '09:40')",
            (turma_id,),
        ).lastrowid
    return turma_id, aula_id


def test_mensagem_guarda_e_devolve_os_ids(turma_com_terca):
    turma_id, _ = turma_com_terca
    ids = [planos.criar_plano(turma_id, "Foto", _CAMPOS)["id"] for _ in range(2)]
    conversa_id = conversas.criar_conversa("Planos")
    conversas.adicionar_mensagem(conversa_id, "assistente", "Montei.", plano_de_aula_ids=ids)
    mensagem = conversas.buscar_conversa(conversa_id)["mensagens"][-1]
    assert mensagem["plano_de_aula_ids"] == ids


def test_mensagem_sem_planos_devolve_lista_vazia(banco_temporario):
    conversa_id = conversas.criar_conversa("X")
    conversas.adicionar_mensagem(conversa_id, "professor", "oi")
    assert conversas.buscar_conversa(conversa_id)["mensagens"][-1]["plano_de_aula_ids"] == []


def test_historico_leva_o_bloco_dos_planos(turma_com_terca):
    turma_id, _ = turma_com_terca
    plano_id = planos.criar_plano(turma_id, "Fotossíntese", _CAMPOS)["id"]
    conversa_id = conversas.criar_conversa("X")
    conversas.adicionar_mensagem(conversa_id, "assistente", "Montei.", plano_de_aula_ids=[plano_id])
    texto = conversas.historico_para_prompt(conversa_id)[-1]["texto"]
    assert "Fotossíntese" in texto and "1A" in texto and f"id {plano_id}" in texto


def test_rota_do_chat_vincula_planos_da_resposta(cliente, turma_com_terca, monkeypatch):
    turma_id, _ = turma_com_terca
    plano_id = planos.criar_plano(turma_id, "Foto", _CAMPOS)["id"]
    conversa_id = conversas.criar_conversa("X")

    def responder_falso(*args, **kwargs):
        return {"resposta": "Montei.", "modelo": "x", "acoes": [
            {"ferramenta": "salvar_planos_de_aula", "resultado": {"ok": True, "plano_ids": [plano_id]}},
        ]}

    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    monkeypatch.setattr(api.chat_ia, "responder_na_conversa", responder_falso)
    r = cliente.post(f"/ia/conversas/{conversa_id}/perguntar", headers=HEADERS, data={"pergunta": "plano"})
    assert r.status_code == 200
    assert conversas.buscar_conversa(conversa_id)["mensagens"][-1]["plano_de_aula_ids"] == [plano_id]
    assert planos.buscar_plano(plano_id)["conversa_id"] == conversa_id
