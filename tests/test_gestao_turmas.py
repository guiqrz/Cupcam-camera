import pytest

import cupcam.persistencia.banco as banco
from cupcam.gestao.alunos import cadastrar_aluno_por_id
from cupcam.gestao.turmas import (
    ConflitoDeHorario,
    TurmaComAlunos,
    TurmaComHistorico,
    cadastrar_turma,
    deletar_turma,
    editar_turma,
)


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


def test_cadastrar_turma_conflito_de_horario_mesma_sala_dia(banco_temporario):
    cadastrar_turma("A", "SALA-1", 1, "08:00", "10:00")
    with pytest.raises(ConflitoDeHorario):
        cadastrar_turma("B", "SALA-1", 1, "09:00", "11:00")  # sobrepoe


def test_cadastrar_turma_sem_conflito_sala_ou_dia_diferente(banco_temporario):
    cadastrar_turma("A", "SALA-1", 1, "08:00", "10:00")
    cadastrar_turma("B", "SALA-2", 1, "09:00", "11:00")  # sala diferente, ok
    cadastrar_turma("C", "SALA-1", 2, "09:00", "11:00")  # dia diferente, ok


def test_cadastrar_turma_encosta_sem_sobrepor_ok(banco_temporario):
    cadastrar_turma("A", "SALA-1", 1, "08:00", "10:00")
    # Comeca exatamente onde a outra termina: fim exclusivo, sem conflito.
    cadastrar_turma("B", "SALA-1", 1, "10:00", "12:00")


def test_editar_turma_muda_campos(banco_temporario):
    tid = cadastrar_turma("A", "SALA-1", 1, "08:00", "10:00")
    editar_turma(tid, "A Editada", "SALA-9", 3, "13:00", "14:00")
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT * FROM turmas WHERE id = ?", (tid,)).fetchone()
    assert linha["nome"] == "A Editada" and linha["sala_id"] == "SALA-9"
    assert linha["dia_semana"] == 3 and linha["hora_inicio"] == "13:00"


def test_editar_turma_normaliza_hora(banco_temporario):
    tid = cadastrar_turma("A", "SALA-1", 1, "08:00", "10:00")
    editar_turma(tid, "A", "SALA-1", 1, "9:00", "9:45")
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT * FROM turmas WHERE id = ?", (tid,)).fetchone()
    assert linha["hora_inicio"] == "09:00" and linha["hora_fim"] == "09:45"


def test_editar_turma_rejeita_dia_e_hora_invalidos(banco_temporario):
    tid = cadastrar_turma("A", "SALA-1", 1, "08:00", "10:00")
    with pytest.raises(ValueError, match="dia da semana"):
        editar_turma(tid, "A", "SALA-1", 7, "08:00", "10:00")
    with pytest.raises(ValueError, match="hora_inicio"):
        editar_turma(tid, "A", "SALA-1", 1, "8h00", "10:00")
    with pytest.raises(ValueError, match="meia-noite"):
        editar_turma(tid, "A", "SALA-1", 1, "23:00", "00:30")


def test_editar_turma_ignora_propria_no_conflito(banco_temporario):
    tid = cadastrar_turma("A", "SALA-1", 1, "08:00", "10:00")
    # Editar mantendo o mesmo horario nao pode acusar conflito consigo mesma.
    editar_turma(tid, "A", "SALA-1", 1, "08:00", "10:00")


def test_editar_turma_conflito_com_outra(banco_temporario):
    cadastrar_turma("A", "SALA-1", 1, "08:00", "10:00")
    tid = cadastrar_turma("B", "SALA-1", 1, "10:00", "12:00")  # encosta, sem sobrepor: ok
    with pytest.raises(ConflitoDeHorario):
        editar_turma(tid, "B", "SALA-1", 1, "09:00", "11:00")  # agora sobrepoe A


def test_editar_turma_inexistente_levanta_valueerror(banco_temporario):
    banco.inicializar_banco()
    with pytest.raises(ValueError, match="nao cadastrada"):
        editar_turma(999, "X", "SALA-1", 1, "08:00", "10:00")


def test_deletar_turma_vazia_ok(banco_temporario):
    tid = cadastrar_turma("A", "SALA-1", 1, "08:00", "10:00")
    nome = deletar_turma(tid)
    assert nome == "A"
    with banco.get_connection() as conn:
        assert conn.execute("SELECT 1 FROM turmas WHERE id = ?", (tid,)).fetchone() is None


def test_deletar_turma_com_alunos_bloqueia(banco_temporario):
    tid = cadastrar_turma("A", "SALA-1", 1, "08:00", "10:00")
    cadastrar_aluno_por_id("111", "Ana", tid)
    with pytest.raises(TurmaComAlunos) as info:
        deletar_turma(tid)
    assert info.value.total == 1 and info.value.nome == "A"


def test_deletar_turma_inexistente_levanta_valueerror(banco_temporario):
    banco.inicializar_banco()
    with pytest.raises(ValueError, match="nao cadastrada"):
        deletar_turma(999)


def test_deletar_turma_com_sessoes_bloqueia(banco_temporario):
    """Turma vazia de alunos mas COM aula ja gravada nao pode ser excluida: sessoes.turma_id
    tem FK e o banco roda com foreign_keys=ON, entao o DELETE estouraria IntegrityError cru
    (500 na API). A checagem tem que vir antes, virando erro de dominio como TurmaComAlunos."""
    tid = cadastrar_turma("A", "SALA-1", 1, "08:00", "10:00")
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em) VALUES (?, ?)",
            (tid, "2026-07-23T08:00:00"),
        )

    with pytest.raises(TurmaComHistorico) as info:
        deletar_turma(tid)

    assert info.value.total == 1 and info.value.nome == "A"
    with banco.get_connection() as conn:
        assert conn.execute("SELECT 1 FROM turmas WHERE id = ?", (tid,)).fetchone() is not None
