"""Regra de quem pode o que na aba Equipe (subprojeto A, 27/09/2026).

Funcao pura: sem banco. A tabela da spec (secao 4) vira um caso por linha.
"""

import pytest

from cupcam.gestao import equipe

ADMIN = {"id": 1, "papel": "admin", "ativo": True}
OUTRO_ADMIN = {"id": 2, "papel": "admin", "ativo": True}
COORD = {"id": 3, "papel": "coordenacao", "ativo": True}
OUTRA_COORD = {"id": 4, "papel": "coordenacao", "ativo": True}
PROF = {"id": 5, "papel": "professor", "ativo": True}


def test_quem_ve_a_equipe():
    assert equipe.pode_ver_equipe("admin")
    assert equipe.pode_ver_equipe("coordenacao")
    assert not equipe.pode_ver_equipe("professor")
    assert not equipe.pode_ver_equipe("aluno")


@pytest.mark.parametrize(
    "ator, convidado, esperado",
    [
        ("admin", "admin", True),
        ("admin", "coordenacao", True),
        ("admin", "professor", True),
        ("coordenacao", "admin", False),
        ("coordenacao", "coordenacao", True),
        ("coordenacao", "professor", True),
        ("professor", "professor", False),
        ("admin", "aluno", False),
        ("admin", None, False),
    ],
)
def test_pode_convidar(ator, convidado, esperado):
    assert equipe.pode_convidar(ator, convidado) is esperado


def test_papeis_que_pode_convidar():
    assert equipe.papeis_que_pode_convidar("admin") == ("admin", "coordenacao", "professor")
    assert equipe.papeis_que_pode_convidar("coordenacao") == ("coordenacao", "professor")
    assert equipe.papeis_que_pode_convidar("professor") == ()


@pytest.mark.parametrize("acao", ["nova_senha", "desativar", "reativar"])
def test_ninguem_age_sobre_si_mesmo(acao):
    assert not equipe.pode_gerenciar_pessoa(ADMIN, ADMIN, acao, admins_ativos=2)
    assert not equipe.pode_gerenciar_pessoa(COORD, COORD, acao, admins_ativos=1)


@pytest.mark.parametrize("acao", ["nova_senha", "desativar", "reativar"])
def test_coordenacao_nunca_age_sobre_admin(acao):
    assert not equipe.pode_gerenciar_pessoa(COORD, ADMIN, acao, admins_ativos=2)


@pytest.mark.parametrize("acao", ["nova_senha", "desativar", "reativar"])
def test_coordenacao_age_sobre_professor_e_coordenacao(acao):
    assert equipe.pode_gerenciar_pessoa(COORD, PROF, acao, admins_ativos=1)
    assert equipe.pode_gerenciar_pessoa(COORD, OUTRA_COORD, acao, admins_ativos=1)


@pytest.mark.parametrize("acao", ["nova_senha", "desativar", "reativar"])
def test_admin_age_sobre_qualquer_outro(acao):
    for alvo in (OUTRO_ADMIN, COORD, PROF):
        assert equipe.pode_gerenciar_pessoa(ADMIN, alvo, acao, admins_ativos=2)


@pytest.mark.parametrize("acao", ["nova_senha", "desativar", "reativar"])
def test_professor_nao_age_sobre_ninguem(acao):
    assert not equipe.pode_gerenciar_pessoa(PROF, COORD, acao, admins_ativos=1)


def test_ultimo_admin_ativo_nao_pode_ser_desativado():
    assert not equipe.pode_gerenciar_pessoa(ADMIN, OUTRO_ADMIN, "desativar", admins_ativos=1)
    # Link de nova senha pro ultimo admin continua permitido.
    assert equipe.pode_gerenciar_pessoa(ADMIN, OUTRO_ADMIN, "nova_senha", admins_ativos=1)


def test_acao_desconhecida_e_recusada():
    assert not equipe.pode_gerenciar_pessoa(ADMIN, PROF, "apagar", admins_ativos=2)
