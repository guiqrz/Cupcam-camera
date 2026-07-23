"""Testes da API HTTP pro site (cupcam/web/api.py).

Usa o TestClient do FastAPI: simula requisicoes HTTP reais (rotas, headers,
status code, JSON) sem subir servidor nenhum. O banco vem da fixture
banco_temporario (conftest), igual aos outros testes de persistencia.

A chave de API e' trocada por monkeypatch em cupcam.web.api.API_KEY — os testes
nao dependem do valor real de config.API_KEY (que pode vir de variavel de
ambiente na maquina).
"""

import json

import pytest
from fastapi.testclient import TestClient

import cupcam.persistencia.banco as banco
import cupcam.web.api as api

CHAVE_TESTE = "chave-de-teste"
HEADERS = {"X-API-Key": CHAVE_TESTE}


@pytest.fixture
def cliente(banco_temporario, monkeypatch):
    """TestClient com banco isolado e chave de API conhecida."""
    monkeypatch.setattr(api, "API_KEY", CHAVE_TESTE)
    return TestClient(api.app)


# --- Helpers de montagem (mesmo estilo de test_consultas.py) ------------------

def _criar_turma(nome="32TB - Biologia", sala_id="sala_32A"):
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id, dia_semana, hora_inicio, hora_fim) VALUES (?, ?, 1, '08:00', '09:40')",
            (nome, sala_id),
        )
        return cursor.lastrowid


def _criar_aluno(ra, nome, turma_id):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", (ra, nome, turma_id)
        )


def _criar_sessao(turma_id, iniciada_em="2026-07-10 08:00:00", encerrada_em="2026-07-10 09:40:00"):
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, iniciada_em, encerrada_em),
        )
        return cursor.lastrowid


def _marcar_chamada(sessao_id, aluno_ra, presente=0, detectado=0):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente, presente) VALUES (?, ?, ?, ?)",
            (sessao_id, aluno_ra, detectado, presente),
        )


def _linha_da_chamada(sessao_id, aluno_ra):
    with banco.get_connection() as conn:
        return conn.execute(
            "SELECT * FROM chamada WHERE sessao_id = ? AND aluno_ra = ?",
            (sessao_id, aluno_ra),
        ).fetchone()


# --- Chave de API ------------------------------------------------------------

def test_sem_chave_devolve_401(cliente):
    resposta = cliente.get("/turmas")
    assert resposta.status_code == 401


def test_chave_errada_devolve_401(cliente):
    resposta = cliente.get("/turmas", headers={"X-API-Key": "chave-errada"})
    assert resposta.status_code == 401


# --- GET /turmas -------------------------------------------------------------

def test_listar_turmas(cliente):
    turma_id = _criar_turma()

    resposta = cliente.get("/turmas", headers=HEADERS)

    assert resposta.status_code == 200
    turmas = resposta.json()
    assert len(turmas) == 1
    assert turmas[0]["id"] == turma_id
    assert turmas[0]["nome"] == "32TB - Biologia"


# --- GET /turmas/{id}/aulas --------------------------------------------------

def test_aulas_turma_inexistente_devolve_404(cliente):
    resposta = cliente.get("/turmas/999/aulas", headers=HEADERS)
    assert resposta.status_code == 404


def test_aulas_da_turma(cliente):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.get(f"/turmas/{turma_id}/aulas", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["turma"]["id"] == turma_id
    assert corpo["aulas"][0]["sessao_id"] == sessao_id


# --- GET /sessoes/{id}/relatorio ---------------------------------------------

def test_relatorio_sessao_inexistente_devolve_404(cliente):
    resposta = cliente.get("/sessoes/999/relatorio", headers=HEADERS)
    assert resposta.status_code == 404


def test_relatorio_da_sessao(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "RA1", presente=1, detectado=1)
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame, percentuais_json) VALUES (?, ?, 1.0, ?)",
            ("sala_32A", "2026-07-10 08:00:30", json.dumps({"atento": 0.8, "desatento": 0.2})),
        )

    resposta = cliente.get(f"/sessoes/{sessao_id}/relatorio", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["engajamento_medio_pct"] == 80
    assert corpo["presenca"] == {
        "detectados": 1, "presentes": 1, "total": 1, "pct": 100.0, "ausentes": 0,
    }
    assert corpo["linha_do_tempo"] == [{"minuto": 0, "horario": "08:00", "atencao_pct": 80}]


# --- GET /sessoes/{id}/chamada -----------------------------------------------

def test_chamada_sessao_inexistente_devolve_404(cliente):
    resposta = cliente.get("/sessoes/999/chamada", headers=HEADERS)
    assert resposta.status_code == 404


def test_chamada_da_sessao(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "RA1", presente=1, detectado=1)

    resposta = cliente.get(f"/sessoes/{sessao_id}/chamada", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["resumo"]["presentes"] == 1
    assert corpo["alunos"][0]["ra"] == "RA1"
    assert "frequencia_pct" in corpo["alunos"][0]


# --- GET /turmas/{id}/estatisticas -------------------------------------------

def test_estatisticas_turma_inexistente_devolve_404(cliente):
    resposta = cliente.get("/turmas/999/estatisticas", headers=HEADERS)
    assert resposta.status_code == 404


def test_estatisticas_da_turma(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    _criar_sessao(turma_id)

    resposta = cliente.get(f"/turmas/{turma_id}/estatisticas", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["aulas_monitoradas"] == 1
    assert corpo["alunos_analisados"] == 1


# --- POST /sessoes/{id}/chamada/{ra}/confirmar -------------------------------

def test_confirmar_presenca_atualiza_linha_existente(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "RA1", presente=1, detectado=1)

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chamada/RA1/confirmar",
        headers=HEADERS,
        json={"presente": False},  # professor corrige a deteccao pra falta
    )

    assert resposta.status_code == 200
    linha = _linha_da_chamada(sessao_id, "RA1")
    assert linha["presente"] == 0
    assert linha["confirmado_professor"] == 1
    assert linha["detectado_automaticamente"] == 1  # registro da camera preservado


def test_confirmar_presenca_cria_linha_quando_nao_existe(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)  # sem linha de chamada pro RA1

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chamada/RA1/confirmar",
        headers=HEADERS,
        json={"presente": True},
    )

    assert resposta.status_code == 200
    linha = _linha_da_chamada(sessao_id, "RA1")
    assert linha["presente"] == 1
    assert linha["confirmado_professor"] == 1


def test_confirmar_presenca_aluno_inexistente_devolve_404(cliente):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chamada/RA_FANTASMA/confirmar",
        headers=HEADERS,
        json={"presente": True},
    )

    assert resposta.status_code == 404


def test_confirmar_presenca_corpo_invalido_devolve_422(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chamada/RA1/confirmar",
        headers=HEADERS,
        json={},  # falta o campo "presente" — FastAPI valida sozinho
    )

    assert resposta.status_code == 422


# --- GET /admin/visao ---------------------------------------------------------

def test_visao_admin_sem_chave_devolve_401(cliente):
    resposta = cliente.get("/admin/visao")
    assert resposta.status_code == 401


def test_visao_admin_banco_vazio(cliente):
    resposta = cliente.get("/admin/visao", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["turmas"] == []
    assert corpo["alunos"] == []
    assert corpo["totais"] == {"turmas": 0, "alunos": 0}


def test_visao_admin_com_dados(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)

    resposta = cliente.get("/admin/visao", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["totais"] == {"turmas": 1, "alunos": 1}
    assert corpo["turmas"][0]["id"] == turma_id
    assert corpo["turmas"][0]["total_alunos"] == 1
    assert corpo["alunos"][0]["ra"] == "RA1"


# --- POST /admin/turmas --------------------------------------------------------

def test_criar_turma_sem_chave_devolve_401(cliente):
    resposta = cliente.post(
        "/admin/turmas",
        json={
            "nome": "32TB - Biologia",
            "sala_id": "sala_32A",
            "dia_semana": 1,
            "hora_inicio": "08:00",
            "hora_fim": "09:40",
        },
    )
    assert resposta.status_code == 401


def test_criar_turma_ok(cliente):
    resposta = cliente.post(
        "/admin/turmas",
        headers=HEADERS,
        json={
            "nome": "32TB - Biologia",
            "sala_id": "sala_32A",
            "dia_semana": 1,
            "hora_inicio": "08:00",
            "hora_fim": "09:40",
        },
    )

    assert resposta.status_code == 201
    corpo = resposta.json()
    assert "id" in corpo

    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT * FROM turmas WHERE id = ?", (corpo["id"],)
        ).fetchone()
    assert linha["nome"] == "32TB - Biologia"
    assert linha["sala_id"] == "sala_32A"


def test_criar_turma_dia_invalido_devolve_422(cliente):
    resposta = cliente.post(
        "/admin/turmas",
        headers=HEADERS,
        json={
            "nome": "32TB - Biologia",
            "sala_id": "sala_32A",
            "dia_semana": 9,
            "hora_inicio": "08:00",
            "hora_fim": "09:40",
        },
    )

    assert resposta.status_code == 422


def test_criar_turma_hora_invalida_devolve_422(cliente):
    resposta = cliente.post(
        "/admin/turmas",
        headers=HEADERS,
        json={
            "nome": "32TB - Biologia",
            "sala_id": "sala_32A",
            "dia_semana": 1,
            "hora_inicio": "25:00",
            "hora_fim": "09:40",
        },
    )

    assert resposta.status_code == 422


def test_criar_turma_fim_antes_do_inicio_devolve_422(cliente):
    resposta = cliente.post(
        "/admin/turmas",
        headers=HEADERS,
        json={
            "nome": "32TB - Biologia",
            "sala_id": "sala_32A",
            "dia_semana": 1,
            "hora_inicio": "09:40",
            "hora_fim": "08:00",
        },
    )

    assert resposta.status_code == 422
