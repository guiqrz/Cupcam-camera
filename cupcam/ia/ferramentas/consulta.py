"""Ferramentas que so' LEEM o banco.

Separadas das de escrita de proposito: leitura roda direto, sem o portao de
confirmacao. Pedir "pode?" pra listar alunos seria ruido, e nada e' gravado.
Se alguma funcao daqui algum dia precisar escrever, ela muda de arquivo.
"""

from cupcam.persistencia.banco import get_connection


def _listar_turmas(_argumentos):
    """Turmas cadastradas, pro modelo traduzir "3A" no id que o banco usa.

    Tambem serve pra ele responder "essa turma nao existe, as que existem sao
    X e Y" em vez de so' recusar.
    """
    with get_connection() as conn:
        linhas = conn.execute("SELECT id, nome FROM turmas ORDER BY nome").fetchall()
    return {
        "ok": True,
        "turmas": [{"id": linha["id"], "nome": linha["nome"]} for linha in linhas],
    }
