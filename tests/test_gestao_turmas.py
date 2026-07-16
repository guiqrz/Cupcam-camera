import pytest

import cupcam.persistencia.banco as banco
from cupcam.gestao.turmas import cadastrar_turma


def test_cadastrar_turma_grava_e_devolve_id(banco_temporario):
    turma_id = cadastrar_turma("32TB - Biologia", "sala_32A", 1, "08:00", "09:40")

    with banco.get_connection() as conn:
        turma = conn.execute("SELECT * FROM turmas WHERE id = ?", (turma_id,)).fetchone()

    assert turma["nome"] == "32TB - Biologia"
    assert turma["sala_id"] == "sala_32A"
    assert turma["dia_semana"] == 1


def test_cadastrar_turma_rejeita_dia_semana_invalido(banco_temporario):
    with pytest.raises(ValueError, match="dia da semana"):
        cadastrar_turma("32TB - Biologia", "sala_32A", 7, "08:00", "09:40")


def test_cadastrar_turma_rejeita_hora_fora_do_formato(banco_temporario):
    with pytest.raises(ValueError, match="hora_inicio"):
        cadastrar_turma("32TB - Biologia", "sala_32A", 1, "8h00", "09:40")
    with pytest.raises(ValueError, match="hora_fim"):
        cadastrar_turma("32TB - Biologia", "sala_32A", 1, "08:00", "25:00")


def test_cadastrar_turma_normaliza_hora_sem_zero_a_esquerda(banco_temporario):
    """"9:00" deve virar "09:00" no banco — a busca de turma compara horario como
    texto, e "9:00" nunca casaria com o "09:05" do strftime (bug real visto num
    banco de teste em 11/07/2026)."""
    turma_id = cadastrar_turma("31A - Quimica", "sala_31a", 3, "9:00", "9:45")

    with banco.get_connection() as conn:
        turma = conn.execute("SELECT * FROM turmas WHERE id = ?", (turma_id,)).fetchone()

    assert turma["hora_inicio"] == "09:00"
    assert turma["hora_fim"] == "09:45"


def test_cadastrar_turma_rejeita_fim_antes_do_inicio(banco_temporario):
    """Turma cruzando a meia-noite (fim "menor" que inicio) e' invalida:
    buscar_turma_atual compara horarios como texto e nunca a encontraria."""
    with pytest.raises(ValueError, match="meia-noite"):
        cadastrar_turma("32TB - Biologia", "sala_32A", 1, "23:00", "00:30")
    with pytest.raises(ValueError, match="hora_fim"):
        cadastrar_turma("32TB - Biologia", "sala_32A", 1, "09:00", "09:00")
