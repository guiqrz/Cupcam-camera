"""Testes das rotas /auth/* (cupcam/web/api.py) — fatia 1 do login.

Diferente do resto da API: estas rotas NAO exigem X-API-Key (ver spec
2026-09-22). O TestClient aqui nao manda HEADERS de proposito, pra provar
que a ausencia da chave nao barra login.
"""

import hashlib
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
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


def test_outras_rotas_continuam_exigindo_x_api_key(cliente):
    resposta = cliente.get("/turmas")
    assert resposta.status_code == 401


# --- reserva da tentativa, limite por conta, log mascarado ---------------------


def _contar_tentativas():
    with banco.get_connection() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM tentativas_login_falhas"
        ).fetchone()["n"]


def test_login_certo_nao_deixa_tentativa_registrada(cliente):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-forte", "professor")
    resposta = cliente.post(
        "/auth/login", json={"email": "prof@escola.com", "senha": "senha-forte"}
    )
    assert resposta.status_code == 201
    assert _contar_tentativas() == 0


def test_login_errado_deixa_a_tentativa_registrada(cliente):
    cliente.post("/auth/login", json={"email": "prof@escola.com", "senha": "x"})
    assert _contar_tentativas() == 1


def test_login_barra_conta_atacada_de_varios_ips(cliente):
    """10 falhas na mesma conta, de IPs diferentes, bloqueiam a 11a."""
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-certa", "professor")
    for indice in range(10):
        gestao_usuarios.reservar_tentativa_de_login(f"10.0.0.{indice}", "prof@escola.com")

    resposta = cliente.post(
        "/auth/login", json={"email": "prof@escola.com", "senha": "senha-certa"}
    )
    assert resposta.status_code == 429


def test_login_com_senha_acima_de_72_bytes_e_401_nao_500(cliente):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-certa", "professor")
    resposta = cliente.post(
        "/auth/login", json={"email": "prof@escola.com", "senha": "a" * 100}
    )
    assert resposta.status_code == 401


def test_log_de_falha_mascara_o_email(cliente, caplog):
    """Quem cola a senha no campo de email nao pode ve-la no log do Render."""
    caplog.set_level("WARNING", logger="cupcam")
    cliente.post(
        "/auth/login", json={"email": "minhasenhasecreta@escola.com", "senha": "x"}
    )
    cliente.post("/auth/login", json={"email": "OutraSenhaColada123", "senha": "x"})

    texto = caplog.text
    assert "minhasenhasecreta" not in texto
    assert "OutraSenhaColada123" not in texto
    assert "m***@escola.com" in texto


@pytest.mark.parametrize(
    "email, esperado",
    [
        ("ana@escola.com", "a***@escola.com"),
        ("senha-colada", "***"),
        ("", "***"),
        ("@escola.com", "***@escola.com"),
    ],
)
def test_mascarar_email(email, esperado):
    assert api._mascarar_email(email) == esperado


# --- GET /conta/sessao e POST /conta/sair (exigem X-API-Key) --------------------
#
# Fora de /auth de proposito: TUDO sob /auth e' a sub-aplicacao montada sem a
# chave (ver api.py). Estas duas so' o servidor do app-cupcam chama.
#
# Sessao invalida e' 200 com {"usuario": null}, NUNCA 401: 401 aqui e' so' da
# X-API-Key. Se os dois casos dessem 401, uma chave errada na Vercel faria o
# app achar que a sessao de todo mundo caiu e deslogar a escola inteira.

CHAVE = {"X-API-Key": "chave-de-teste"}


def _sessao_de(email, papel="professor"):
    usuario_id = gestao_usuarios.criar_usuario(email, "senha1", papel)
    token = gestao_usuarios.gerar_token_de_login(usuario_id)
    return usuario_id, gestao_usuarios.trocar_token_por_sessao(token)["sessao"]


def test_conta_sessao_valida_devolve_o_usuario(cliente):
    usuario_id, sessao = _sessao_de("prof@escola.com")
    resposta = cliente.get("/conta/sessao", headers={**CHAVE, "X-Sessao": sessao})
    assert resposta.status_code == 200
    assert resposta.json() == {
        "usuario": {
            "id": usuario_id,
            "email": "prof@escola.com",
            "papel": "professor",
            "nome": "",
        }
    }


def test_conta_sessao_sem_chave_401_mesmo_com_sessao_valida(cliente):
    _, sessao = _sessao_de("prof@escola.com")
    resposta = cliente.get("/conta/sessao", headers={"X-Sessao": sessao})
    assert resposta.status_code == 401


def test_conta_sessao_invalida_devolve_usuario_null(cliente):
    resposta = cliente.get("/conta/sessao", headers={**CHAVE, "X-Sessao": "inventada"})
    assert resposta.status_code == 200
    assert resposta.json() == {"usuario": None}


def test_conta_sessao_ausente_devolve_usuario_null(cliente):
    resposta = cliente.get("/conta/sessao", headers=CHAVE)
    assert resposta.status_code == 200
    assert resposta.json() == {"usuario": None}


def test_conta_sessao_expirada_devolve_usuario_null(cliente):
    _, sessao = _sessao_de("prof@escola.com")
    passado = datetime.now() - timedelta(days=gestao_usuarios.DIAS_DE_VIDA_DA_SESSAO + 1)
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE sessoes_login SET criado_em = ? WHERE token = ?",
            (
                passado.isoformat(timespec="seconds"),
                hashlib.sha256(sessao.encode("utf-8")).hexdigest(),
            ),
        )
    resposta = cliente.get("/conta/sessao", headers={**CHAVE, "X-Sessao": sessao})
    assert resposta.status_code == 200
    assert resposta.json() == {"usuario": None}


def test_conta_sessao_de_usuario_inativo_devolve_usuario_null(cliente):
    usuario_id, sessao = _sessao_de("prof@escola.com")
    with banco.get_connection() as conn:
        conn.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (usuario_id,))
    resposta = cliente.get("/conta/sessao", headers={**CHAVE, "X-Sessao": sessao})
    assert resposta.status_code == 200
    assert resposta.json() == {"usuario": None}


def test_conta_sair_encerra_a_sessao(cliente):
    _, sessao = _sessao_de("prof@escola.com")
    resposta = cliente.post("/conta/sair", headers={**CHAVE, "X-Sessao": sessao})
    assert resposta.status_code == 204
    assert gestao_usuarios.usuario_da_sessao(sessao) is None


def test_conta_sair_e_idempotente(cliente):
    _, sessao = _sessao_de("prof@escola.com")
    for _ in range(2):
        resposta = cliente.post("/conta/sair", headers={**CHAVE, "X-Sessao": sessao})
        assert resposta.status_code == 204
    resposta = cliente.post("/conta/sair", headers=CHAVE)
    assert resposta.status_code == 204


def test_conta_sair_sem_chave_401_e_nao_encerra(cliente):
    _, sessao = _sessao_de("prof@escola.com")
    resposta = cliente.post("/conta/sair", headers={"X-Sessao": sessao})
    assert resposta.status_code == 401
    assert gestao_usuarios.usuario_da_sessao(sessao) is not None


# --- CORS -----------------------------------------------------------------------


def _cliente_com_cors_do_ambiente():
    """App minima com o CORS configurado do jeito que api.py configura.

    O `api.app` le CUPCAM_ORIGENS_PERMITIDAS no IMPORT, entao trocar a variavel
    depois nao muda nada nele. Recarregar o modulo inteiro (importlib.reload)
    trocaria o `app` de todos os outros testes no meio da suite. Aqui a app de
    teste recebe o MESMO _configurar_cors e a MESMA sub-aplicacao /auth reais.
    """
    app_de_teste = FastAPI()
    api._configurar_cors(app_de_teste, api._origens_permitidas())
    app_de_teste.mount("/auth", api.app_auth)
    return TestClient(app_de_teste)


def test_preflight_do_login_aceita_a_origem_permitida_e_o_header_x_sessao(
    banco_temporario, monkeypatch
):
    """O login.html (site Strix) chama /auth/* direto do navegador, entao o
    preflight precisa passar — e o X-Sessao do criar-usuario tem que estar na
    lista de headers, senao o navegador barra antes de a requisicao sair."""
    origem = "https://strix.exemplo.test"
    monkeypatch.setenv("CUPCAM_ORIGENS_PERMITIDAS", "https://outro.test, " + origem)
    cliente = _cliente_com_cors_do_ambiente()

    resposta = cliente.options(
        "/auth/login",
        headers={
            "Origin": origem,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type, x-sessao",
        },
    )
    assert resposta.status_code == 200
    assert resposta.headers["access-control-allow-origin"] == origem
    assert "x-sessao" in resposta.headers["access-control-allow-headers"].lower()


def test_preflight_recusa_origem_fora_da_lista(banco_temporario, monkeypatch):
    monkeypatch.setenv("CUPCAM_ORIGENS_PERMITIDAS", "https://strix.exemplo.test")
    cliente = _cliente_com_cors_do_ambiente()

    resposta = cliente.options(
        "/auth/login",
        headers={
            "Origin": "https://malicioso.test",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert resposta.status_code == 400


def test_app_real_tem_x_sessao_nos_headers_do_cors():
    """Garante que o api.app de verdade (nao so' a app de teste) usa o helper."""
    cors = [m for m in api.app.user_middleware if m.cls is CORSMiddleware]
    assert len(cors) == 1
    assert "X-Sessao" in cors[0].kwargs["allow_headers"]


# --- POST /conta/entrar: login feito pelo servidor do app (29/09/2026) --------
#
# A tela "servidores ligando" faz o login do lado do app. Todo professor
# chegaria com o IP da Vercel; o app informa o IP real, e a rota so' aceita
# isso porque exige a X-API-Key.

_CHAVE = {"X-API-Key": "chave-de-teste"}


def _entrar(cliente, senha, ip, headers=_CHAVE):
    return cliente.post(
        "/conta/entrar",
        headers=headers,
        json={"email": "prof@escola.com", "senha": senha, "ip": ip},
    )


def test_entrar_pelo_app_devolve_token_que_vira_sessao(cliente):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-certa", "professor")

    resposta = _entrar(cliente, "senha-certa", "200.1.2.3")

    assert resposta.status_code == 201
    troca = cliente.post("/auth/trocar-token", json={"token": resposta.json()["token"]})
    assert troca.status_code == 200


def test_entrar_pelo_app_exige_a_chave(cliente):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-certa", "professor")

    assert _entrar(cliente, "senha-certa", "200.1.2.3", headers={}).status_code == 401


def test_entrar_pelo_app_senha_errada_401(cliente):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-certa", "professor")

    assert _entrar(cliente, "errada", "200.1.2.3").status_code == 401


def test_entrar_pelo_app_limita_por_ip_do_professor_nao_do_servidor(cliente):
    # Contas diferentes pra nao cair no limite POR CONTA (10/15 min).
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-certa", "professor")
    for _ in range(5):
        cliente.post(
            "/conta/entrar",
            headers=_CHAVE,
            json={"email": "outro@escola.com", "senha": "x", "ip": "200.1.2.3"},
        )

    # O IP que errou 5 vezes esta' bloqueado...
    assert _entrar(cliente, "senha-certa", "200.1.2.3").status_code == 429
    # ...e outro professor, pelo MESMO servidor do app, entra normalmente.
    assert _entrar(cliente, "senha-certa", "189.9.9.9").status_code == 201


def test_entrar_pelo_app_sem_ip_valido_divide_um_balde_so(cliente):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-certa", "professor")
    for ip in ["", "lixo", "999.1.1.1", "nao-e-ip", "x"]:
        cliente.post(
            "/conta/entrar",
            headers=_CHAVE,
            json={"email": "outro@escola.com", "senha": "x", "ip": ip},
        )

    assert _entrar(cliente, "senha-certa", "tambem-lixo").status_code == 429


# --- subprojeto A: links de convite e nova senha (/conta, sem sessao) --------

from cupcam.gestao import convites  # noqa: E402

CHAVE_DO_APP = {"X-API-Key": "chave-de-teste"}
IP = "203.0.113.7"


def _admin():
    return gestao_usuarios.criar_usuario("admin@escola.com", "senha1", "admin")


def test_criar_usuario_foi_removida(cliente):
    resposta = cliente.post(
        "/auth/criar-usuario", json={"email": "x@escola.com", "senha": "senha1", "papel": "professor"}
    )
    assert resposta.status_code in (404, 405)


def test_rotas_de_link_exigem_a_chave(cliente):
    gerado = convites.gerar_convite("ana@escola.com", "professor", _admin())
    corpo = {"token": gerado["token"], "ip": IP}
    assert cliente.post("/conta/link", json=corpo).status_code == 401
    assert cliente.post(
        "/conta/aceitar-convite", json={**corpo, "nome": "Ana", "senha": "senha-nova"}
    ).status_code == 401
    assert cliente.post(
        "/conta/definir-nova-senha", json={**corpo, "senha": "senha-nova"}
    ).status_code == 401
    # Nada foi gasto: o convite continua valendo.
    assert convites.ler_link(gerado["token"])["tipo"] == "convite"


def test_ler_link_com_chave_e_sem_sessao(cliente):
    gerado = convites.gerar_convite("ana@escola.com", "professor", _admin())
    resposta = cliente.post(
        "/conta/link", json={"token": gerado["token"], "ip": IP}, headers=CHAVE_DO_APP
    )
    assert resposta.status_code == 200
    assert resposta.json() == {"tipo": "convite", "email": "ana@escola.com"}


def test_link_invalido_e_404_com_mensagem_unica(cliente):
    _admin()
    resposta = cliente.post(
        "/conta/link", json={"token": "nao-existe", "ip": IP}, headers=CHAVE_DO_APP
    )
    assert resposta.status_code == 404
    assert resposta.json() == {"detail": "link invalido."}


def test_aceitar_convite_devolve_token_de_login_que_troca_por_sessao(cliente):
    gerado = convites.gerar_convite("ana@escola.com", "professor", _admin())
    resposta = cliente.post(
        "/conta/aceitar-convite",
        json={"token": gerado["token"], "nome": "Ana Prado", "senha": "senha-nova", "ip": IP},
        headers=CHAVE_DO_APP,
    )
    assert resposta.status_code == 201
    troca = cliente.post("/auth/trocar-token", json={"token": resposta.json()["token"]})
    assert troca.status_code == 200
    assert troca.json()["usuario"]["nome"] == "Ana Prado"


def test_aceitar_convite_valida_e_trata_link_invalido(cliente):
    gerado = convites.gerar_convite("ana@escola.com", "professor", _admin())
    curta = cliente.post(
        "/conta/aceitar-convite",
        json={"token": gerado["token"], "nome": "Ana", "senha": "123", "ip": IP},
        headers=CHAVE_DO_APP,
    )
    assert curta.status_code == 422
    invalido = cliente.post(
        "/conta/aceitar-convite",
        json={"token": "x", "nome": "Ana", "senha": "senha-nova", "ip": IP},
        headers=CHAVE_DO_APP,
    )
    assert invalido.status_code == 404


def test_aceitar_convite_de_email_que_ganhou_conta_e_409(cliente):
    admin = _admin()
    gerado = convites.gerar_convite("ana@escola.com", "professor", admin)
    gestao_usuarios.criar_usuario("ana@escola.com", "outra1", "professor")
    resposta = cliente.post(
        "/conta/aceitar-convite",
        json={"token": gerado["token"], "nome": "Ana", "senha": "senha-nova", "ip": IP},
        headers=CHAVE_DO_APP,
    )
    assert resposta.status_code == 409


def test_definir_nova_senha_pela_rota(cliente):
    admin = _admin()
    prof = gestao_usuarios.criar_usuario("prof@escola.com", "senha-velha", "professor")
    link = convites.gerar_link_nova_senha(prof, admin)
    resposta = cliente.post(
        "/conta/definir-nova-senha",
        json={"token": link["token"], "senha": "senha-nova", "ip": IP},
        headers=CHAVE_DO_APP,
    )
    assert resposta.status_code == 200
    assert "token" in resposta.json()
    assert gestao_usuarios.autenticar("prof@escola.com", "senha-nova")["id"] == prof


def test_varrer_links_e_barrado_pelo_limite_do_ip_informado(cliente):
    _admin()
    corpo = {"token": "chute", "ip": IP}
    for _ in range(gestao_usuarios.LIMITE_DE_TENTATIVAS):
        assert cliente.post("/conta/link", json=corpo, headers=CHAVE_DO_APP).status_code == 404
    assert cliente.post("/conta/link", json=corpo, headers=CHAVE_DO_APP).status_code == 429
    # Outro navegador (outro IP) nao paga pelo primeiro: o balde e' por IP real,
    # nao pelo IP da Vercel que todas as chamadas do app compartilham.
    outro = {"token": "chute", "ip": "198.51.100.9"}
    assert cliente.post("/conta/link", json=outro, headers=CHAVE_DO_APP).status_code == 404


def test_ip_ilegivel_cai_no_balde_comum(cliente):
    _admin()
    for ip in ["", "nao-e-ip", "999.1.1.1", "", "lixo"]:
        assert cliente.post(
            "/conta/link", json={"token": "chute", "ip": ip}, headers=CHAVE_DO_APP
        ).status_code == 404
    assert cliente.post(
        "/conta/link", json={"token": "chute", "ip": "tambem-lixo"}, headers=CHAVE_DO_APP
    ).status_code == 429
