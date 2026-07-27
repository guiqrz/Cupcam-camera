from cupcam.persistencia.banco import get_connection, inicializar_banco

DIAS_SEMANA = {
    0: "domingo", 1: "segunda", 2: "terca", 3: "quarta",
    4: "quinta", 5: "sexta", 6: "sabado",
}


class TurmaComAlunos(ValueError):
    """Turma tem alunos matriculados — nao pode ser excluida assim."""

    def __init__(self, nome, total):
        self.nome = nome
        self.total = total
        super().__init__(f"a turma '{nome}' tem {total} aluno(s) matriculado(s).")


class TurmaComHistorico(ValueError):
    """Turma tem sessoes (aulas) gravadas — excluir apagaria historico pedagogico."""

    def __init__(self, nome, total):
        self.nome = nome
        self.total = total
        super().__init__(f"a turma '{nome}' tem {total} aula(s) registrada(s).")


def cadastrar_turma(nome, sala_id):
    """Cadastra uma turma nova (so' nome + sala; a agenda vive nas aulas). Devolve o id.

    A turma perdeu dia/hora nesta feature: uma turma tem N aulas ao longo da
    semana (ver cupcam/gestao/aulas.py). Aqui so' garantimos nome e sala nao
    vazios; a validacao de horario e conflito mora na aula."""
    nome = (nome or "").strip()
    sala_id = (sala_id or "").strip()
    if not nome or not sala_id:
        raise ValueError("nome e sala da turma nao podem ser vazios.")
    inicializar_banco()
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", (nome, sala_id)
        )
        return cursor.lastrowid


def editar_turma(id_turma, nome, sala_id):
    """Edita nome e sala de uma turma existente. Devolve o nome novo.

    Levanta ValueError se a turma nao existir ou os campos forem vazios."""
    nome = (nome or "").strip()
    sala_id = (sala_id or "").strip()
    if not nome or not sala_id:
        raise ValueError("nome e sala da turma nao podem ser vazios.")
    inicializar_banco()
    with get_connection() as conn:
        existe = conn.execute("SELECT 1 FROM turmas WHERE id = ?", (id_turma,)).fetchone()
        if existe is None:
            raise ValueError(f"turma id {id_turma} nao cadastrada.")
        conn.execute("UPDATE turmas SET nome = ?, sala_id = ? WHERE id = ?", (nome, sala_id, id_turma))
    return nome


def deletar_turma(id_turma):
    """Exclui uma turma SE ela estiver vazia. Devolve o nome da turma excluida.

    Levanta ValueError se a turma nao existir; TurmaComAlunos se houver alunos
    matriculados — deletar uma turma com alunos deixaria os alunos orfaos apontando
    pra uma turma que sumiu, entao a exclusao exige esvaziar a turma antes;
    TurmaComHistorico se ja houver aula gravada (sessoes.turma_id tambem tem FK, e o
    banco roda com foreign_keys=ON — sem esta checagem o DELETE estouraria
    IntegrityError cru, virando 500 na API em vez de erro de dominio).

    Sem historico, as aulas da turma sao apagadas junto (a grade some com a turma).
    Antes do DELETE das aulas soltamos o aula_id das sessoes que rodaram nelas
    (vira NULL): sessoes.aula_id tem FK pra aulas(id) com PRAGMA foreign_keys
    ligado, entao o DELETE estouraria IntegrityError sem isso.

    A ordem importa: a checagem de historico vem ANTES da limpeza das aulas, senao
    uma turma com sessao teria a grade apagada e so' depois seria recusada.
    """
    inicializar_banco()
    with get_connection() as conn:
        turma = conn.execute("SELECT nome FROM turmas WHERE id = ?", (id_turma,)).fetchone()
        if turma is None:
            raise ValueError(f"turma id {id_turma} nao cadastrada.")
        total = conn.execute(
            "SELECT COUNT(*) AS total FROM alunos WHERE turma_id = ?", (id_turma,)
        ).fetchone()["total"]
        if total > 0:
            raise TurmaComAlunos(turma["nome"], total)
        sessoes = conn.execute(
            "SELECT COUNT(*) AS total FROM sessoes WHERE turma_id = ?", (id_turma,)
        ).fetchone()["total"]
        if sessoes > 0:
            raise TurmaComHistorico(turma["nome"], sessoes)
        conn.execute(
            "UPDATE sessoes SET aula_id = NULL "
            "WHERE aula_id IN (SELECT id FROM aulas WHERE turma_id = ?)",
            (id_turma,),
        )
        conn.execute("DELETE FROM aulas WHERE turma_id = ?", (id_turma,))
        conn.execute("DELETE FROM turmas WHERE id = ?", (id_turma,))
    return turma["nome"]
