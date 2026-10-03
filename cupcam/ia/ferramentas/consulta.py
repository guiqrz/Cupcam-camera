"""Ferramentas que so' LEEM o banco.

Separadas das de escrita de proposito: leitura roda direto, sem o portao de
confirmacao. Pedir "pode?" pra listar alunos seria ruido, e nada e' gravado.
Se alguma funcao daqui algum dia precisar escrever, ela muda de arquivo.
"""

from cupcam.gestao.turmas import DIAS_SEMANA
from cupcam.gestao import escopo as esc
from cupcam.ia.ferramentas._comum import (
    _sem_acento,
    _texto,
    resolver_turma_por_nome,
    turmas_visiveis,
)
from cupcam.persistencia.banco import get_connection

# Teto de resultados da busca por nome. Uma escola inteira no retorno encheria
# o contexto do modelo e exporia mais nome de aluno do que a pergunta pedia.
_LIMITE_BUSCA = 20


def _listar_turmas(_argumentos):
    """Turmas cadastradas, pro modelo traduzir "3A" no id que o banco usa.

    Tambem serve pra ele responder "essa turma nao existe, as que existem sao
    X e Y" em vez de so' recusar. `sala` entra porque criar_turma precisa dela
    pra avisar de conflito de horario com a grade ja' existente.
    """
    with get_connection() as conn:
        linhas = turmas_visiveis(conn)
    return {
        "ok": True,
        "turmas": [
            {"id": linha["id"], "nome": linha["nome"], "sala": linha["sala_id"]}
            for linha in linhas
        ],
    }


def _listar_alunos(argumentos):
    """Alunos de uma turma, pro professor conferir e pro modelo achar o RA certo."""
    nome_turma = _texto(argumentos.get("turma"))
    if not nome_turma:
        return {"ok": False, "erro": "informe a turma. Não invente o nome dela."}

    turma_id, turma_canonica, erro = resolver_turma_por_nome(
        nome_turma, sala=_texto(argumentos.get("sala"))
    )
    if erro:
        return erro

    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT ra, nome FROM alunos WHERE turma_id = ? ORDER BY nome",
            (turma_id,),
        ).fetchall()

    return {
        "ok": True,
        "turma": turma_canonica,
        "alunos": [{"ra": linha["ra"], "nome": linha["nome"]} for linha in linhas],
    }


def _buscar_aluno(argumentos):
    """Acha aluno por nome parcial ou por RA exato.

    Uma ferramenta em vez de duas ("buscar por nome" e "checar se o RA existe"):
    duas quase iguais fariam o modelo escolher errado, e o RA passado como termo
    responde a mesma pergunta.

    Filtra em Python, nao em SQL, porque o LIKE do SQLite nao ignora acento — e'
    justamente o caso do professor que fala "antonio".
    """
    termo = _texto(argumentos.get("termo"))
    if not termo:
        return {
            "ok": False,
            "erro": "informe o nome ou o RA do aluno que você quer encontrar.",
        }

    alvo = _sem_acento(termo)
    with get_connection() as conn:
        # Papeis: so' alunos das turmas que a conta enxerga.
        ids_visiveis = {linha["id"] for linha in turmas_visiveis(conn)}
        linhas = conn.execute(
            """
            SELECT alunos.ra, alunos.nome, alunos.turma_id, turmas.nome AS turma
            FROM alunos JOIN turmas ON turmas.id = alunos.turma_id
            ORDER BY alunos.nome
            """
        ).fetchall()
    linhas = [linha for linha in linhas if linha["turma_id"] in ids_visiveis]

    achados = [
        {"ra": linha["ra"], "nome": linha["nome"], "turma": linha["turma"]}
        for linha in linhas
        if alvo in _sem_acento(linha["nome"]) or alvo == linha["ra"].lower()
    ]

    resposta = {"ok": True, "alunos": achados[:_LIMITE_BUSCA]}
    if len(achados) > 1:
        # O modelo precisa PERGUNTAR qual, nunca escolher: editar o aluno errado
        # so' apareceria semanas depois, na chamada.
        resposta["aviso"] = (
            "mais de um aluno bate com esse termo. Pergunte ao professor qual "
            "deles é, mostrando o RA e a turma de cada um. Não escolha sozinho."
        )
    return resposta


def _ver_grade(argumentos):
    """Aulas ja' cadastradas na turma, pra nao criar horario que conflita."""
    nome_turma = _texto(argumentos.get("turma"))
    if not nome_turma:
        return {"ok": False, "erro": "informe a turma."}

    turma_id, turma_canonica, erro = resolver_turma_por_nome(
        nome_turma, sala=_texto(argumentos.get("sala"))
    )
    if erro:
        return erro

    # Papeis: o professor ve so' as aulas dele na grade da turma.
    escopo = esc.escopo_atual()
    filtro, parametros = "", (turma_id,)
    if escopo is not None and escopo.e_professor:
        filtro, parametros = " AND aulas.professor_id = ?", (turma_id, escopo.usuario_id)
    with get_connection() as conn:
        linhas = conn.execute(
            """
            SELECT aulas.dia_semana, aulas.hora_inicio, aulas.hora_fim,
                   materias.nome AS materia
            FROM aulas LEFT JOIN materias ON materias.id = aulas.materia_id
            WHERE aulas.turma_id = ?"""
            + filtro
            + """
            ORDER BY aulas.dia_semana, aulas.hora_inicio
            """,
            parametros,
        ).fetchall()

    return {
        "ok": True,
        "turma": turma_canonica,
        "aulas": [
            {
                "dia": DIAS_SEMANA[linha["dia_semana"]],
                "hora_inicio": linha["hora_inicio"],
                "hora_fim": linha["hora_fim"],
                "materia": linha["materia"],
            }
            for linha in linhas
        ],
    }
