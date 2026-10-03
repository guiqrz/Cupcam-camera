"""Roteiro da aula: gerar_e_salvar e as rotas (01/10/2026)."""

import json

import pytest
from fastapi.testclient import TestClient

import cupcam.gestao.turmas as gestao_turmas
import cupcam.persistencia.banco as banco
import cupcam.web.api as api
from cupcam.ia import chat
from cupcam.planejamento import contexto, planos, roteiros

from conftest import headers_de_admin

CHAVE_TESTE = "chave-de-teste"
HEADERS = {"X-API-Key": CHAVE_TESTE}
_CAMPOS = {"objetivos": ["x"], "metodologia": [{"etapa": "Início", "minutos": 10, "descricao": "d"}]}
_OK = json.dumps({"abertura": "Oi", "blocos": [{"topicos": ["Mutação"]}], "fechamento": "Até"})


class _ErroDoGemini(Exception):
    def __init__(self, code):
        super().__init__(f"erro {code}")
        self.code = code


@pytest.fixture
def cliente(banco_temporario, monkeypatch):
    monkeypatch.setattr(api, "API_KEY", CHAVE_TESTE)
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    # Zera as esperas da insistencia (4s/12s por modelo): gerar_roteiro resolve
    # `time.sleep` na chamada, entao trocar aqui vale pra rota inteira.
    monkeypatch.setattr("cupcam.ia.roteiro.time.sleep", lambda s: None)
    return TestClient(api.app, headers=headers_de_admin())


@pytest.fixture
def plano_id(banco_temporario):
    turma_id = gestao_turmas.cadastrar_turma("1A", "sala_1A")
    return planos.criar_plano(turma_id, "Mutações", _CAMPOS)["id"]


def _gemini_devolvendo(monkeypatch, *respostas, prompts=None):
    fila = list(respostas)
    def enviar(prompt, modelo, chave, arquivos=None):
        if prompts is not None:
            prompts.append(prompt)
        r = fila.pop(0) if len(fila) > 1 else fila[0]
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(chat, "_enviar_ao_gemini", enviar)


def test_contexto_chega_ao_modelo_mas_nao_e_gravado(cliente, plano_id, monkeypatch):
    sentinela = "FRASE-SENTINELA-DA-TRANSCRICAO"
    original = contexto.montar_contexto
    def com_sentinela(*a, **k):
        ctx = original(*a, **k)
        ctx["transcricao"] = [{"data": "2026-09-30", "trecho": sentinela}]
        return ctx
    monkeypatch.setattr(contexto, "montar_contexto", com_sentinela)
    prompts = []
    _gemini_devolvendo(monkeypatch, _OK, prompts=prompts)
    r = cliente.post(f"/planos-de-aula/{plano_id}/roteiro", headers=HEADERS)
    assert r.status_code == 200
    assert sentinela in prompts[0]
    with banco.get_connection() as conn:
        linha = dict(conn.execute("SELECT * FROM roteiros_de_aula WHERE plano_id = ?", (plano_id,)).fetchone())
    assert sentinela not in repr(linha)
    for formato in ("docx", "pdf"):
        arquivo = cliente.get(f"/planos-de-aula/{plano_id}/roteiro/arquivo", headers=HEADERS,
                              params={"formato": formato})
        assert sentinela.encode() not in arquivo.content


def test_post_gera_e_get_le(cliente, plano_id, monkeypatch):
    _gemini_devolvendo(monkeypatch, _OK)
    r = cliente.post(f"/planos-de-aula/{plano_id}/roteiro", headers=HEADERS)
    assert r.status_code == 200 and r.json()["conteudo"]["blocos"][0]["etapa"] == "Início"
    assert cliente.get(f"/planos-de-aula/{plano_id}/roteiro", headers=HEADERS).status_code == 200
    assert cliente.get(f"/planos-de-aula/{plano_id}", headers=HEADERS).json()["roteiro_gerado_em"]


def test_post_plano_inexistente_404(cliente, banco_temporario):
    assert cliente.post("/planos-de-aula/999/roteiro", headers=HEADERS).status_code == 404


def test_post_plano_sem_etapas_409(cliente, banco_temporario):
    turma_id = gestao_turmas.cadastrar_turma("1B", "sala_1B")
    plano = planos.criar_plano(turma_id, "X", {"objetivos": ["x"]})["id"]
    r = cliente.post(f"/planos-de-aula/{plano}/roteiro", headers=HEADERS)
    assert r.status_code == 409 and r.json()["detail"] == {"motivo": "sem_etapas"}


def test_post_ia_sobrecarregada_503(cliente, plano_id, monkeypatch):
    _gemini_devolvendo(monkeypatch, _ErroDoGemini(503))
    assert cliente.post(f"/planos-de-aula/{plano_id}/roteiro", headers=HEADERS).status_code == 503


def test_post_resposta_inaproveitavel_502(cliente, plano_id, monkeypatch):
    _gemini_devolvendo(monkeypatch, "não sou json")
    assert cliente.post(f"/planos-de-aula/{plano_id}/roteiro", headers=HEADERS).status_code == 502


def test_gerar_de_novo_falhando_mantem_o_anterior(cliente, plano_id, monkeypatch):
    _gemini_devolvendo(monkeypatch, _OK)
    cliente.post(f"/planos-de-aula/{plano_id}/roteiro", headers=HEADERS)
    _gemini_devolvendo(monkeypatch, _ErroDoGemini(503))
    assert cliente.post(f"/planos-de-aula/{plano_id}/roteiro", headers=HEADERS).status_code == 503
    assert roteiros.buscar_roteiro(plano_id)["conteudo"]["abertura"] == "Oi"


def test_get_sem_roteiro_404(cliente, plano_id):
    assert cliente.get(f"/planos-de-aula/{plano_id}/roteiro", headers=HEADERS).status_code == 404
    assert cliente.get(f"/planos-de-aula/{plano_id}/roteiro/arquivo", headers=HEADERS,
                       params={"formato": "pdf"}).status_code == 404


@pytest.mark.parametrize("formato, tipo", [
    ("pdf", "application/pdf"),
    ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
])
def test_arquivo(cliente, plano_id, monkeypatch, formato, tipo):
    _gemini_devolvendo(monkeypatch, _OK)
    cliente.post(f"/planos-de-aula/{plano_id}/roteiro", headers=HEADERS)
    r = cliente.get(f"/planos-de-aula/{plano_id}/roteiro/arquivo", headers=HEADERS, params={"formato": formato})
    assert r.status_code == 200 and r.headers["content-type"] == tipo
    assert f'filename="roteiro-1a-mutacoes.{formato}"' in r.headers["content-disposition"]


def test_arquivo_formato_invalido_422(cliente, plano_id):
    assert cliente.get(f"/planos-de-aula/{plano_id}/roteiro/arquivo", headers=HEADERS,
                       params={"formato": "pptx"}).status_code == 422


def test_rotas_exigem_chave(cliente, plano_id):
    assert cliente.post(f"/planos-de-aula/{plano_id}/roteiro").status_code == 401
