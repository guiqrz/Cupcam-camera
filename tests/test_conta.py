"""Rotas /conta/* da tela Conta e da aba Equipe (subprojeto A, 27/09/2026).

Todas exigem X-API-Key (chamadas pelo servidor do app-cupcam) E X-Sessao.
"""

import pytest
from fastapi.testclient import TestClient

import cupcam.web.api as api
from cupcam.gestao import convites
from cupcam.gestao import usuarios as gestao_usuarios

CHAVE = {"X-API-Key": "chave-de-teste"}


@pytest.fixture
def cliente(banco_temporario, monkeypatch):
    monkeypatch.setattr(api, "API_KEY", "chave-de-teste")
    return TestClient(api.app)


def _conta(email, papel, senha="senha1"):
    uid = gestao_usuarios.criar_usuario(email, senha, papel)
    sessao = gestao_usuarios.trocar_token_por_sessao(
        gestao_usuarios.gerar_token_de_login(uid)
    )["sessao"]
    return uid, {**CHAVE, "X-Sessao": sessao}


def test_sem_sessao_e_401_com_detail_proprio(cliente):
    resposta = cliente.get("/conta/eu", headers=CHAVE)
    assert resposta.status_code == 401
    assert resposta.json()["detail"] == "sessao invalida ou expirada."


def test_sem_chave_e_401_mesmo_com_sessao(cliente):
    _, headers = _conta("a@escola.com", "professor")
    resposta = cliente.get("/conta/eu", headers={"X-Sessao": headers["X-Sessao"]})
    assert resposta.status_code == 401
    assert resposta.json()["detail"] != "sessao invalida ou expirada."


def test_eu_e_nome(cliente):
    uid, headers = _conta("a@escola.com", "professor")
    assert cliente.patch("/conta/nome", json={"nome": " Ana "}, headers=headers).json() == {"nome": "Ana"}
    eu = cliente.get("/conta/eu", headers=headers).json()
    assert eu == {
        "id": uid, "nome": "Ana", "email": "a@escola.com", "papel": "professor",
        "criado_em": eu["criado_em"],
    }
    assert cliente.patch("/conta/nome", json={"nome": "A"}, headers=headers).status_code == 422


def test_trocar_senha(cliente):
    _, headers = _conta("a@escola.com", "professor", senha="senha-velha")
    errada = cliente.post(
        "/conta/senha", json={"senha_atual": "x", "senha_nova": "senha-nova"}, headers=headers
    )
    assert errada.status_code == 400
    curta = cliente.post(
        "/conta/senha", json={"senha_atual": "senha-velha", "senha_nova": "1"}, headers=headers
    )
    assert curta.status_code == 422
    certa = cliente.post(
        "/conta/senha", json={"senha_atual": "senha-velha", "senha_nova": "senha-nova"}, headers=headers
    )
    assert certa.status_code == 200
    # A sessao de quem trocou continua valendo.
    assert cliente.get("/conta/eu", headers=headers).status_code == 200


def test_sair_de_todos(cliente):
    _, headers = _conta("a@escola.com", "professor")
    assert cliente.post("/conta/sair-de-todos", headers=headers).status_code == 204
    assert cliente.get("/conta/eu", headers=headers).status_code == 401


def test_professor_nao_ve_a_equipe_nem_convida(cliente):
    _, headers = _conta("p@escola.com", "professor")
    assert cliente.get("/conta/equipe", headers=headers).status_code == 403
    resposta = cliente.post(
        "/conta/convites", json={"email": "x@escola.com", "papel": "professor"}, headers=headers
    )
    assert resposta.status_code == 403


def test_coordenacao_forjando_convite_de_admin_e_403(cliente):
    _, headers = _conta("c@escola.com", "coordenacao")
    resposta = cliente.post(
        "/conta/convites", json={"email": "x@escola.com", "papel": "admin"}, headers=headers
    )
    assert resposta.status_code == 403


def test_coordenacao_forjando_acao_sobre_admin_e_403(cliente):
    admin, _ = _conta("admin@escola.com", "admin")
    _, headers = _conta("c@escola.com", "coordenacao")
    for acao in ("nova-senha", "desativar", "reativar"):
        assert cliente.post(f"/conta/usuarios/{admin}/{acao}", headers=headers).status_code == 403


def test_equipe_lista_pessoas_com_o_que_o_ator_pode_e_convites(cliente):
    admin, _ = _conta("admin@escola.com", "admin")
    prof, _ = _conta("p@escola.com", "professor")
    coord, headers = _conta("c@escola.com", "coordenacao")
    convites.gerar_convite("novo@escola.com", "professor", coord)

    equipe = cliente.get("/conta/equipe", headers=headers).json()
    por_id = {p["id"]: p for p in equipe["pessoas"]}
    assert por_id[prof]["pode"] == {"nova_senha": True, "desativar": True, "reativar": True}
    assert por_id[admin]["pode"] == {"nova_senha": False, "desativar": False, "reativar": False}
    assert por_id[coord]["pode"]["desativar"] is False
    assert [c["email"] for c in equipe["convites_pendentes"]] == ["novo@escola.com"]
    assert equipe["papeis_convidaveis"] == ["coordenacao", "professor"]
    assert "senha_hash" not in por_id[prof]


def test_convidar_cancelar_e_409(cliente):
    _, headers = _conta("admin@escola.com", "admin")
    criado = cliente.post(
        "/conta/convites", json={"email": "Novo@Escola.com", "papel": "professor"}, headers=headers
    )
    assert criado.status_code == 201
    assert set(criado.json()) == {"id", "token", "expira_em"}
    assert cliente.delete(f"/conta/convites/{criado.json()['id']}", headers=headers).status_code == 204
    assert cliente.delete(f"/conta/convites/{criado.json()['id']}", headers=headers).status_code == 404
    duplicado = cliente.post(
        "/conta/convites", json={"email": "admin@escola.com", "papel": "professor"}, headers=headers
    )
    assert duplicado.status_code == 409
    sem_arroba = cliente.post(
        "/conta/convites", json={"email": "sem-arroba", "papel": "professor"}, headers=headers
    )
    assert sem_arroba.status_code == 422


def test_coordenacao_nao_cancela_convite_de_admin(cliente):
    admin, _ = _conta("admin@escola.com", "admin")
    _, headers = _conta("c@escola.com", "coordenacao")
    convite = convites.gerar_convite("x@escola.com", "admin", admin)
    assert cliente.delete(f"/conta/convites/{convite['id']}", headers=headers).status_code == 403


def test_desativar_reativar_e_nova_senha(cliente):
    _, headers = _conta("admin@escola.com", "admin")
    prof, headers_prof = _conta("p@escola.com", "professor")
    assert cliente.post(f"/conta/usuarios/{prof}/desativar", headers=headers).status_code == 204
    assert cliente.get("/conta/eu", headers=headers_prof).status_code == 401
    assert cliente.post(f"/conta/usuarios/{prof}/reativar", headers=headers).status_code == 204
    link = cliente.post(f"/conta/usuarios/{prof}/nova-senha", headers=headers)
    assert link.status_code == 201
    assert convites.ler_link(link.json()["token"])["tipo"] == "nova_senha"
    assert cliente.post("/conta/usuarios/9999/desativar", headers=headers).status_code == 404


def test_ultimo_admin_nao_se_desativa_nem_e_desativado(cliente):
    admin, headers = _conta("admin@escola.com", "admin")
    assert cliente.post(f"/conta/usuarios/{admin}/desativar", headers=headers).status_code == 403


def test_senha_atual_errada_de_uma_conta_nao_trava_a_troca_das_outras(cliente):
    """Todas as chamadas chegam do MESMO IP (o servidor do app na Vercel).

    Se o limite fosse pelo IP de quem chama, 5 senhas atuais erradas de uma
    pessoa travariam a troca de senha da escola inteira.
    """
    _, ana = _conta("ana@escola.com", "professor", senha="senha-da-ana")
    _, bia = _conta("bia@escola.com", "professor", senha="senha-da-bia")
    for _ in range(gestao_usuarios.LIMITE_DE_TENTATIVAS):
        resposta = cliente.post(
            "/conta/senha", json={"senha_atual": "errada", "senha_nova": "senha-nova"}, headers=ana
        )
        assert resposta.status_code == 400
    assert cliente.post(
        "/conta/senha", json={"senha_atual": "errada", "senha_nova": "senha-nova"}, headers=ana
    ).status_code == 429
    assert cliente.post(
        "/conta/senha",
        json={"senha_atual": "senha-da-bia", "senha_nova": "senha-nova"},
        headers=bia,
    ).status_code == 200
