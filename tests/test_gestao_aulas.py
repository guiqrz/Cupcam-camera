import pytest

import cupcam.gestao.aulas as aulas
import cupcam.gestao.turmas as gestao_turmas
from cupcam.persistencia.banco import get_connection


def _turma(nome="32TB", sala="sala_32A"):
    return gestao_turmas.cadastrar_turma(nome, sala)


def test_cadastrar_aula_devolve_id(banco_temporario):
    tid = _turma()
    aid = aulas.cadastrar_aula(tid, 3, "09:00", "09:45")
    assert isinstance(aid, int)
    with get_connection() as conn:
        linha = conn.execute("SELECT * FROM aulas WHERE id = ?", (aid,)).fetchone()
    assert linha["turma_id"] == tid
    assert linha["hora_inicio"] == "09:00"
    assert linha["materia_id"] is None


def test_cadastrar_aula_normaliza_horario_sem_zero(banco_temporario):
    tid = _turma()
    aid = aulas.cadastrar_aula(tid, 3, "9:00", "9:45")
    with get_connection() as conn:
        linha = conn.execute("SELECT hora_inicio, hora_fim FROM aulas WHERE id = ?", (aid,)).fetchone()
    assert linha["hora_inicio"] == "09:00"
    assert linha["hora_fim"] == "09:45"


def test_cadastrar_aula_minuto_de_um_digito_e_erro(banco_temporario):
    """"9:5" tem que ser REJEITADO, nao virar "09:05" calado.

    strptime aceita minuto de um digito, entao quem quis dizer 9:50 e errou o
    zero recebia uma aula as 09:05 sem aviso nenhum — 45 minutos antes do que
    pediu. Hora de um digito ("9:00") segue valida: e' o formato do banco antigo
    e normalizar era o objetivo.
    """
    tid = _turma()
    with pytest.raises(ValueError, match="hora_inicio"):
        aulas.cadastrar_aula(tid, 3, "9:5", "10:00")
    with pytest.raises(ValueError, match="hora_fim"):
        aulas.cadastrar_aula(tid, 3, "09:00", "10:0")


def test_cadastrar_aula_aceita_horario_com_espaco_em_volta(banco_temporario):
    """Espaco em volta e' tolerado, igual cadastrar_turma e cadastrar_materia.

    Antes era o unico dos tres irmaos que rejeitava — inconsistencia sem motivo.
    """
    tid = _turma()
    aid = aulas.cadastrar_aula(tid, 3, " 09:00 ", "09:45 ")
    with get_connection() as conn:
        linha = conn.execute("SELECT hora_inicio, hora_fim FROM aulas WHERE id = ?", (aid,)).fetchone()
    assert linha["hora_inicio"] == "09:00"
    assert linha["hora_fim"] == "09:45"


def test_cadastrar_aula_hora_inexistente_no_relogio_e_erro(banco_temporario):
    """Passa pelo regex de formato mas nao existe: 25h, 75min."""
    tid = _turma()
    with pytest.raises(ValueError):
        aulas.cadastrar_aula(tid, 3, "25:00", "26:00")
    with pytest.raises(ValueError):
        aulas.cadastrar_aula(tid, 3, "09:75", "10:00")


def test_cadastrar_aula_dia_semana_booleano_e_erro(banco_temporario):
    """dia_semana=True nao pode virar segunda-feira.

    bool e' subclasse de int em Python, entao 'True in DIAS_SEMANA' casa com o
    dia 1 e a aula era cadastrada como segunda, calada.
    """
    tid = _turma()
    with pytest.raises(ValueError, match="dia da semana"):
        aulas.cadastrar_aula(tid, True, "09:00", "09:45")
    with pytest.raises(ValueError, match="dia da semana"):
        aulas.cadastrar_aula(tid, False, "09:00", "09:45")


def test_cadastrar_aula_fim_antes_do_inicio_e_erro(banco_temporario):
    tid = _turma()
    with pytest.raises(ValueError):
        aulas.cadastrar_aula(tid, 3, "10:00", "09:00")


def test_cadastrar_aula_dia_invalido_e_erro(banco_temporario):
    tid = _turma()
    with pytest.raises(ValueError):
        aulas.cadastrar_aula(tid, 9, "09:00", "09:45")


def test_cadastrar_aula_turma_inexistente_e_erro(banco_temporario):
    with pytest.raises(ValueError):
        aulas.cadastrar_aula(999, 3, "09:00", "09:45")


def test_conflito_de_horario_mesma_sala_dia(banco_temporario):
    # Duas turmas diferentes na MESMA sala, aulas sobrepostas no mesmo dia -> conflito.
    t1 = _turma("32TB", "sala_32A")
    t2 = _turma("32TC", "sala_32A")
    aulas.cadastrar_aula(t1, 3, "09:00", "09:45")
    with pytest.raises(aulas.ConflitoDeHorario):
        aulas.cadastrar_aula(t2, 3, "09:30", "10:15")


def test_sem_conflito_em_salas_diferentes(banco_temporario):
    t1 = _turma("32TB", "sala_32A")
    t2 = _turma("32TC", "sala_32B")
    aulas.cadastrar_aula(t1, 3, "09:00", "09:45")
    aulas.cadastrar_aula(t2, 3, "09:00", "09:45")  # sala diferente, sem conflito


def test_aulas_encostadas_nao_conflitam(banco_temporario):
    # Fim exclusivo: uma termina onde a outra comeca -> sem conflito.
    t1 = _turma("32TB", "sala_32A")
    aulas.cadastrar_aula(t1, 3, "09:00", "09:45")
    aulas.cadastrar_aula(t1, 3, "09:45", "10:30")  # nao estoura


def test_editar_aula_ignora_a_propria_no_conflito(banco_temporario):
    t1 = _turma()
    aid = aulas.cadastrar_aula(t1, 3, "09:00", "09:45")
    aulas.editar_aula(aid, 3, "09:00", "10:00")  # so' estende a propria, sem conflito
    with get_connection() as conn:
        assert conn.execute("SELECT hora_fim FROM aulas WHERE id = ?", (aid,)).fetchone()["hora_fim"] == "10:00"


def test_deletar_aula(banco_temporario):
    t1 = _turma()
    aid = aulas.cadastrar_aula(t1, 3, "09:00", "09:45")
    aulas.deletar_aula(aid)
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM aulas").fetchone()["n"] == 0


def test_deletar_aula_usada_por_sessao_solta_a_sessao(banco_temporario):
    """Sessao que rodou nessa aula guarda sessoes.aula_id, que tem FK pra aulas(id).

    Sem soltar o vinculo antes, o DELETE estoura sqlite3.IntegrityError e a aula
    fica impossivel de excluir depois da primeira aula dada. A sessao NAO e'
    apagada (chamada/engajamento sao dado real): so' o aula_id vira NULL, e o
    site cai no fallback 'so' a turma'.
    """
    import cupcam.persistencia.banco as banco
    tid = _turma()
    aid = aulas.cadastrar_aula(tid, 3, "09:00", "09:45")
    sessao_id = banco.iniciar_sessao(tid, aid)

    aulas.deletar_aula(aid)

    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM aulas").fetchone()["n"] == 0
        sessao = conn.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()
    assert sessao is not None  # a sessao sobrevive
    assert sessao["aula_id"] is None
    assert sessao["turma_id"] == tid  # o vinculo com a turma continua


def test_cadastrar_aula_com_materia(banco_temporario):
    import cupcam.gestao.materias as materias
    tid = _turma()
    mid = materias.cadastrar_materia("Biologia")
    aid = aulas.cadastrar_aula(tid, 3, "09:00", "09:45", materia_id=mid)
    with get_connection() as conn:
        assert conn.execute("SELECT materia_id FROM aulas WHERE id = ?", (aid,)).fetchone()["materia_id"] == mid


def test_listar_aulas_da_turma(banco_temporario):
    """listar_aulas_da_turma mora em consultas.py, nao em gestao/aulas.py: leitura
    e' da camada de persistencia (mesma regra que moveu listar_materias na Task 2)."""
    import cupcam.gestao.materias as materias
    import cupcam.persistencia.consultas as consultas
    tid = _turma()
    mid = materias.cadastrar_materia("Biologia")
    aulas.cadastrar_aula(tid, 3, "09:00", "09:45", materia_id=mid)
    lista = consultas.listar_aulas_da_turma(tid)
    assert len(lista) == 1
    assert lista[0]["materia_nome"] == "Biologia"
    assert lista[0]["dia_semana"] == 3


def test_listar_aulas_da_turma_sem_materia(banco_temporario):
    """LEFT JOIN: aula sem materia continua na lista, so' com materia_nome None."""
    import cupcam.persistencia.consultas as consultas
    tid = _turma()
    aulas.cadastrar_aula(tid, 3, "09:00", "09:45")
    lista = consultas.listar_aulas_da_turma(tid)
    assert len(lista) == 1
    assert lista[0]["materia_nome"] is None
    assert lista[0]["dia_semana_nome"] == "quarta"
