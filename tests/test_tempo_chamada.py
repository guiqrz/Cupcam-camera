"""Testes do cronometro da chamada (feature F6).

Esta feature existe por causa de um fracasso documentado: o sistema de
reconhecimento facial do Parana prometeu chamada em 30 segundos, entregou 2
minutos, e 80% dos professores voltaram pro papel. "Automatico" nao basta.

O teste mais importante do arquivo e' o que exige None (nao cronometrada) em vez
de zero: uma chamada nao medida apareceria como instantanea, que e' exatamente a
mentira que uma feature de auto-medicao nao pode contar.
"""

import pytest

import cupcam.persistencia.banco as banco


def _turma_com_alunos(quantos=3):
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("32TB - Biologia", "sala_32A"),
        ).lastrowid
        for i in range(1, quantos + 1):
            conn.execute(
                "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)",
                (f"32TB-{i:02d}", f"Aluno {i}", turma_id),
            )
    return turma_id


def _abrir_sessao(turma_id):
    return banco.iniciar_sessao(turma_id)


# --- A migracao --------------------------------------------------------------

def test_migracao_cria_as_duas_colunas(banco_temporario):
    with banco.get_connection() as conn:
        chamada = {r["name"] for r in conn.execute("PRAGMA table_info(chamada)")}
        sessoes = {r["name"] for r in conn.execute("PRAGMA table_info(sessoes)")}

    assert "confirmada_em" in chamada
    assert "chamada_aberta_em" in sessoes


# --- Abertura ----------------------------------------------------------------

def test_abertura_carimba_na_primeira_vez(banco_temporario):
    sessao_id = _abrir_sessao(_turma_com_alunos())

    assert banco.marcar_abertura_da_chamada(sessao_id) is True

    with banco.get_connection() as conn:
        marca = conn.execute(
            "SELECT chamada_aberta_em FROM sessoes WHERE id = ?", (sessao_id,)
        ).fetchone()["chamada_aberta_em"]
    assert marca is not None


def test_reabrir_a_tela_nao_reinicia_o_relogio(banco_temporario):
    """Sair da tela e voltar nao "reinicia" a tarefa.

    Se reiniciasse, a chamada mais LENTA (aquela em que o professor se perdeu e
    voltou) apareceria como a mais rapida — o contrario do que a medicao existe
    pra mostrar.
    """
    sessao_id = _abrir_sessao(_turma_com_alunos())
    banco.marcar_abertura_da_chamada(sessao_id)

    with banco.get_connection() as conn:
        primeira = conn.execute(
            "SELECT chamada_aberta_em FROM sessoes WHERE id = ?", (sessao_id,)
        ).fetchone()["chamada_aberta_em"]

    assert banco.marcar_abertura_da_chamada(sessao_id) is False

    with banco.get_connection() as conn:
        depois = conn.execute(
            "SELECT chamada_aberta_em FROM sessoes WHERE id = ?", (sessao_id,)
        ).fetchone()["chamada_aberta_em"]
    assert depois == primeira


def test_abertura_de_sessao_inexistente_nao_quebra(banco_temporario):
    """E' instrumentacao: nunca pode derrubar a tela de chamada."""
    assert banco.marcar_abertura_da_chamada(99999) is False


# --- Confirmacao -------------------------------------------------------------

def test_confirmar_presenca_carimba_o_instante(banco_temporario):
    turma_id = _turma_com_alunos()
    sessao_id = _abrir_sessao(turma_id)

    banco.confirmar_presenca_professor(sessao_id, "32TB-01", True)

    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT confirmada_em FROM chamada WHERE sessao_id = ? AND aluno_ra = ?",
            (sessao_id, "32TB-01"),
        ).fetchone()
    assert linha["confirmada_em"] is not None


def test_aluno_cadastrado_depois_tambem_e_carimbado(banco_temporario):
    """O caminho do INSERT conta igual pro cronometro.

    Se so' o UPDATE carimbasse, uma chamada feita numa turma recem-mexida
    sairia mais rapida do que foi.
    """
    turma_id = _turma_com_alunos()
    sessao_id = _abrir_sessao(turma_id)
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)",
            ("32TB-99", "Chegou depois", turma_id),
        )

    banco.confirmar_presenca_professor(sessao_id, "32TB-99", True)

    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT confirmada_em FROM chamada WHERE sessao_id = ? AND aluno_ra = ?",
            (sessao_id, "32TB-99"),
        ).fetchone()
    assert linha["confirmada_em"] is not None


def test_marcar_falta_tambem_conta_como_confirmacao(banco_temporario):
    """Marcar falta e' trabalho igual: o professor decidiu sobre aquele aluno."""
    turma_id = _turma_com_alunos()
    sessao_id = _abrir_sessao(turma_id)

    banco.confirmar_presenca_professor(sessao_id, "32TB-01", False)

    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT presente, confirmada_em FROM chamada "
            "WHERE sessao_id = ? AND aluno_ra = ?",
            (sessao_id, "32TB-01"),
        ).fetchone()
    assert linha["presente"] == 0
    assert linha["confirmada_em"] is not None


# --- A medicao ---------------------------------------------------------------

def test_chamada_nao_aberta_devolve_none_e_nao_zero(banco_temporario):
    """O teste mais importante do arquivo.

    Zero diria "a chamada foi instantanea" — a mentira mais conveniente
    possivel numa feature criada pra provar que somos mais rapidos que o papel.
    None diz "nao cronometrada", que e' a verdade.
    """
    turma_id = _turma_com_alunos()
    sessao_id = _abrir_sessao(turma_id)
    banco.confirmar_presenca_professor(sessao_id, "32TB-01", True)
    # a tela nunca foi aberta: sem marco zero

    assert banco.medir_tempo_da_chamada(sessao_id) is None


def test_sem_nenhuma_confirmacao_devolve_none(banco_temporario):
    sessao_id = _abrir_sessao(_turma_com_alunos())
    banco.marcar_abertura_da_chamada(sessao_id)

    assert banco.medir_tempo_da_chamada(sessao_id) is None


def test_sessao_inexistente_devolve_none(banco_temporario):
    assert banco.medir_tempo_da_chamada(99999) is None


def test_mede_da_abertura_ate_a_ultima_confirmacao(banco_temporario):
    turma_id = _turma_com_alunos(3)
    sessao_id = _abrir_sessao(turma_id)
    banco.marcar_abertura_da_chamada(sessao_id)
    for i in (1, 2, 3):
        banco.confirmar_presenca_professor(sessao_id, f"32TB-{i:02d}", True)

    medida = banco.medir_tempo_da_chamada(sessao_id)

    assert medida is not None
    assert medida["segundos"] >= 0
    assert medida["alunos_confirmados"] == 3
    assert medida["alunos_na_turma"] == 3


def test_relogio_para_tras_devolve_none(banco_temporario):
    """Relogio do sistema mexido no meio: melhor dizer "nao sei" que devolver
    duracao negativa pra tela formatar."""
    turma_id = _turma_com_alunos()
    sessao_id = _abrir_sessao(turma_id)
    banco.confirmar_presenca_professor(sessao_id, "32TB-01", True)
    with banco.get_connection() as conn:
        # Abertura DEPOIS da confirmacao.
        conn.execute(
            "UPDATE sessoes SET chamada_aberta_em = '2099-01-01 10:00:00' WHERE id = ?",
            (sessao_id,),
        )

    assert banco.medir_tempo_da_chamada(sessao_id) is None


def test_conta_confirmados_e_total_separadamente(banco_temporario):
    """"3 de 30 confirmados em 8s" e "30 de 30 em 8s" contam historias
    diferentes — sem os dois numeros o tempo nao significa nada."""
    turma_id = _turma_com_alunos(5)
    sessao_id = _abrir_sessao(turma_id)
    banco.marcar_abertura_da_chamada(sessao_id)
    banco.confirmar_presenca_professor(sessao_id, "32TB-01", True)
    banco.confirmar_presenca_professor(sessao_id, "32TB-02", True)

    medida = banco.medir_tempo_da_chamada(sessao_id)

    assert medida["alunos_confirmados"] == 2
    assert medida["alunos_na_turma"] == 5
