"""Testes da camada de leitura pro site (cupcam/persistencia/consultas.py).

consultas.py so' le (SELECT) — devolve dados ja em dict/list, prontos pro site
(outro repositorio) serializar como JSON sem escrever SQL na mao. Usa a fixture
banco_temporario (conftest), que monkeypatcha banco.DB_PATH pra um arquivo
temporario isolado; como get_connection() le banco.DB_PATH no momento da chamada,
essas consultas usam o banco de teste automaticamente.
"""

import json

import pytest

import cupcam.persistencia.banco as banco
import cupcam.persistencia.consultas as consultas


# --- Helpers de montagem do banco (mesmo estilo de test_insights.py) ----------

def _criar_turma(nome="32TB - Biologia", sala_id="sala_32A", dia_semana=1,
                 hora_inicio="08:00", hora_fim="09:40"):
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id, dia_semana, hora_inicio, hora_fim) VALUES (?, ?, ?, ?, ?)",
            (nome, sala_id, dia_semana, hora_inicio, hora_fim),
        )
        return cursor.lastrowid


def _criar_aluno(ra, nome, turma_id):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", (ra, nome, turma_id)
        )


def _criar_sessao(turma_id, iniciada_em="2026-07-10 08:00:00", encerrada_em="2026-07-10 09:40:00"):
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, iniciada_em, encerrada_em),
        )
        return cursor.lastrowid


def _marcar_chamada(sessao_id, aluno_ra, presente, detectado=0, confirmado=0):
    with banco.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente, presente, confirmado_professor)
            VALUES (?, ?, ?, ?, ?)
            """,
            (sessao_id, aluno_ra, detectado, presente, confirmado),
        )


def _gravar_insight(sala_id, sessao_id, tipo, payload):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO insights (sala_id, sessao_id, tipo, payload_json, gerado_em) VALUES (?, ?, ?, ?, ?)",
            (sala_id, sessao_id, tipo, json.dumps(payload, ensure_ascii=False), "2026-07-10 09:40:01"),
        )


# --- listar_turmas -----------------------------------------------------------

def test_listar_turmas_vazio_devolve_lista_vazia(banco_temporario):
    assert consultas.listar_turmas() == []


def test_listar_turmas_devolve_dicts_com_todos_os_campos(banco_temporario):
    turma_id = _criar_turma(nome="32TB", sala_id="sala_32A", dia_semana=1)

    turmas = consultas.listar_turmas()

    assert len(turmas) == 1
    turma = turmas[0]
    assert turma == {
        "id": turma_id,
        "nome": "32TB",
        "sala_id": "sala_32A",
        "dia_semana": 1,
        "hora_inicio": "08:00",
        "hora_fim": "09:40",
    }


# --- listar_alunos_da_turma --------------------------------------------------

def test_listar_alunos_da_turma_vazio(banco_temporario):
    turma_id = _criar_turma()
    assert consultas.listar_alunos_da_turma(turma_id) == []


def test_listar_alunos_da_turma_ordena_por_nome(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("202602", "Nicolas", turma_id)
    _criar_aluno("202601", "Guilherme", turma_id)

    alunos = consultas.listar_alunos_da_turma(turma_id)

    assert alunos == [
        {"ra": "202601", "nome": "Guilherme"},
        {"ra": "202602", "nome": "Nicolas"},
    ]


def test_listar_alunos_da_turma_nao_vaza_de_outra_turma(banco_temporario):
    turma_a = _criar_turma(nome="Turma A")
    turma_b = _criar_turma(nome="Turma B")
    _criar_aluno("111", "Aluno A", turma_a)
    _criar_aluno("222", "Aluno B", turma_b)

    alunos = consultas.listar_alunos_da_turma(turma_a)

    assert [a["ra"] for a in alunos] == ["111"]


# --- listar_sessoes_da_turma -------------------------------------------------

def test_listar_sessoes_da_turma_vazio(banco_temporario):
    turma_id = _criar_turma()
    assert consultas.listar_sessoes_da_turma(turma_id) == []


def test_listar_sessoes_da_turma_mais_recente_primeiro(banco_temporario):
    turma_id = _criar_turma()
    antiga = _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 09:40:00")
    recente = _criar_sessao(turma_id, "2026-07-11 08:00:00", "2026-07-11 09:40:00")

    sessoes = consultas.listar_sessoes_da_turma(turma_id)

    assert [s["id"] for s in sessoes] == [recente, antiga]
    assert sessoes[0] == {
        "id": recente,
        "iniciada_em": "2026-07-11 08:00:00",
        "encerrada_em": "2026-07-11 09:40:00",
    }


def test_listar_sessoes_inclui_sessao_em_andamento(banco_temporario):
    """encerrada_em None (sessao ainda rodando) deve aparecer, com encerrada_em=None."""
    turma_id = _criar_turma()
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em) VALUES (?, ?)",
            (turma_id, "2026-07-12 08:00:00"),
        )
        aberta = cursor.lastrowid

    sessoes = consultas.listar_sessoes_da_turma(turma_id)

    assert sessoes[0]["id"] == aberta
    assert sessoes[0]["encerrada_em"] is None


# --- buscar_chamada_da_sessao ------------------------------------------------

def test_buscar_chamada_da_sessao_vazio(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    assert consultas.buscar_chamada_da_sessao(sessao_id) == []


def test_buscar_chamada_da_sessao_traz_presenca_por_aluno(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("202601", "Guilherme", turma_id)
    _criar_aluno("202602", "Nicolas", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "202601", presente=1, detectado=1, confirmado=1)
    _marcar_chamada(sessao_id, "202602", presente=0)

    chamada = consultas.buscar_chamada_da_sessao(sessao_id)

    assert chamada == [
        {
            "ra": "202601",
            "nome": "Guilherme",
            "presente": 1,
            "detectado_automaticamente": 1,
            "confirmado_professor": 1,
        },
        {
            "ra": "202602",
            "nome": "Nicolas",
            "presente": 0,
            "detectado_automaticamente": 0,
            "confirmado_professor": 0,
        },
    ]


# --- buscar_insights_da_sessao -----------------------------------------------

def test_buscar_insights_da_sessao_vazio(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    assert consultas.buscar_insights_da_sessao(sessao_id) == {}


def test_buscar_insights_da_sessao_desserializa_payload(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _gravar_insight("sala_32A", sessao_id, "resumo_sessao", {"desatencao_media": 0.15})
    _gravar_insight("sala_32A", sessao_id, "recomendacao", {"recomendacoes": ["Faça uma pausa"]})

    insights = consultas.buscar_insights_da_sessao(sessao_id)

    assert insights == {
        "resumo_sessao": {"desatencao_media": 0.15},
        "recomendacao": {"recomendacoes": ["Faça uma pausa"]},
    }


# --- buscar_ultimo_insight ---------------------------------------------------

def test_buscar_ultimo_insight_inexistente_devolve_none(banco_temporario):
    assert consultas.buscar_ultimo_insight("sala_32A", "presenca_padrao") is None


def test_buscar_ultimo_insight_pega_o_mais_recente(banco_temporario):
    turma_id = _criar_turma()
    antiga = _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 09:40:00")
    recente = _criar_sessao(turma_id, "2026-07-11 08:00:00", "2026-07-11 09:40:00")
    _gravar_insight("sala_32A", antiga, "presenca_padrao", {"turma": "antiga"})
    _gravar_insight("sala_32A", recente, "presenca_padrao", {"turma": "recente"})

    ultimo = consultas.buscar_ultimo_insight("sala_32A", "presenca_padrao")

    assert ultimo == {"turma": "recente"}


def test_buscar_ultimo_insight_filtra_por_sala(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _gravar_insight("sala_outra", sessao_id, "resumo_sessao", {"onde": "outra"})

    assert consultas.buscar_ultimo_insight("sala_32A", "resumo_sessao") is None
