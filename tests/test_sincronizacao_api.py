import logging
import sqlite3

import pytest

import cupcam.persistencia.sincronizacao as sincronizacao
from apoio_sincronizacao import banco_completo, popular_cadastro, popular_sessao
from cupcam.persistencia import banco


@pytest.fixture
def nuvem_falsa(monkeypatch, banco_temporario):
    """Nuvem 'configurada' apontando pra um SQLite em memoria.

    A trava do conftest zera TURSO_URL; aqui o teste liga de proposito, como o
    proprio conftest orienta.
    """
    conn = banco_completo()
    popular_cadastro(conn)

    class SemFechar:
        """A API fecha a conexao no fim; o teste ainda precisa ler dela."""

        def __getattr__(self, nome):
            return getattr(conn, nome)

        def close(self):
            pass

    monkeypatch.setattr(banco, "TURSO_URL", "libsql://banco-falso")
    monkeypatch.setattr(sincronizacao, "_abrir_nuvem", lambda: SemFechar())
    yield conn
    conn.close()


def test_descer_sem_nuvem_devolve_none():
    assert sincronizacao.descer_sem_falhar() is None


def test_descer_traz_o_cadastro_pro_arquivo_local(nuvem_falsa, banco_temporario):
    assert sincronizacao.descer_sem_falhar() is True

    local = sqlite3.connect(banco_temporario)
    assert local.execute("SELECT nome FROM alunos WHERE ra = 'RA1'").fetchone()[0] == "Ana"
    local.close()


def test_descer_com_rede_caida_devolve_false(monkeypatch, banco_temporario, caplog):
    monkeypatch.setattr(banco, "TURSO_URL", "libsql://banco-falso")

    def sem_rede():
        raise OSError("sem rede")

    monkeypatch.setattr(sincronizacao, "_abrir_nuvem", sem_rede)

    with caplog.at_level(logging.WARNING):
        assert sincronizacao.descer_sem_falhar() is False
    assert "copia do notebook" in caplog.text


def test_subir_sem_nuvem_avisa_e_devolve_none(caplog):
    with caplog.at_level(logging.WARNING):
        assert sincronizacao.subir_sem_falhar([1]) is None
    assert "SO' NO ARQUIVO LOCAL" in caplog.text


def test_subir_leva_a_sessao_pra_nuvem(nuvem_falsa, banco_temporario):
    local = sqlite3.connect(banco_temporario)
    local.execute("PRAGMA foreign_keys = ON")
    popular_cadastro(local)
    popular_sessao(local, 1)
    local.close()

    enviadas = sincronizacao.subir_sem_falhar([1])

    assert enviadas["sessoes"] == 1
    assert nuvem_falsa.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 1


def test_subir_com_erro_devolve_none(monkeypatch, banco_temporario):
    monkeypatch.setattr(banco, "TURSO_URL", "libsql://banco-falso")

    def sem_rede():
        raise OSError("sem rede")

    monkeypatch.setattr(sincronizacao, "_abrir_nuvem", sem_rede)

    assert sincronizacao.subir_sem_falhar([1]) is None


def test_o_caminho_que_apagava_a_nuvem_nao_existe_mais():
    assert not hasattr(sincronizacao, "sincronizar")
    assert not hasattr(sincronizacao, "sincronizar_sem_falhar")
