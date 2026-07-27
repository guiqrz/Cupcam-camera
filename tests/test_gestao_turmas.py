import pytest

import cupcam.gestao.aulas as gestao_aulas
import cupcam.persistencia.banco as banco
from cupcam.gestao.alunos import cadastrar_aluno_por_id
from cupcam.gestao.turmas import (
    TurmaComAlunos,
    TurmaComHistorico,
    cadastrar_turma,
    deletar_turma,
    editar_turma,
)

# A validacao de horario e o conflito de sala/dia sairam daqui nesta feature:
# turma = nome + sala, e a agenda vive na tabela aulas. Os testes desses casos
# moraram em tests/test_gestao_aulas.py.


def test_cadastrar_turma_grava_e_devolve_id(banco_temporario):
    turma_id = cadastrar_turma("32TB - Biologia", "sala_32A")

    with banco.get_connection() as conn:
        turma = conn.execute("SELECT * FROM turmas WHERE id = ?", (turma_id,)).fetchone()

    assert turma["nome"] == "32TB - Biologia"
    assert turma["sala_id"] == "sala_32A"


def test_cadastrar_turma_rejeita_campos_vazios(banco_temporario):
    with pytest.raises(ValueError, match="nao podem ser vazios"):
        cadastrar_turma("", "sala_32A")
    with pytest.raises(ValueError, match="nao podem ser vazios"):
        cadastrar_turma("32TB - Biologia", "   ")


def test_cadastrar_turma_tira_espaco_das_pontas(banco_temporario):
    turma_id = cadastrar_turma("  32TB - Biologia  ", "  sala_32A  ")

    with banco.get_connection() as conn:
        turma = conn.execute("SELECT * FROM turmas WHERE id = ?", (turma_id,)).fetchone()

    assert turma["nome"] == "32TB - Biologia"
    assert turma["sala_id"] == "sala_32A"


def test_cadastrar_turma_mesma_sala_nao_conflita(banco_temporario):
    """Sem horario na turma, nada impede duas turmas na mesma sala — o conflito
    agora e' entre AULAS (ver test_gestao_aulas.py)."""
    cadastrar_turma("A", "SALA-1")
    cadastrar_turma("B", "SALA-1")

    with banco.get_connection() as conn:
        total = conn.execute("SELECT COUNT(*) AS t FROM turmas").fetchone()["t"]
    assert total == 2


def test_editar_turma_muda_campos(banco_temporario):
    tid = cadastrar_turma("A", "SALA-1")
    assert editar_turma(tid, "A Editada", "SALA-9") == "A Editada"
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT * FROM turmas WHERE id = ?", (tid,)).fetchone()
    assert linha["nome"] == "A Editada" and linha["sala_id"] == "SALA-9"


def test_editar_turma_rejeita_campos_vazios(banco_temporario):
    tid = cadastrar_turma("A", "SALA-1")
    with pytest.raises(ValueError, match="nao podem ser vazios"):
        editar_turma(tid, "", "SALA-1")
    with pytest.raises(ValueError, match="nao podem ser vazios"):
        editar_turma(tid, "A", "")


def test_editar_turma_inexistente_levanta_valueerror(banco_temporario):
    banco.inicializar_banco()
    with pytest.raises(ValueError, match="nao cadastrada"):
        editar_turma(999, "X", "SALA-1")


def test_deletar_turma_vazia_ok(banco_temporario):
    tid = cadastrar_turma("A", "SALA-1")
    nome = deletar_turma(tid)
    assert nome == "A"
    with banco.get_connection() as conn:
        assert conn.execute("SELECT 1 FROM turmas WHERE id = ?", (tid,)).fetchone() is None


def test_deletar_turma_apaga_as_aulas_junto(banco_temporario):
    """A grade da turma some com a turma — senao a aula ficaria orfa apontando
    pra uma turma que nao existe mais (e a FK estouraria no DELETE)."""
    tid = cadastrar_turma("A", "SALA-1")
    gestao_aulas.cadastrar_aula(tid, 1, "08:00", "10:00")

    deletar_turma(tid)

    with banco.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS t FROM aulas").fetchone()["t"] == 0


def test_deletar_turma_com_sessao_antiga_bloqueia_por_historico(banco_temporario):
    """Turma sem aluno mas com sessao antiga continua indeletavel — agora como erro
    de dominio, nao IntegrityError cru.

    sessoes.turma_id e' NOT NULL com FK pra turmas(id): apagar a turma exigiria
    apagar a sessao (e a chamada/engajamento dela, dado real do que aconteceu na
    sala) ou deixar a sessao orfa. Nenhuma das duas e' decisao tomada ate hoje —
    o que mudou e' que a checagem de historico intercepta antes, virando 409 na
    API em vez de 500.

    Este caso entra pela aula (turma -> aula -> sessao), garantindo que a guarda
    tambem cobre a sessao criada a partir da grade, e que a turma sobrevive
    inteira: recusar a exclusao NAO pode ter apagado as aulas no caminho.
    """
    tid = cadastrar_turma("A", "SALA-1")
    aula_id = gestao_aulas.cadastrar_aula(tid, 1, "08:00", "10:00")
    banco.iniciar_sessao(tid, aula_id)

    with pytest.raises(TurmaComHistorico):
        deletar_turma(tid)

    with banco.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS t FROM aulas WHERE turma_id = ?", (tid,)).fetchone()["t"] == 1
        assert conn.execute("SELECT 1 FROM turmas WHERE id = ?", (tid,)).fetchone() is not None


def test_deletar_turma_vazia_com_aula_sem_sessao_ok(banco_temporario):
    """Turma vazia com grade cadastrada mas que nunca deu aula: exclui limpo,
    levando as aulas junto (sem sessao, nada segura a FK)."""
    tid = cadastrar_turma("A", "SALA-1")
    gestao_aulas.cadastrar_aula(tid, 1, "08:00", "10:00")

    assert deletar_turma(tid) == "A"

    with banco.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS t FROM aulas").fetchone()["t"] == 0
        assert conn.execute("SELECT COUNT(*) AS t FROM turmas").fetchone()["t"] == 0


def test_deletar_turma_com_alunos_bloqueia(banco_temporario):
    tid = cadastrar_turma("A", "SALA-1")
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
    tid = cadastrar_turma("A", "SALA-1")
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
