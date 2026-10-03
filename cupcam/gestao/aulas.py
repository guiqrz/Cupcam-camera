import datetime
import re

from cupcam.gestao.turmas import DIAS_SEMANA
from cupcam.persistencia.banco import get_connection, inicializar_banco

# Hora pode ter 1 ou 2 digitos ('9:00' e' o formato do banco antigo, e
# normalizar era justamente o objetivo); MINUTO tem que ter 2, senao "9:5"
# passaria como 09:05 sem ninguem notar.
_FORMATO_HORA = re.compile(r"\d{1,2}:\d{2}")


class ConflitoDeHorario(ValueError):
    """Sala + dia com horario sobreposto a uma aula de outra turma.

    nome_conflitante e' o nome da TURMA cuja aula ocupa o intervalo — a sala e'
    fisica (uma camera por sala), entao duas turmas nao podem ter aula ao mesmo
    tempo na mesma sala."""

    def __init__(self, nome_conflitante):
        self.nome_conflitante = nome_conflitante
        super().__init__(
            f"conflito de horario: a sala/dia ja tem a turma '{nome_conflitante}' nesse intervalo."
        )


class ProfessorInvalido(ValueError):
    """Dono de aula que nao e' conta ATIVA de professor ou admin. Vira 422.

    Subclasse de ValueError pelo mesmo motivo de ConflitoDeHorario: as rotas ja'
    traduzem ValueError; esta precisa vir antes no except pra ter detail proprio.
    """

    def __init__(self):
        super().__init__("professor invalido.")


# Sentinela de "campo nao enviado" no editar_aula: None ja' significa "tirar o
# dono", entao a ausencia precisa de outro valor.
NAO_INFORMADO = object()


def _validar_professor(conn, professor_id):
    """Dono de aula: conta ativa de professor ou admin (papeis, 03/10/2026).

    Admin entra porque o dono do app tambem da' aula (e todas as aulas de antes
    dos papeis sao dele). Coordenacao nao: ela nao entra nas telas de professor.
    """
    if professor_id is None:
        return
    linha = conn.execute(
        "SELECT 1 FROM usuarios WHERE id = ? AND ativo = 1 AND papel IN ('professor','admin')",
        (professor_id,),
    ).fetchone()
    if linha is None:
        raise ProfessorInvalido()


def _validar_hora(valor, campo):
    """Valida e NORMALIZA o horario pra HH:MM com zero a esquerda.

    Normalizar (nao so' validar) importa porque buscar_aula_atual compara
    horarios como texto: "9:00" nunca casaria com o "09:05" do strftime — bug
    real ja visto com turmas em 11/07/2026. strptime aceita digito unico; o
    strftime na saida garante o zero a esquerda.

    O regex antes do strptime existe pra pegar MINUTO de um digito, que o
    strptime aceita calado: "9:5" viraria "09:05" em silencio, e quem digitou
    querendo 9:50 nunca saberia. Hora com um digito ("9:00") segue aceita — e'
    o formato que o banco antigo tem e normalizar era o objetivo. O .strip()
    acompanha cadastrar_turma/cadastrar_materia, que ja toleram espaco em volta.
    """
    if not isinstance(valor, str):
        raise ValueError(f"{campo} deve estar no formato HH:MM (24h), recebido: {valor!r}")
    valor = valor.strip()
    if not _FORMATO_HORA.fullmatch(valor):
        raise ValueError(f"{campo} deve estar no formato HH:MM (24h), recebido: {valor!r}")
    try:
        return datetime.datetime.strptime(valor, "%H:%M").strftime("%H:%M")
    except ValueError:
        # Passou pelo regex mas nao existe no relogio ("25:00", "10:75").
        raise ValueError(f"{campo} deve estar no formato HH:MM (24h), recebido: {valor!r}")


def _validar_campos_aula(dia_semana, hora_inicio, hora_fim):
    """Valida dia e horarios, NORMALIZA os horarios e devolve (inicio, fim).

    Compartilhado por cadastrar e editar pra os dois nunca divergirem. Levanta
    ValueError em dia invalido, horario fora do formato, ou fim <= inicio (aula
    cruzando a meia-noite — impossivel no contexto escolar e invisivel pra busca
    textual de horario).
    """
    # type() em vez de isinstance(): bool e' subclasse de int em Python, entao
    # isinstance(True, int) e' True e 'True in DIAS_SEMANA' casaria com o dia 1,
    # cadastrando aula de segunda-feira pra quem mandou dia_semana=true.
    if type(dia_semana) is not int or dia_semana not in DIAS_SEMANA:
        raise ValueError("dia da semana deve ser um numero de 0 (domingo) a 6 (sabado)")
    hora_inicio = _validar_hora(hora_inicio, "hora_inicio")
    hora_fim = _validar_hora(hora_fim, "hora_fim")
    if hora_fim <= hora_inicio:
        raise ValueError(
            f"hora_fim ({hora_fim}) deve ser depois de hora_inicio ({hora_inicio}) "
            "— aulas nao podem cruzar a meia-noite"
        )
    return hora_inicio, hora_fim


def _conflito_de_horario(conn, sala_id, dia_semana, hora_inicio, hora_fim, ignorar_id=None):
    """Nome da turma cuja aula ocupa a mesma sala+dia com horario sobreposto, ou None.

    A sala vem da TURMA (aulas JOIN turmas). Sobreposicao: inicio_a < fim_b AND
    fim_a > inicio_b — fim exclusivo, entao aulas encostadas (uma termina onde a
    outra comeca) NAO conflitam. ignorar_id exclui a propria aula na edicao.
    """
    consulta = """
        SELECT t.nome AS nome
        FROM aulas a JOIN turmas t ON t.id = a.turma_id
        WHERE t.sala_id = ? AND a.dia_semana = ?
          AND a.hora_inicio < ? AND a.hora_fim > ?
    """
    parametros = [sala_id, dia_semana, hora_fim, hora_inicio]
    if ignorar_id is not None:
        consulta += " AND a.id != ?"
        parametros.append(ignorar_id)
    linha = conn.execute(consulta, parametros).fetchone()
    return linha["nome"] if linha is not None else None


def _validar_materia(conn, materia_id):
    """Garante que a materia existe. Levanta ValueError se nao.

    materia_id None e' valido (aula sem materia atribuida), entao esse caso sai
    sem consultar nada. A checagem explicita existe pra dar erro legivel em vez
    do sqlite3.IntegrityError cru da FK — quem chama (a API) traduz ValueError
    pra 400/404, nao IntegrityError.
    """
    if materia_id is None:
        return
    existe = conn.execute("SELECT 1 FROM materias WHERE id = ?", (materia_id,)).fetchone()
    if existe is None:
        raise ValueError(f"materia id {materia_id} nao cadastrada.")


def cadastrar_aula(turma_id, dia_semana, hora_inicio, hora_fim, materia_id=None, professor_id=None):
    """Cria uma aula (uma faixa da grade da turma). Devolve o id.

    Levanta ValueError se a turma nao existir, dia/horario invalidos, ou fim <=
    inicio; ConflitoDeHorario se a sala/dia ja tiver aula de outra turma no
    intervalo. materia_id opcional (None = aula sem materia atribuida).
    professor_id opcional (None = sem dono, da administracao); ProfessorInvalido
    se nao for conta ativa de professor/admin.
    """
    hora_inicio, hora_fim = _validar_campos_aula(dia_semana, hora_inicio, hora_fim)
    inicializar_banco()
    with get_connection() as conn:
        turma = conn.execute(
            "SELECT sala_id FROM turmas WHERE id = ?", (turma_id,)
        ).fetchone()
        if turma is None:
            raise ValueError(f"turma id {turma_id} nao cadastrada.")
        _validar_materia(conn, materia_id)
        _validar_professor(conn, professor_id)
        conflito = _conflito_de_horario(conn, turma["sala_id"], dia_semana, hora_inicio, hora_fim)
        if conflito is not None:
            raise ConflitoDeHorario(conflito)
        cursor = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim, materia_id, professor_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (turma_id, dia_semana, hora_inicio, hora_fim, materia_id, professor_id),
        )
        return cursor.lastrowid


def editar_aula(id_aula, dia_semana, hora_inicio, hora_fim, materia_id=None,
                professor_id=NAO_INFORMADO):
    """Edita dia/horario/materia de uma aula existente. Devolve o id.

    Mesma validacao do cadastro + conflito ignorando a propria aula. A turma da
    aula (e portanto a sala) nao muda aqui — mover aula de turma nao e' um caso
    do produto. Levanta ValueError se a aula/materia nao existir.

    professor_id: NAO_INFORMADO (padrao) mantem o dono; None tira o dono; um id
    troca (validado como no cadastro). Quem decide se a pessoa PODE trocar o dono
    e' a rota -- professor nunca chega aqui com professor_id.
    """
    hora_inicio, hora_fim = _validar_campos_aula(dia_semana, hora_inicio, hora_fim)
    inicializar_banco()
    with get_connection() as conn:
        aula = conn.execute(
            "SELECT a.turma_id, t.sala_id FROM aulas a JOIN turmas t ON t.id = a.turma_id WHERE a.id = ?",
            (id_aula,),
        ).fetchone()
        if aula is None:
            raise ValueError(f"aula id {id_aula} nao cadastrada.")
        _validar_materia(conn, materia_id)
        if professor_id is not NAO_INFORMADO:
            _validar_professor(conn, professor_id)
        conflito = _conflito_de_horario(
            conn, aula["sala_id"], dia_semana, hora_inicio, hora_fim, ignorar_id=id_aula
        )
        if conflito is not None:
            raise ConflitoDeHorario(conflito)
        conn.execute(
            "UPDATE aulas SET dia_semana = ?, hora_inicio = ?, hora_fim = ?, materia_id = ? WHERE id = ?",
            (dia_semana, hora_inicio, hora_fim, materia_id, id_aula),
        )
        if professor_id is not NAO_INFORMADO:
            conn.execute(
                "UPDATE aulas SET professor_id = ? WHERE id = ?", (professor_id, id_aula)
            )
    return id_aula


def deletar_aula(id_aula):
    """Exclui uma aula. Levanta ValueError se ela nao existir.

    Sessoes que rodaram nessa aula tem o aula_id SOLTO (vira NULL) antes do
    DELETE — sessoes.aula_id tem FK pra aulas(id) e o PRAGMA foreign_keys fica
    ligado, entao sem soltar o vinculo o DELETE estouraria sqlite3.IntegrityError
    e a aula seria impossivel de excluir depois da primeira aula dada.

    A sessao NAO e' apagada: chamada e engajamento sao dado real do que aconteceu
    na sala. Com aula_id NULL, o LEFT JOIN em consultas.py devolve horario/materia
    nulos pra essas sessoes e o site cai no fallback 'so' a turma' (mesmo caminho
    de uma sessao manual sem aula agendada). O vinculo com a turma (sessoes.turma_id)
    continua intacto.
    """
    inicializar_banco()
    with get_connection() as conn:
        existe = conn.execute("SELECT 1 FROM aulas WHERE id = ?", (id_aula,)).fetchone()
        if existe is None:
            raise ValueError(f"aula id {id_aula} nao cadastrada.")
        conn.execute("UPDATE sessoes SET aula_id = NULL WHERE aula_id = ?", (id_aula,))
        conn.execute("DELETE FROM aulas WHERE id = ?", (id_aula,))
