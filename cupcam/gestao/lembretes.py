"""Lembretes soltos do professor.

Recado pra si mesmo, sem turma e sem obrigacao de prazo: "levar as provas
impressas", "cobrar o trabalho da 12A". Vivem na tela Minhas Aulas.

Sem prioridade, sem categoria e sem turma DE PROPOSITO — ver o comentario da
tabela em banco.py. A ausencia e' o desenho, nao falta de implementacao.
"""

import contextlib
from datetime import datetime

from cupcam.gestao import escopo as esc
from cupcam.persistencia.banco import get_connection, inicializar_banco

# Sentinela pra distinguir "nao mandou o campo" de "mandou None".
# Sem isto, atualizar(id, feito=True) apagaria a data do lembrete, porque
# data=None seria indistinguivel de data omitida.
#
# PUBLICA (sem underscore) de proposito: a camada web precisa dela pra montar
# a chamada de PATCH. Importar um `_privado` de outro modulo seria quebra de
# encapsulamento — se a rota depende do simbolo, ele faz parte da interface.
NAO_INFORMADO = object()


class TextoVazioError(ValueError):
    """Texto em branco. Vira 422 na camada web."""


class LembreteInexistenteError(ValueError):
    """Lembrete nao encontrado. Vira 404 na camada web."""


def listar(conn=None, escopo=None):
    """Todos os lembretes: abertos primeiro, mais recentes no topo.

    `feito` sai como bool de verdade — o SQLite guarda 0/1, mas quem consome
    (a API e a tela) espera booleano.

    Chama inicializar_banco() antes de ler, como toda funcao de gestao deste
    projeto (turmas, aulas, alunos, materias fazem o mesmo). Nao e' zelo: a API
    NAO roda migracao ao subir, entao num banco que existe desde antes desta
    tabela o SELECT quebraria com "no such table" — foi exatamente o que
    aconteceu no cupcam.db real em 13/08/2026. A leitura precisa disso tanto
    quanto a escrita, e mais cedo: listar e' a PRIMEIRA coisa que a tela chama.

    `escopo` (papeis, 03/10/2026): so' os lembretes de quem pede. None = todos.
    """
    inicializar_banco()
    onde, parametros = "", ()
    if escopo is not None:
        clausula, parametros = esc.filtro_do_criador(escopo)
        onde = "WHERE " + clausula + " "
    # conn de fora reusa a conexao de quem chamou: com o banco na nuvem cada
    # conexao custa uma viagem de rede (~2s medidos), e /visao-geral abria tres
    # pra montar uma tela so'.
    gerenciador = get_connection() if conn is None else contextlib.nullcontext(conn)
    with gerenciador as conn:
        linhas = conn.execute(
            "SELECT id, texto, data, feito, criado_em FROM lembretes "
            + onde
            + "ORDER BY feito ASC, criado_em DESC",
            parametros,
        ).fetchall()
    lembretes = []
    for linha in linhas:
        lembrete = dict(linha)
        lembrete["feito"] = bool(lembrete["feito"])
        lembretes.append(lembrete)
    return lembretes


def criar(texto, data=None, professor_id=None):
    """Cria um lembrete e devolve o id. Texto em branco e' recusado.

    `professor_id`: quem criou (qualquer papel). None = sem dono (da administracao).
    """
    inicializar_banco()
    texto_limpo = texto.strip()
    if not texto_limpo:
        raise TextoVazioError("escreva o lembrete antes de salvar.")

    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO lembretes (texto, data, feito, criado_em, professor_id) "
            "VALUES (?, ?, 0, ?, ?)",
            (texto_limpo, data, datetime.now().isoformat(timespec="seconds"), professor_id),
        )
        return cursor.lastrowid


def atualizar(lembrete_id, texto=None, data=NAO_INFORMADO, feito=None):
    """Altera SO' os campos informados (semantica de PATCH, nao de PUT).

    A diferenca importa: marcar como feito manda so' `feito=True` e nao pode
    limpar texto nem data. Por isso `data` usa sentinela — passar None de
    proposito APAGA a data, omitir mantem a que estava.
    """
    inicializar_banco()
    campos = []
    valores = []

    if texto is not None:
        texto_limpo = texto.strip()
        if not texto_limpo:
            raise TextoVazioError("o lembrete nao pode ficar sem texto.")
        campos.append("texto = ?")
        valores.append(texto_limpo)

    if data is not NAO_INFORMADO:
        campos.append("data = ?")
        valores.append(data)

    if feito is not None:
        campos.append("feito = ?")
        valores.append(1 if feito else 0)

    with get_connection() as conn:
        existe = conn.execute(
            "SELECT id FROM lembretes WHERE id = ?", (lembrete_id,)
        ).fetchone()
        if existe is None:
            raise LembreteInexistenteError(f"lembrete {lembrete_id} nao existe.")

        # Nada informado: a chamada e' um no-op legitimo, nao um erro.
        if not campos:
            return

        valores.append(lembrete_id)
        conn.execute(
            f"UPDATE lembretes SET {', '.join(campos)} WHERE id = ?", valores
        )


def remover(lembrete_id):
    """Apaga o lembrete. Devolve True se havia algo pra apagar."""
    inicializar_banco()
    with get_connection() as conn:
        cursor = conn.execute("DELETE FROM lembretes WHERE id = ?", (lembrete_id,))
        return cursor.rowcount > 0
