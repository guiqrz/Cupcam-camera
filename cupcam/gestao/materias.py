from cupcam.persistencia.banco import get_connection, inicializar_banco


class MateriaEmUso(ValueError):
    """Materia esta vinculada a uma ou mais aulas — nao pode ser excluida assim.

    Excluir uma materia em uso desassociaria as aulas em silencio (materia_id
    apontando pra id que sumiu, ou tendo que virar NULL). Bloquear obriga o
    usuario a trocar/remover a materia das aulas antes — decisao consciente da
    spec (excluir materia em uso -> 409)."""

    def __init__(self, nome, total):
        self.nome = nome
        self.total = total
        super().__init__(f"a materia '{nome}' esta em uso por {total} aula(s).")


def _validar_nome(nome):
    """Normaliza e valida o nome da materia. Levanta ValueError se vazio."""
    nome = (nome or "").strip()
    if not nome:
        raise ValueError("o nome da materia nao pode ser vazio.")
    return nome


def _materia_duplicada(conn, nome, ignorar_id=None):
    """Devolve o nome ja cadastrado que colide (case-insensitive) com `nome`,
    ou None se nao ha colisao.

    O schema nao tem UNIQUE em materias.nome (decisao consciente pra nao exigir
    outra migracao — ver banco.py), entao o bloqueio de duplicata mora aqui,
    igual _conflito_de_horario faz pra turmas. LOWER() nas duas pontas torna a
    comparacao case-insensitive ("Biologia" e "biologia" colidem). ignorar_id
    exclui a propria materia do teste, pra editar_materia nao rejeitar renomear
    "Biolgia" -> "Biologia" nem manter o nome atual.
    """
    consulta = "SELECT nome FROM materias WHERE LOWER(nome) = LOWER(?)"
    parametros = [nome]
    if ignorar_id is not None:
        consulta += " AND id != ?"
        parametros.append(ignorar_id)
    linha = conn.execute(consulta, parametros).fetchone()
    return linha["nome"] if linha is not None else None


def cadastrar_materia(nome):
    """Cadastra uma materia nova. Devolve o id.

    Levanta ValueError se o nome for vazio ou se ja existir materia com esse
    nome (comparacao case-insensitive — "Biologia" e "biologia" sao a mesma)."""
    nome = _validar_nome(nome)
    inicializar_banco()
    with get_connection() as conn:
        duplicada = _materia_duplicada(conn, nome)
        if duplicada is not None:
            raise ValueError(f"ja existe uma materia chamada '{duplicada}'.")
        cursor = conn.execute("INSERT INTO materias (nome) VALUES (?)", (nome,))
        return cursor.lastrowid


def editar_materia(id_materia, nome):
    """Renomeia uma materia existente. Devolve o nome novo.

    Levanta ValueError se a materia nao existir, o nome for vazio, ou se outra
    materia ja tiver esse nome (case-insensitive) — a propria materia sendo
    editada e' excluida dessa checagem, entao manter o nome atual (ou so'
    corrigir a grafia) funciona normalmente."""
    nome = _validar_nome(nome)
    inicializar_banco()
    with get_connection() as conn:
        existe = conn.execute("SELECT 1 FROM materias WHERE id = ?", (id_materia,)).fetchone()
        if existe is None:
            raise ValueError(f"materia id {id_materia} nao cadastrada.")
        duplicada = _materia_duplicada(conn, nome, ignorar_id=id_materia)
        if duplicada is not None:
            raise ValueError(f"ja existe uma materia chamada '{duplicada}'.")
        conn.execute("UPDATE materias SET nome = ? WHERE id = ?", (nome, id_materia))
    return nome


def deletar_materia(id_materia):
    """Exclui uma materia SE nenhuma aula a usa. Devolve o nome da materia.

    Levanta ValueError se a materia nao existir; MateriaEmUso se houver aula
    vinculada (materia_id apontando pra ela)."""
    inicializar_banco()
    with get_connection() as conn:
        materia = conn.execute("SELECT nome FROM materias WHERE id = ?", (id_materia,)).fetchone()
        if materia is None:
            raise ValueError(f"materia id {id_materia} nao cadastrada.")
        total = conn.execute(
            "SELECT COUNT(*) AS total FROM aulas WHERE materia_id = ?", (id_materia,)
        ).fetchone()["total"]
        if total > 0:
            raise MateriaEmUso(materia["nome"], total)
        conn.execute("DELETE FROM materias WHERE id = ?", (id_materia,))
    return materia["nome"]
