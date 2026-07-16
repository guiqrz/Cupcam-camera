import datetime

from cupcam.persistencia.banco import get_connection, inicializar_banco

DIAS_SEMANA = {
    0: "domingo", 1: "segunda", 2: "terca", 3: "quarta",
    4: "quinta", 5: "sexta", 6: "sabado",
}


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
    if dia_semana not in DIAS_SEMANA:
        raise ValueError("dia da semana deve ser um numero de 0 (domingo) a 6 (sabado)")

    # Usa os valores normalizados ("9:00" vira "09:00") tanto na comparacao
    # quanto na gravacao — o banco so' guarda horario que a busca textual acha.
    hora_inicio = _validar_hora(hora_inicio, "hora_inicio")
    hora_fim = _validar_hora(hora_fim, "hora_fim")
    if hora_fim <= hora_inicio:
        raise ValueError(
            f"hora_fim ({hora_fim}) deve ser depois de hora_inicio ({hora_inicio}) "
            "— turmas nao podem cruzar a meia-noite"
        )

    inicializar_banco()
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id, dia_semana, hora_inicio, hora_fim) VALUES (?, ?, ?, ?, ?)",
            (nome, sala_id, dia_semana, hora_inicio, hora_fim),
        )
        return cursor.lastrowid
