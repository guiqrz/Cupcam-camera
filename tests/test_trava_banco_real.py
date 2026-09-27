"""A suite nunca toca no cupcam.db real do notebook (27/09/2026).

Ver `nunca_o_banco_real_do_notebook` em conftest.py: teste que precisa de banco
pede `banco_temporario`; quem esquece quebra aqui, em vez de sujar o banco que
a camera sobe pra nuvem no fim da aula.
"""

import sqlite3

import pytest

import cupcam.config as config
import cupcam.persistencia.banco as banco


def test_sem_banco_temporario_o_banco_real_e_inalcancavel():
    assert banco.DB_PATH != config.DB_PATH
    with pytest.raises(sqlite3.OperationalError):
        with banco.get_connection() as conn:
            conn.execute("SELECT 1")


def test_com_banco_temporario_funciona(banco_temporario):
    with banco.get_connection() as conn:
        assert conn.execute("SELECT 1").fetchone()[0] == 1
