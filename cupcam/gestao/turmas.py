import datetime

from cupcam.persistencia.banco import get_connection, inicializar_banco

DIAS_SEMANA = {
    0: "domingo", 1: "segunda", 2: "terca", 3: "quarta",
    4: "quinta", 5: "sexta", 6: "sabado",
}


class ConflitoDeHorario(ValueError):
    """Sala + dia com horario sobreposto a outra turma."""

    def __init__(self, nome_conflitante):
        self.nome_conflitante = nome_conflitante
        super().__init__(
            f"conflito de horario: a sala/dia ja tem a turma '{nome_conflitante}' nesse intervalo."
        )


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


def _conflito_de_horario(conn, sala_id, dia_semana, hora_inicio, hora_fim, ignorar_id=None):
    """Devolve o nome de uma turma que ocupa a mesma sala+dia com horario sobreposto,
    ou None se nao ha conflito.

    Sobreposicao: inicio_a < fim_b AND fim_a > inicio_b — fim exclusivo, entao duas
    turmas que so' se encostam (uma termina onde a outra comeca) NAO conflitam.
    Horarios ja vem normalizados HH:MM, entao a comparacao textual do SQLite bate
    com a ordem cronologica. ignorar_id exclui a propria turma na edicao.
    """
    consulta = """
        SELECT nome FROM turmas
        WHERE sala_id = ? AND dia_semana = ?
          AND hora_inicio < ? AND hora_fim > ?
    """
    parametros = [sala_id, dia_semana, hora_fim, hora_inicio]
    if ignorar_id is not None:
        consulta += " AND id != ?"
        parametros.append(ignorar_id)
    linha = conn.execute(consulta, parametros).fetchone()
    return linha["nome"] if linha is not None else None


def _validar_campos_turma(dia_semana, hora_inicio, hora_fim):
    """Valida dia e horarios, NORMALIZA os horarios pra HH:MM e devolve (inicio, fim).

    Regra compartilhada por cadastrar e editar — a validacao mora aqui pra os dois
    caminhos nunca divergirem. Levanta ValueError em dia invalido, horario fora do
    formato, ou fim <= inicio (turma cruzando a meia-noite).
    """
    if dia_semana not in DIAS_SEMANA:
        raise ValueError("dia da semana deve ser um numero de 0 (domingo) a 6 (sabado)")

    hora_inicio = _validar_hora(hora_inicio, "hora_inicio")
    hora_fim = _validar_hora(hora_fim, "hora_fim")
    if hora_fim <= hora_inicio:
        raise ValueError(
            f"hora_fim ({hora_fim}) deve ser depois de hora_inicio ({hora_inicio}) "
            "— turmas nao podem cruzar a meia-noite"
        )
    return hora_inicio, hora_fim


def _validar_hora(valor, campo):
    """Valida e NORMALIZA o horario pra HH:MM com zero a esquerda. Devolve o valor normalizado.

    Normalizar (em vez de so validar) importa porque buscar_turma_atual compara
    horarios como texto: "9:00" gravado no banco nunca casaria com o "09:05" do
    strftime — bug real visto num banco de teste em 11/07/2026 (turma cadastrada
    com "9:00" era invisivel pro cruzamento sala + horario). O strptime aceita
    digito unico na entrada; o strftime na saida garante o zero a esquerda.
    """
    try:
        return datetime.datetime.strptime(valor, "%H:%M").strftime("%H:%M")
    except (ValueError, TypeError):
        raise ValueError(f"{campo} deve estar no formato HH:MM (24h), recebido: {valor!r}")


def cadastrar_turma(nome, sala_id, dia_semana, hora_inicio, hora_fim):
    """Cadastra uma turma nova. Devolve o id da turma criada.

    Levanta ValueError se dia_semana nao for um numero de 0 (domingo) a 6 (sabado),
    se os horarios nao estiverem em HH:MM, ou se hora_fim nao for depois de
    hora_inicio — usado tanto pelo cadastro manual (tools/cadastrar_turma.py)
    quanto pelo automatico (cupcam/gestao/entrada.py), entao a validacao mora
    aqui, nao em cada chamador.

    hora_fim > hora_inicio tambem garante que nenhuma turma cruza a meia-noite:
    buscar_turma_atual compara os horarios como texto ("09:00" < "10:30"), o que
    so' funciona quando inicio e fim caem no mesmo dia. Aula que vira o dia nao
    existe no contexto escolar — barrar aqui evita uma turma silenciosamente
    impossivel de ser encontrada pelo cruzamento sala + horario.
    """
    # Usa os valores normalizados ("9:00" vira "09:00") tanto na comparacao
    # quanto na gravacao — o banco so' guarda horario que a busca textual acha.
    hora_inicio, hora_fim = _validar_campos_turma(dia_semana, hora_inicio, hora_fim)

    inicializar_banco()
    with get_connection() as conn:
        conflito = _conflito_de_horario(conn, sala_id, dia_semana, hora_inicio, hora_fim)
        if conflito is not None:
            raise ConflitoDeHorario(conflito)
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id, dia_semana, hora_inicio, hora_fim) VALUES (?, ?, ?, ?, ?)",
            (nome, sala_id, dia_semana, hora_inicio, hora_fim),
        )
        return cursor.lastrowid


def editar_turma(id_turma, nome, sala_id, dia_semana, hora_inicio, hora_fim):
    """Edita todos os campos de uma turma existente. Devolve o nome novo.

    Mesma validacao do cadastro (dia, horarios normalizados, sem cruzar a
    meia-noite) mais a checagem de conflito de horario ignorando a propria turma.
    Levanta ValueError se a turma nao existir, ConflitoDeHorario se o novo horario
    sobrepor outra turma na mesma sala/dia.
    """
    hora_inicio, hora_fim = _validar_campos_turma(dia_semana, hora_inicio, hora_fim)

    inicializar_banco()
    with get_connection() as conn:
        existe = conn.execute("SELECT 1 FROM turmas WHERE id = ?", (id_turma,)).fetchone()
        if existe is None:
            raise ValueError(f"turma id {id_turma} nao cadastrada.")
        conflito = _conflito_de_horario(
            conn, sala_id, dia_semana, hora_inicio, hora_fim, ignorar_id=id_turma
        )
        if conflito is not None:
            raise ConflitoDeHorario(conflito)
        conn.execute(
            "UPDATE turmas SET nome = ?, sala_id = ?, dia_semana = ?, hora_inicio = ?, hora_fim = ? WHERE id = ?",
            (nome, sala_id, dia_semana, hora_inicio, hora_fim, id_turma),
        )
    return nome


def deletar_turma(id_turma):
    """Exclui uma turma SE ela estiver vazia. Devolve o nome da turma excluida.

    Levanta ValueError se a turma nao existir; TurmaComAlunos se houver alunos
    matriculados — deletar uma turma com alunos deixaria os alunos orfaos apontando
    pra uma turma que sumiu, entao a exclusao exige esvaziar a turma antes;
    TurmaComHistorico se ja houver aula gravada (sessoes.turma_id tambem tem FK, e o
    banco roda com foreign_keys=ON — sem esta checagem o DELETE estouraria
    IntegrityError cru, virando 500 na API em vez de erro de dominio).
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
        conn.execute("DELETE FROM turmas WHERE id = ?", (id_turma,))
    return turma["nome"]
