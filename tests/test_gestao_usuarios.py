"""Testes de cupcam/gestao/usuarios.py — contas, hash, tokens, sessao, rate limit."""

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
