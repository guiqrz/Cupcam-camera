"""Persistencia do roteiro da aula (01/10/2026)."""

import pytest

import cupcam.gestao.turmas as gestao_turmas
import cupcam.persistencia.banco as banco
from cupcam.persistencia.sincronizacao.tabelas import TABELAS_SO_DA_NUVEM
from cupcam.planejamento import planos, roteiros

_CAMPOS = {"objetivos": ["x"], "metodologia": [{"etapa": "A", "minutos": 10, "descricao": "d"}]}
_CONTEUDO = {"abertura": "Oi", "blocos": [], "fechamento": ""}


@pytest.fixture
def plano_id(banco_temporario):
    turma_id = gestao_turmas.cadastrar_turma("1A", "sala_1A")
    return planos.criar_plano(turma_id, "Tema", _CAMPOS)["id"]


def test_salva_e_busca(plano_id):
    roteiros.salvar_roteiro(plano_id, _CONTEUDO, "gemini-x")
    lido = roteiros.buscar_roteiro(plano_id)
    assert lido["conteudo"] == _CONTEUDO and lido["modelo"] == "gemini-x" and lido["gerado_em"]


def test_salvar_duas_vezes_fica_uma_linha(plano_id):
    roteiros.salvar_roteiro(plano_id, _CONTEUDO, "a")
    roteiros.salvar_roteiro(plano_id, {**_CONTEUDO, "abertura": "Novo"}, "b")
    with banco.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM roteiros_de_aula").fetchone()[0] == 1
    assert roteiros.buscar_roteiro(plano_id)["conteudo"]["abertura"] == "Novo"


def test_buscar_sem_roteiro_devolve_none(plano_id):
    assert roteiros.buscar_roteiro(plano_id) is None


def test_plano_diz_quando_o_roteiro_foi_gerado(plano_id):
    assert planos.buscar_plano(plano_id)["roteiro_gerado_em"] is None
    roteiros.salvar_roteiro(plano_id, _CONTEUDO, "a")
    assert planos.buscar_plano(plano_id)["roteiro_gerado_em"] is not None


def test_tabela_so_da_nuvem():
    assert "roteiros_de_aula" in TABELAS_SO_DA_NUVEM


def test_migracao_e_a_ultima_e_idempotente(banco_temporario):
    assert banco._MIGRACOES[25] is banco._migrar_roteiros_de_aula
    with banco.get_connection() as conn:
        conn.execute("DROP TABLE roteiros_de_aula")
        banco._migrar_roteiros_de_aula(conn)
        banco._migrar_roteiros_de_aula(conn)
        assert conn.execute("SELECT COUNT(*) FROM roteiros_de_aula").fetchone()[0] == 0
