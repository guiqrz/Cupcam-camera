"""Ferramentas que so' LEEM o banco.

Separadas das de escrita de proposito: leitura roda direto, sem o portao de
confirmacao. Pedir "pode?" pra listar alunos seria ruido, e nada e' gravado.
Se alguma funcao daqui algum dia precisar escrever, ela muda de arquivo.
"""

import unicodedata

from cupcam.gestao.turmas import DIAS_SEMANA
from cupcam.ia.ferramentas._comum import _buscar_turma_por_nome, _texto
from cupcam.persistencia.banco import get_connection

# Teto de resultados da busca por nome. Uma escola inteira no retorno encheria
# o contexto do modelo e exporia mais nome de aluno do que a pergunta pedia.
_LIMITE_BUSCA = 20


def _sem_acento(texto):
    """Normaliza pra busca: o professor fala "antonio" e o banco tem "Antônio"."""
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).lower()


def _listar_turmas(_argumentos):
    """Turmas cadastradas, pro modelo traduzir "3A" no id que o banco usa.

    Tambem serve pra ele responder "essa turma nao existe, as que existem sao
    X e Y" em vez de so' recusar. `sala` entra porque criar_turma precisa dela
    pra avisar de conflito de horario com a grade ja' existente.
    """
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT id, nome, sala_id FROM turmas ORDER BY nome"
        ).fetchall()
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

    turma_id = _buscar_turma_por_nome(nome_turma)
    if turma_id is None:
        return {
            "ok": False,
            "erro": (
                f"a turma {nome_turma!r} não está cadastrada. Use listar_turmas "
                "para ver as que existem."
            ),
        }

    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT ra, nome FROM alunos WHERE turma_id = ? ORDER BY nome",
            (turma_id,),
        ).fetchall()

    return {
        "ok": True,
        "turma": nome_turma,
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
        linhas = conn.execute(
            """
            SELECT alunos.ra, alunos.nome, turmas.nome AS turma
            FROM alunos JOIN turmas ON turmas.id = alunos.turma_id
            ORDER BY alunos.nome
            """
        ).fetchall()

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

    turma_id = _buscar_turma_por_nome(nome_turma)
    if turma_id is None:
        return {
            "ok": False,
            "erro": f"a turma {nome_turma!r} não está cadastrada.",
        }

    with get_connection() as conn:
        linhas = conn.execute(
            """
            SELECT aulas.dia_semana, aulas.hora_inicio, aulas.hora_fim,
                   materias.nome AS materia
            FROM aulas LEFT JOIN materias ON materias.id = aulas.materia_id
            WHERE aulas.turma_id = ?
            ORDER BY aulas.dia_semana, aulas.hora_inicio
            """,
            (turma_id,),
        ).fetchall()

    return {
        "ok": True,
        "turma": nome_turma,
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
