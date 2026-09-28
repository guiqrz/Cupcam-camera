"""Marca d'agua do engajamento: sobe so' as linhas novas.

POR QUE (medido 21/08/2026): engajamento tinha 4.911 das 5.798 linhas do banco,
e uma aula de 2 minutos acrescenta ~93. Reenviar tudo custava 36,4s por ciclo.

So' vale aqui porque engajamento cumpre as tres exigencias: id autoincremento,
append-only de verdade, e nenhuma chave estrangeira. E' tambem a UNICA tabela
em que a subida ainda pode apagar tudo na nuvem (quando o espelho diverge):
so' o notebook escreve nela (spec, secao 4).
"""

from cupcam.persistencia.sincronizacao.acumulador import enfileirar_upsert

TABELA = "engajamento"

# A marca mora NA NUVEM porque descreve o estado DELA: se o banco da nuvem for
# apagado, a marca some junto e tudo volta a subir.
SQL_TABELA_DE_MARCAS = """
CREATE TABLE IF NOT EXISTS sincronizacao_marcas (
    tabela TEXT PRIMARY KEY,
    ultimo_id INTEGER NOT NULL
)
"""


def enfileirar_engajamento(conn_local, conn_nuvem, acumulador):
    """Enfileira o que falta do engajamento. Devolve quantas linhas vao subir."""
    conn_nuvem.execute(SQL_TABELA_DE_MARCAS)
    marca = _ler_marca(conn_nuvem)
    confere = _espelho_confere(conn_local, conn_nuvem, marca)

    if confere:
        colunas, linhas = _ler_local(conn_local, marca)
    else:
        acumulador.adicionar('DELETE FROM "{}"'.format(TABELA))
        colunas, linhas = _ler_local(conn_local, 0)

    enfileirar_upsert(acumulador, TABELA, colunas, linhas, chave=("id",))
    if linhas:
        _gravar_marca(acumulador, max(linha[colunas.index("id")] for linha in linhas))
    elif not confere:
        _gravar_marca(acumulador, 0)
    return len(linhas)


def _ler_local(conn_local, desde_id):
    cursor = conn_local.execute(
        'SELECT * FROM "{}" WHERE id > ? ORDER BY id'.format(TABELA), (desde_id,)
    )
    return [d[0] for d in cursor.description], [tuple(l) for l in cursor.fetchall()]


def _ler_marca(conn_nuvem):
    """Sem try de proposito: a tabela acabou de ser criada (IF NOT EXISTS), entao
    erro aqui e' rede/servidor, nunca "sem marca". Engolido, ele virava marca
    zero -> espelho "divergente" -> DELETE da tabela inteira + reenvio. Deixar
    subir faz a subida desfazer e a proxima tentar de novo (revisao final, F4).
    """
    linha = conn_nuvem.execute(
        "SELECT ultimo_id FROM sincronizacao_marcas WHERE tabela = ?", (TABELA,)
    ).fetchone()
    return linha[0] if linha else 0


def _contar(conn, ate_id=None):
    if ate_id is None:
        return conn.execute('SELECT COUNT(*) FROM "{}"'.format(TABELA)).fetchone()[0]
    return conn.execute(
        'SELECT COUNT(*) FROM "{}" WHERE id <= ?'.format(TABELA), (ate_id,)
    ).fetchone()[0]


def _espelho_confere(conn_local, conn_nuvem, marca):
    """A nuvem ainda espelha o local ate' a marca?

    Marca zero NAO e' "espelho vazio", e' "nao sei nada": so' segue incremental
    se a nuvem tambem estiver vazia (regressao de 21/08/2026, UNIQUE constraint).
    Contagem divergente = linha antiga apagada no local (privacidade): refaz.

    Erro de leitura NAO e' divergencia: sobe pra quem chamou (ver _ler_marca).
    Sem a tabela engajamento na nuvem, falhar tambem e' o certo — o schema
    dela nao foi criado, e refazer nao conserta isso.
    """
    if not marca:
        return _contar(conn_nuvem) == 0
    return _contar(conn_local, marca) == _contar(conn_nuvem, marca)


def _gravar_marca(acumulador, ultimo_id):
    acumulador.adicionar(
        "INSERT INTO sincronizacao_marcas (tabela, ultimo_id) VALUES (?, ?)"
        " ON CONFLICT(tabela) DO UPDATE SET ultimo_id = excluded.ultimo_id",
        (TABELA, ultimo_id),
    )
