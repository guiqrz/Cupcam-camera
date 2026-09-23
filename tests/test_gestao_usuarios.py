"""Testes de cupcam/gestao/usuarios.py — contas, hash, tokens, sessao, rate limit."""

from datetime import datetime, timedelta

import pytest

import cupcam.persistencia.banco as banco
from cupcam.gestao import usuarios as gestao_usuarios


def test_schema_cria_tabelas_de_usuarios(banco_temporario):
    with banco.get_connection() as conn:
        tabelas = {
            linha["name"]
            for linha in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    assert "usuarios" in tabelas
    assert "tokens_login" in tabelas
    assert "sessoes_login" in tabelas
    assert "tentativas_login_falhas" in tabelas


def test_criar_usuario_e_autenticar(banco_temporario):
    usuario_id = gestao_usuarios.criar_usuario(
        "prof@escola.com", "senha-forte-123", "professor"
    )
    assert usuario_id > 0

    resultado = gestao_usuarios.autenticar("prof@escola.com", "senha-forte-123")
    assert resultado["id"] == usuario_id
    assert resultado["email"] == "prof@escola.com"
    assert resultado["papel"] == "professor"


def test_autenticar_senha_errada_recusa(banco_temporario):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-certa", "professor")
    with pytest.raises(gestao_usuarios.CredenciaisInvalidasError):
        gestao_usuarios.autenticar("prof@escola.com", "senha-errada")


def test_autenticar_email_inexistente_recusa(banco_temporario):
    with pytest.raises(gestao_usuarios.CredenciaisInvalidasError):
        gestao_usuarios.autenticar("ninguem@escola.com", "qualquer")


def test_email_duplicado_recusa(banco_temporario):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    with pytest.raises(gestao_usuarios.EmailDuplicadoError):
        gestao_usuarios.criar_usuario("prof@escola.com", "senha2", "coordenacao")


def test_papel_invalido_recusa(banco_temporario):
    with pytest.raises(gestao_usuarios.PapelInvalidoError):
        gestao_usuarios.criar_usuario("x@escola.com", "senha1", "diretor")


def test_aluno_nasce_bloqueado(banco_temporario):
    usuario_id = gestao_usuarios.criar_usuario("aluno@escola.com", "senha1", "aluno")
    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT ativo FROM usuarios WHERE id = ?", (usuario_id,)
        ).fetchone()
    assert linha["ativo"] == 0


def test_autenticar_conta_bloqueada_recusa(banco_temporario):
    gestao_usuarios.criar_usuario("aluno@escola.com", "senha1", "aluno")
    with pytest.raises(gestao_usuarios.CredenciaisInvalidasError):
        gestao_usuarios.autenticar("aluno@escola.com", "senha1")


def test_gerar_e_trocar_token(banco_temporario):
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)

    resultado = gestao_usuarios.trocar_token_por_sessao(token)
    assert resultado["usuario"]["id"] == usuario_id
    assert resultado["usuario"]["papel"] == "professor"
    assert len(resultado["sessao"]) > 20


def test_trocar_token_usado_2x_falha_na_segunda(banco_temporario):
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)

    gestao_usuarios.trocar_token_por_sessao(token)
    with pytest.raises(gestao_usuarios.TokenInvalidoError):
        gestao_usuarios.trocar_token_por_sessao(token)


def test_trocar_token_inexistente_falha(banco_temporario):
    with pytest.raises(gestao_usuarios.TokenInvalidoError):
        gestao_usuarios.trocar_token_por_sessao("token-que-nao-existe")


def test_trocar_token_expirado_falha(banco_temporario, monkeypatch):
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)

    # Reescreve criado_em pra 61s atras -- expira sem precisar de sleep real.
    passado = datetime.now() - timedelta(seconds=61)
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE tokens_login SET criado_em = ? WHERE token = ?",
            (passado.isoformat(timespec="seconds"), token),
        )

    with pytest.raises(gestao_usuarios.TokenInvalidoError):
        gestao_usuarios.trocar_token_por_sessao(token)


def test_usuario_da_sessao_valida(banco_temporario):
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)
    resultado = gestao_usuarios.trocar_token_por_sessao(token)

    usuario = gestao_usuarios.usuario_da_sessao(resultado["sessao"])
    assert usuario["id"] == usuario_id


def test_usuario_da_sessao_invalida_devolve_none(banco_temporario):
    assert gestao_usuarios.usuario_da_sessao("sessao-que-nao-existe") is None


def test_excedeu_limite_falso_com_poucas_tentativas(banco_temporario):
    for _ in range(4):
        gestao_usuarios.registrar_tentativa_falha("10.0.0.1")
    assert gestao_usuarios.excedeu_limite_de_tentativas("10.0.0.1") is False


def test_excedeu_limite_verdadeiro_com_5_tentativas(banco_temporario):
    for _ in range(5):
        gestao_usuarios.registrar_tentativa_falha("10.0.0.1")
    assert gestao_usuarios.excedeu_limite_de_tentativas("10.0.0.1") is True


def test_limite_e_por_ip_nao_global(banco_temporario):
    for _ in range(5):
        gestao_usuarios.registrar_tentativa_falha("10.0.0.1")
    assert gestao_usuarios.excedeu_limite_de_tentativas("10.0.0.2") is False


def test_tentativa_fora_da_janela_nao_conta(banco_temporario):
    passado = datetime.now() - timedelta(minutes=6)
    with banco.get_connection() as conn:
        for _ in range(5):
            conn.execute(
                "INSERT INTO tentativas_login_falhas (ip, ocorrido_em) VALUES (?, ?)",
                ("10.0.0.1", passado.isoformat(timespec="seconds")),
            )
    assert gestao_usuarios.excedeu_limite_de_tentativas("10.0.0.1") is False
