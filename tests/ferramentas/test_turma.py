"""Testes da ferramenta que cria turma + primeira aula (Cup AI).

Duas escritas, uma confirmacao: `turmas` guarda so' nome e sala; dia, horario
e materia vivem em `aulas`, e o sistema so' detecta a turma cruzando SALA +
HORARIO. Por isso o teste mais importante daqui e' o rollback: se a aula falha
(conflito de horario), a turma que ja' foi inserida precisa sumir junto — senao
sobra uma turma fantasma sem grade.
"""

from cupcam.gestao import turmas
from cupcam.ia.ferramentas import consulta, turma
from cupcam.persistencia.banco import get_connection


def test_sem_confirmacao_nao_cria_nada(banco):
    resposta = turma._criar_turma({
        "nome": "3A", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    assert resposta["precisa_confirmacao"] is True
    assert consulta._listar_turmas({})["turmas"] == []


def test_cria_turma_e_a_primeira_aula_juntas(banco):
    resposta = turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    assert resposta["ok"] is True
    assert consulta._listar_turmas({})["turmas"][0]["nome"] == "3A"
    assert consulta._ver_grade({"turma": "3A"})["aulas"][0]["hora_inicio"] == "07:30"


def test_materia_inexistente_cria_a_aula_sem_materia_e_avisa(banco):
    """materia_id e' opcional no schema. Criar a materia sozinho duplicaria
    "Matematica" e "matematica" no banco."""
    resposta = turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
        "materia": "Matemática",
    })

    assert resposta["ok"] is True
    assert consulta._ver_grade({"turma": "3A"})["aulas"][0]["materia"] is None
    assert "Matemática" in resposta["aviso"]


def test_materia_existente_e_vinculada(banco):
    with get_connection() as conn:
        conn.execute("INSERT INTO materias (nome) VALUES ('Matemática')")

    turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
        "materia": "matematica",
    })

    assert consulta._ver_grade({"turma": "3A"})["aulas"][0]["materia"] == "Matemática"


def test_conflito_de_horario_na_mesma_sala_recusa_e_nao_deixa_turma_orfa(banco):
    """A turma ja' foi inserida quando a aula falha — o rollback e' explicito,
    senao sobraria uma turma sem grade que a camera nunca detecta."""
    turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    resposta = turma._criar_turma({
        "confirmado": True, "nome": "3B", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "08:00", "hora_fim": "08:50",
    })

    assert resposta["ok"] is False
    assert [t["nome"] for t in consulta._listar_turmas({})["turmas"]] == ["3A"]


def test_turma_com_nome_ja_usado_recusa(banco):
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = turma._criar_turma({
        "confirmado": True, "nome": "3a", "sala": "sala-02",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    assert resposta["ok"] is False
    assert "já existe" in resposta["erro"]


def test_dia_da_semana_por_extenso_vira_numero(banco):
    turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "QUARTA", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    assert consulta._ver_grade({"turma": "3A"})["aulas"][0]["dia"] == "quarta"


def test_dia_invalido_recusa_sem_chutar(banco):
    resposta = turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "sextou", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    assert resposta["ok"] is False
    assert "sextou" in resposta["erro"]


def test_campo_faltando_recusa(banco):
    resposta = turma._criar_turma({"nome": "3A", "sala": "sala-01"})

    assert resposta["ok"] is False
