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


# --- Duas subidas ao mesmo tempo (fim da aula + transcricao) -----------------
#
# A subida abre transacao explicita no Turso (BEGIN). O fim da aula e o
# processo da transcricao sobem a MESMA sessao com segundos de diferenca, e o
# segundo a chegar leva SQLITE_BUSY na hora — visto em 28/09/2026 na sessao 64.
# Esperar e tentar de novo resolve: a outra transacao termina em segundos.

_ERRO_OCUPADO = "{'message': 'SQLite error: database is locked', 'code': 'SQLITE_BUSY'}"


def _nuvem_configurada(monkeypatch):
    monkeypatch.setattr(banco, "TURSO_URL", "libsql://banco-falso")
    monkeypatch.setattr(sincronizacao, "_abrir_nuvem", lambda: sqlite3.connect(":memory:"))
    esperas = []
    monkeypatch.setattr(sincronizacao.time, "sleep", esperas.append)
    return esperas


def test_subir_tenta_de_novo_quando_a_nuvem_esta_ocupada(monkeypatch, banco_temporario):
    esperas = _nuvem_configurada(monkeypatch)
    chamadas = []

    def subir_ocupado_uma_vez(conn_local, conn_nuvem, sessao_ids):
        chamadas.append(sessao_ids)
        if len(chamadas) == 1:
            raise sincronizacao.ErroDeSincronizacao(_ERRO_OCUPADO)
        return {"sessoes": 1}

    monkeypatch.setattr(sincronizacao, "subir", subir_ocupado_uma_vez)

    assert sincronizacao.subir_sem_falhar([64]) == {"sessoes": 1}
    assert chamadas == [[64], [64]]
    assert len(esperas) == 1


def test_subir_desiste_depois_de_3_tentativas_ocupadas(monkeypatch, banco_temporario):
    esperas = _nuvem_configurada(monkeypatch)
    chamadas = []

    def sempre_ocupado(conn_local, conn_nuvem, sessao_ids):
        chamadas.append(sessao_ids)
        raise sincronizacao.ErroDeSincronizacao(_ERRO_OCUPADO)

    monkeypatch.setattr(sincronizacao, "subir", sempre_ocupado)

    assert sincronizacao.subir_sem_falhar([64]) is None
    assert len(chamadas) == 3
    assert len(esperas) == 2


def test_subir_nao_repete_erro_que_nao_e_de_ocupado(monkeypatch, banco_temporario):
    esperas = _nuvem_configurada(monkeypatch)
    chamadas = []

    def falha_de_verdade(conn_local, conn_nuvem, sessao_ids):
        chamadas.append(sessao_ids)
        raise sincronizacao.ErroDeSincronizacao("FOREIGN KEY constraint failed")

    monkeypatch.setattr(sincronizacao, "subir", falha_de_verdade)

    assert sincronizacao.subir_sem_falhar([64]) is None
    assert len(chamadas) == 1
    assert esperas == []
