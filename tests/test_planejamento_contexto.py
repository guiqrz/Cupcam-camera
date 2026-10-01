"""Contexto por turma para o plano de aula (29/09/2026)."""

from datetime import date

import pytest

import cupcam.gestao.alunos as gestao_alunos
import cupcam.gestao.turmas as gestao_turmas
import cupcam.persistencia.banco as banco
from cupcam.planejamento import contexto

HOJE = date(2026, 9, 29)  # terca


@pytest.fixture
def turma(banco_temporario):
    turma_id = gestao_turmas.cadastrar_turma("1A", "sala_1A")
    with banco.get_connection() as conn:
        aula_id = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) VALUES (?, 4, '10:00', '11:40')",
            (turma_id,),
        ).lastrowid
    return turma_id, aula_id


def _sessao(turma_id, aula_id, data):
    sessao_id = banco.iniciar_sessao(turma_id, aula_id=aula_id)
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE sessoes SET iniciada_em = ?, encerrada_em = ? WHERE id = ?",
            (f"{data} 10:00:00", f"{data} 11:40:00", sessao_id),
        )
    return sessao_id


def test_proxima_aula_a_partir_de_hoje(turma):
    turma_id, aula_id = turma
    ctx = contexto.montar_contexto(turma_id, hoje=HOJE)
    assert ctx["proxima_aula"] == {"aula_id": aula_id, "data": "2026-10-01", "hora_inicio": "10:00"}


def test_data_pedida_que_nao_e_dia_da_turma_da_proxima_aula_none(turma):
    turma_id, _ = turma
    assert contexto.montar_contexto(turma_id, data="2026-10-06", hoje=HOJE)["proxima_aula"] is None


def test_turma_sem_grade(banco_temporario):
    turma_id = gestao_turmas.cadastrar_turma("2B", "sala_2B")
    ctx = contexto.montar_contexto(turma_id, hoje=HOJE)
    assert ctx["proxima_aula"] is None and ctx["materias"] == []


def test_turma_inexistente_devolve_none(banco_temporario):
    assert contexto.montar_contexto(999, hoje=HOJE) is None


def test_onde_parou_declara_aula_sem_registro(turma):
    turma_id, aula_id = turma
    com = _sessao(turma_id, aula_id, "2026-09-24")
    banco.registrar_conteudo(com, ["Clorofila"], "r", "Parou na clorofila", "transcricao", "m")
    _sessao(turma_id, aula_id, "2026-09-17")  # sem conteudo
    ctx = contexto.montar_contexto(turma_id, hoje=HOJE)
    assert ctx["onde_parou"] == [{"data": "2026-09-24", "topicos": ["Clorofila"], "ate_onde": "Parou na clorofila"}]
    assert ctx["aulas_sem_registro"] == ["2026-09-17"]


def test_transcricao_cortada_marcada_e_so_pronta(turma):
    turma_id, aula_id = turma
    sessao_id = _sessao(turma_id, aula_id, "2026-09-24")
    banco.gravar_transcricao(sessao_id, "x" * 9000, "parakeet", 60, [])
    ctx = contexto.montar_contexto(turma_id, hoje=HOJE)
    assert len(ctx["transcricao"]) == 1
    assert len(ctx["transcricao"][0]["trecho"]) == contexto.LIMITE_DA_TRANSCRICAO
    assert ctx["aviso_transcricao"] == contexto.AVISO_TRANSCRICAO


def test_engajamento_e_coletivo_e_sem_presenca(turma):
    turma_id, aula_id = turma
    sessao_id = _sessao(turma_id, aula_id, "2026-09-24")
    banco.registrar_insight("sala_1A", sessao_id, "resumo_sessao", {"desatencao_media": 0.4})
    banco.registrar_insight("sala_1A", sessao_id, "queda_atencao",
                            {"janelas": [{"minuto_inicio": 25, "minuto_fim": 32, "pico": 0.7}]})
    banco.registrar_insight("sala_1A", sessao_id, "presenca_padrao", {"alunos": [{"ra": "RA-SECRETO"}]})
    ctx = contexto.montar_contexto(turma_id, hoje=HOJE)
    assert ctx["engajamento"] == [{
        "data": "2026-09-24", "desatencao_media": 0.4,
        "quedas_de_atencao": [{"minuto_inicio": 25, "minuto_fim": 32}], "recomendacoes": [],
    }]


def test_nenhum_dado_de_aluno_no_retorno(turma):
    turma_id, aula_id = turma
    gestao_alunos.cadastrar_aluno_por_id("RA-SENTINELA", "Aluno Sentinela", turma_id)
    sessao_id = _sessao(turma_id, aula_id, "2026-09-24")
    banco.registrar_insight("sala_1A", sessao_id, "presenca_padrao", {"alunos": [{"ra": "RA-SENTINELA"}]})
    texto = repr(contexto.montar_contexto(turma_id, hoje=HOJE))
    assert "RA-SENTINELA" not in texto and "Aluno Sentinela" not in texto
