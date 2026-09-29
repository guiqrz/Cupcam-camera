"""Testes de banco.conexao_compartilhada (uma conexao por requisicao da API).

Rodam no SQLite temporario: o comportamento de abrir/dividir/fechar e' o mesmo
pro Turso, que so' muda o que acontece DENTRO da conexao.
"""

import sqlite3

import pytest

from cupcam.persistencia import banco


@pytest.fixture
def tabela(banco_temporario):
    with banco.get_connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS teste_compartilhada (valor TEXT)")


def _valores():
    with banco.get_connection() as conn:
        return [linha["valor"] for linha in conn.execute("SELECT valor FROM teste_compartilhada")]


def test_dentro_do_bloco_todos_usam_a_mesma_conexao(tabela):
    with banco.conexao_compartilhada():
        with banco.get_connection() as primeira:
            pass
        with banco.get_connection() as segunda:
            pass

    assert primeira is segunda


def test_fora_do_bloco_cada_uso_abre_a_sua(tabela):
    with banco.get_connection() as primeira:
        pass
    with banco.get_connection() as segunda:
        pass

    assert primeira is not segunda


def test_a_conexao_so_fecha_no_fim_do_bloco(tabela):
    with banco.conexao_compartilhada():
        with banco.get_connection() as conn:
            pass
        # Ainda aberta: o bloco interno nao fecha a conexao dividida.
        conn.execute("SELECT 1")

    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


def test_escrita_e_gravada_quando_o_bloco_interno_termina(tabela):
    """O carimbo de abertura da chamada e' uma escrita dentro de uma rota GET:
    ele tem que valer mesmo que a rota quebre DEPOIS."""
    with pytest.raises(RuntimeError):
        with banco.conexao_compartilhada():
            with banco.get_connection() as conn:
                conn.execute("INSERT INTO teste_compartilhada VALUES ('carimbo')")
            raise RuntimeError("a rota quebrou depois do carimbo (simulado)")

    assert _valores() == ["carimbo"]


def test_erro_no_bloco_interno_desfaz_so_a_escrita_dele(tabela):
    with banco.conexao_compartilhada():
        with banco.get_connection() as conn:
            conn.execute("INSERT INTO teste_compartilhada VALUES ('fica')")
        with pytest.raises(ValueError):
            with banco.get_connection() as conn:
                conn.execute("INSERT INTO teste_compartilhada VALUES ('some')")
                raise ValueError("falhou no meio (simulado)")
        with banco.get_connection() as conn:
            conn.execute("INSERT INTO teste_compartilhada VALUES ('depois')")

    assert sorted(_valores()) == ["depois", "fica"]


def test_bloco_aninhado_reaproveita_a_conexao_de_fora(tabela):
    with banco.conexao_compartilhada():
        with banco.get_connection() as de_fora:
            pass
        with banco.conexao_compartilhada():
            with banco.get_connection() as de_dentro:
                pass
        # O bloco aninhado terminou e NAO fechou a conexao do de fora.
        de_fora.execute("SELECT 1")

    assert de_fora is de_dentro


def test_bloco_sem_consulta_nao_abre_conexao(tabela, monkeypatch):
    aberturas = []
    original = banco._conexao_nova

    def contar():
        aberturas.append(1)
        return original()

    monkeypatch.setattr(banco, "_conexao_nova", contar)
    with banco.conexao_compartilhada():
        pass

    assert aberturas == []
