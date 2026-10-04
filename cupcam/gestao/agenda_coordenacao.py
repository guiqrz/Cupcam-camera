"""Agenda da coordenacao (subprojetos B+C, 03/10/2026).

A grade da escola em formato de semana, com filtro por professor e por turma.
So' horario, turma, materia e professor -- nunca plano, anexo, conteudo ou
sessao: decisao do usuario, a coordenacao nao entra nas telas do professor.

Sem parametro de semana: `aulas` e' uma grade que se repete (so' dia_semana),
entao toda semana e' igual. Navegar entre semanas nao mudaria nada.
"""

from cupcam.persistencia.banco import get_connection

# Nome de exibicao de uma conta: o nome, ou o email quando ela ainda nao tem
# nome (conta nova do subprojeto A nasce com nome '').
_NOME_DA_CONTA = "COALESCE(NULLIF(u.nome, ''), u.email)"

_CAMPOS_DA_AULA = (
    "id", "turma_id", "turma", "materia_id", "materia", "cor",
    "professor_id", "professor", "dia_semana", "hora_inicio", "hora_fim",
)


def montar_agenda_da_coordenacao(professor_id=None, turma_id=None):
    """{"aulas": [...]} da escola inteira, ordenadas por dia, hora e turma.

    `professor_id`/`turma_id` filtram (combinaveis). Aula sem professor vem com
    professor_id e professor None.
    """
    filtros, parametros = [], []
    if professor_id is not None:
        filtros.append("a.professor_id = ?")
        parametros.append(professor_id)
    if turma_id is not None:
        filtros.append("a.turma_id = ?")
        parametros.append(turma_id)
    onde = (" WHERE " + " AND ".join(filtros)) if filtros else ""
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT a.id, a.turma_id, t.nome AS turma, a.materia_id, m.nome AS materia, "
            f"m.cor AS cor, a.professor_id, {_NOME_DA_CONTA} AS professor, "
            "a.dia_semana, a.hora_inicio, a.hora_fim "
            "FROM aulas a "
            "JOIN turmas t ON t.id = a.turma_id "
            "LEFT JOIN materias m ON m.id = a.materia_id "
            "LEFT JOIN usuarios u ON u.id = a.professor_id"
            + onde
            + " ORDER BY a.dia_semana, a.hora_inicio, t.nome",
            parametros,
        ).fetchall()
    return {"aulas": [{campo: linha[campo] for campo in _CAMPOS_DA_AULA} for linha in linhas]}


def listar_professores():
    """Quem pode ser dono de aula: contas ativas de professor ou admin.

    [{id, nome, papel}], nome de exibicao (nome ou email), em ordem alfabetica.
    """
    with get_connection() as conn:
        linhas = conn.execute(
            f"SELECT u.id, {_NOME_DA_CONTA} AS nome, u.papel FROM usuarios u "
            "WHERE u.ativo = 1 AND u.papel IN ('professor','admin') "
            f"ORDER BY lower({_NOME_DA_CONTA})"
        ).fetchall()
    return [{"id": l["id"], "nome": l["nome"], "papel": l["papel"]} for l in linhas]


def nomes_dos_professores(ids):
    """{id: nome de exibicao} das contas pedidas (pra grade da coordenacao)."""
    ids = sorted({i for i in ids if i is not None})
    if not ids:
        return {}
    marcas = ",".join("?" for _ in ids)
    with get_connection() as conn:
        linhas = conn.execute(
            f"SELECT u.id, {_NOME_DA_CONTA} AS nome FROM usuarios u WHERE u.id IN ({marcas})",
            ids,
        ).fetchall()
    return {l["id"]: l["nome"] for l in linhas}


def com_professor(aulas):
    """As aulas da grade com `professor_id` e `professor` (nome) acrescentados.

    Pra grade da tela Coordenacao, onde se escolhe o dono de cada aula. Nao mexe
    no SELECT compartilhado da grade (consultas._SELECT_DA_GRADE): a agenda do
    professor/admin continua recebendo exatamente o mesmo dict de antes.
    """
    if not aulas:
        return aulas
    ids = [aula["id"] for aula in aulas]
    marcas = ",".join("?" for _ in ids)
    with get_connection() as conn:
        donos = {
            l["id"]: l["professor_id"]
            for l in conn.execute(
                f"SELECT id, professor_id FROM aulas WHERE id IN ({marcas})", ids
            ).fetchall()
        }
    nomes = nomes_dos_professores(donos.values())
    return [
        {**aula, "professor_id": donos.get(aula["id"]), "professor": nomes.get(donos.get(aula["id"]))}
        for aula in aulas
    ]


# Campos da grade que sao PREPARACAO do professor (plano e material do
# encontro). A coordenacao nao os recebe -- ver sem_conteudo_do_professor.
_CAMPOS_DO_PROFESSOR = ("plano", "tem_anexo", "anexo_eh_link")


def sem_conteudo_do_professor(aula):
    """A aula da grade sem plano nem anexo (pra resposta da coordenacao)."""
    return {
        campo: valor
        for campo, valor in aula.items()
        if campo not in _CAMPOS_DO_PROFESSOR and not campo.startswith("anexo_")
    }
