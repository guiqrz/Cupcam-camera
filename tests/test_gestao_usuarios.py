"""Testes de cupcam/gestao/usuarios.py — contas, hash, tokens, sessao, rate limit."""

import cupcam.persistencia.banco as banco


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
