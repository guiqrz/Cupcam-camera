"""Testes das rotas /auth/* (cupcam/web/api.py) — fatia 1 do login.

Diferente do resto da API: estas rotas NAO exigem X-API-Key (ver spec
2026-09-22). O TestClient aqui nao manda HEADERS de proposito, pra provar
que a ausencia da chave nao barra login.
"""

import pytest
from fastapi.testclient import TestClient

import cupcam.persistencia.banco as banco
import cupcam.web.api as api
from cupcam.gestao import usuarios as gestao_usuarios


@pytest.fixture
def cliente(banco_temporario, monkeypatch):
    monkeypatch.setattr(api, "API_KEY", "chave-de-teste")
    return TestClient(api.app)


def test_login_sem_x_api_key_funciona(cliente):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-forte", "professor")
    resposta = cliente.post(
        "/auth/login", json={"email": "prof@escola.com", "senha": "senha-forte"}
    )
    assert resposta.status_code == 201
    assert "token" in resposta.json()


def test_login_senha_errada_401(cliente):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-certa", "professor")
    resposta = cliente.post(
        "/auth/login", json={"email": "prof@escola.com", "senha": "senha-errada"}
    )
    assert resposta.status_code == 401


def test_login_5_tentativas_erradas_bloqueia_a_6a(cliente):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-certa", "professor")
    for _ in range(5):
        cliente.post(
            "/auth/login", json={"email": "prof@escola.com", "senha": "errada"}
        )
    resposta = cliente.post(
        "/auth/login", json={"email": "prof@escola.com", "senha": "senha-certa"}
    )
    assert resposta.status_code == 429


def test_trocar_token_valido_devolve_sessao(cliente):
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)

    resposta = cliente.post("/auth/trocar-token", json={"token": token})
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["usuario"]["papel"] == "professor"
    assert "sessao" in corpo


def test_trocar_token_invalido_401(cliente):
    resposta = cliente.post("/auth/trocar-token", json={"token": "invalido"})
    assert resposta.status_code == 401


def test_criar_usuario_sem_sessao_401(cliente):
    resposta = cliente.post(
        "/auth/criar-usuario",
        json={"email": "novo@escola.com", "senha": "senha1", "papel": "professor"},
    )
    assert resposta.status_code == 401


def test_criar_usuario_com_sessao_admin_funciona(cliente):
    admin_id = gestao_usuarios.criar_usuario("admin@escola.com", "senha-admin", "admin")
    token = gestao_usuarios.gerar_token_de_login(admin_id)
    sessao = gestao_usuarios.trocar_token_por_sessao(token)["sessao"]

    resposta = cliente.post(
        "/auth/criar-usuario",
        json={"email": "prof@escola.com", "senha": "senha1", "papel": "professor"},
        headers={"X-Sessao": sessao},
    )
    assert resposta.status_code == 201


def test_criar_usuario_com_sessao_professor_401(cliente):
    prof_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(prof_id)
    sessao = gestao_usuarios.trocar_token_por_sessao(token)["sessao"]

    resposta = cliente.post(
        "/auth/criar-usuario",
        json={"email": "outro@escola.com", "senha": "senha1", "papel": "professor"},
        headers={"X-Sessao": sessao},
    )
    assert resposta.status_code == 401


def test_outras_rotas_continuam_exigindo_x_api_key(cliente):
    resposta = cliente.get("/turmas")
    assert resposta.status_code == 401
