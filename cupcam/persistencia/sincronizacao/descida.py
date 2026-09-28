"""Nuvem -> notebook, antes de a camera comecar a aula.

POR QUE: o site grava cadastro (turma, aluno, rosto, aula, agenda...) direto no
Turso. Sem descer, o notebook grava a aula com uma copia velha — aluno
cadastrado pelo site nao era reconhecido (reconhecedor.py le
faces_cadastradas LOCAL).

Regras (spec 2026-09-27-sync-sem-apagar-a-nuvem, 6.1):
- tabelas do site: a nuvem substitui o local inteiro;
- tabelas com arquivo: so' baixa o conteudo do id que o notebook nao tem;
- sessoes: substitui so' as linhas que JA' estao na nuvem. Sessao que ainda
  nao subiu fica intocada;
- chamada e conteudos_aula: desce SO' o que o site e' dono dentro delas —
  chamada com confirmado_professor = 1, conteudo com editado_em preenchido —
  substituindo a linha local da mesma chave natural. O resto fica como esta'
  no notebook, que e' dono dele (revisao final, F2: aulas coladas, o
  pos_sessao da aula anterior grava conteudo DEPOIS da subida do inicio da
  camera; "apaga tudo da sessao e regrava a nuvem" perdia esse conteudo);
- so' SELECT na nuvem. Nunca escreve la'.
"""

import json

from cupcam.persistencia.sincronizacao.acumulador import ler_em_lote
from cupcam.persistencia.sincronizacao.tabelas import (
    TABELAS_COM_ARQUIVO,
    TABELAS_DE_DONO_DUPLO,
    TABELAS_DO_SITE,
    colunas_da_tabela,
    tabelas_do_banco,
)

# Dono duplo por linha: so' desce a linha que o SITE mexeu, casada pela chave
# natural. A que o site nao mexeu e' da camera — a do notebook e' a mais nova.
# {tabela: (filtro na nuvem, chave natural)}.
_SO_O_QUE_O_SITE_MEXEU = {
    "chamada": ("confirmado_professor = 1", ("sessao_id", "aluno_ra")),
    "conteudos_aula": ("editado_em IS NOT NULL", ("sessao_id",)),
}

# Casam pela chave natural, nunca pelo id: chamada e conteudo nascem dos dois
# lados com autoincremento, e os ids podem colidir (spec 6.4).
_DESCEM_SEM_ID = frozenset(_SO_O_QUE_O_SITE_MEXEU)


def descer(conn_local, conn_nuvem):
    """Traz o que o site pode ter mudado. Devolve {tabela: linhas gravadas}."""
    presentes = tabelas_do_banco(conn_local)
    inteiras = [
        t
        for t in TABELAS_DO_SITE + TABELAS_DE_DONO_DUPLO
        if t in presentes and t not in TABELAS_COM_ARQUIVO
    ]
    com_arquivo = [t for t in TABELAS_DO_SITE if t in presentes and t in TABELAS_COM_ARQUIVO]

    # UMA viagem pra tudo (medido 27/09/2026: 1,3-2,0s contra 31,9s uma a uma).
    consultas = [(_selecionar(t), ()) for t in inteiras]
    consultas += [('SELECT id FROM "{}"'.format(t), ()) for t in com_arquivo]
    resultados = ler_em_lote(conn_nuvem, consultas)

    da_nuvem = dict(zip(inteiras, resultados[: len(inteiras)]))
    ids_na_nuvem = {
        tabela: {linha[0] for linha in linhas}
        for tabela, (_, linhas) in zip(com_arquivo, resultados[len(inteiras) :])
    }
    arquivos_novos = _baixar_arquivos_novos(conn_local, conn_nuvem, ids_na_nuvem)

    operacoes, contagem = _montar_operacoes(conn_local, da_nuvem, ids_na_nuvem, arquivos_novos)
    _gravar_no_local(conn_local, operacoes)
    return contagem


def _selecionar(tabela):
    """SELECT da descida: inteiro, ou so' as linhas que o site mexeu."""
    sql = 'SELECT * FROM "{}"'.format(tabela)
    if tabela in _SO_O_QUE_O_SITE_MEXEU:
        sql += " WHERE " + _SO_O_QUE_O_SITE_MEXEU[tabela][0]
    return sql


def _baixar_arquivos_novos(conn_local, conn_nuvem, ids_na_nuvem):
    """{tabela: (colunas, linhas)} so' dos ids que o notebook nao tem. Uma viagem, ou nenhuma."""
    pedidos = []
    for tabela, ids in ids_na_nuvem.items():
        locais = {linha[0] for linha in conn_local.execute('SELECT id FROM "{}"'.format(tabela))}
        novos = sorted(ids - locais)
        if novos:
            pedidos.append((tabela, novos))
    if not pedidos:
        return {}

    consultas = [
        (
            'SELECT * FROM "{}" WHERE id IN ({})'.format(tabela, ", ".join("?" for _ in ids)),
            tuple(ids),
        )
        for tabela, ids in pedidos
    ]
    resultados = ler_em_lote(conn_nuvem, consultas)
    return {tabela: resultado for (tabela, _), resultado in zip(pedidos, resultados)}


def _montar_operacoes(conn_local, da_nuvem, ids_na_nuvem, arquivos_novos):
    """Lista de (sql, parametros, executemany?) + contagem por tabela.

    Limpeza FILHO -> PAI, insercao PAI -> FILHO. Com as chaves estrangeiras
    desligadas durante a gravacao a ordem nao e' exigida, mas mantida: se um
    dia alguem ligar as chaves, nada quebra.
    """
    ordem = [t for t in TABELAS_DO_SITE + TABELAS_DE_DONO_DUPLO if t in da_nuvem or t in ids_na_nuvem]
    sessoes_na_nuvem = json.dumps(
        [linha[0] for linha in da_nuvem["sessoes"][1]] if "sessoes" in da_nuvem else []
    )

    operacoes = []
    for tabela in reversed(ordem):
        if tabela in ids_na_nuvem:
            operacoes.append(
                (
                    'DELETE FROM "{}" WHERE id NOT IN (SELECT value FROM json_each(?))'.format(tabela),
                    (json.dumps(sorted(ids_na_nuvem[tabela])),),
                    False,
                )
            )
        elif tabela == "sessoes":
            operacoes.append(
                ("DELETE FROM sessoes WHERE id IN (SELECT value FROM json_each(?))", (sessoes_na_nuvem,), False)
            )
        elif tabela in _SO_O_QUE_O_SITE_MEXEU:
            # So' a linha local que a da nuvem vai substituir, pela chave
            # natural. executemany: o indice idx_chamada_sessao_aluno (e o
            # UNIQUE de conteudos_aula.sessao_id) tornam cada DELETE pontual.
            colunas, linhas = da_nuvem[tabela]
            chave = _SO_O_QUE_O_SITE_MEXEU[tabela][1]
            posicoes = [colunas.index(c) for c in chave]
            if linhas:
                operacoes.append(
                    (
                        'DELETE FROM "{}" WHERE {}'.format(
                            tabela, " AND ".join('"{}" = ?'.format(c) for c in chave)
                        ),
                        [tuple(linha[i] for i in posicoes) for linha in linhas],
                        True,
                    )
                )
        else:
            operacoes.append(('DELETE FROM "{}"'.format(tabela), (), False))

    contagem = {}
    for tabela in ordem:
        colunas, linhas = arquivos_novos.get(tabela, ([], [])) if tabela in ids_na_nuvem else da_nuvem[tabela]
        contagem[tabela] = len(linhas)
        if linhas:
            operacoes.append(_insercao(conn_local, tabela, colunas, linhas))
    return operacoes, contagem


def _insercao(conn_local, tabela, colunas_nuvem, linhas):
    """INSERT so' das colunas que existem dos DOIS lados.

    Uma migracao pode ter rodado na nuvem e ainda nao no notebook (ou o
    contrario). Inserir a coluna que o local nao conhece quebraria a descida
    inteira por causa de um dado que a camera nem usa.
    """
    locais = set(colunas_da_tabela(conn_local, tabela))
    usadas = [
        c for c in colunas_nuvem if c in locais and not (tabela in _DESCEM_SEM_ID and c == "id")
    ]
    posicoes = [colunas_nuvem.index(c) for c in usadas]
    sql = 'INSERT INTO "{}" ({}) VALUES ({})'.format(
        tabela, ", ".join('"{}"'.format(c) for c in usadas), ", ".join("?" for _ in usadas)
    )
    return sql, [tuple(linha[i] for i in posicoes) for linha in linhas], True


def _gravar_no_local(conn, operacoes):
    """Aplica tudo numa transacao: ou o notebook fica com a copia nova inteira, ou com a velha.

    Chaves estrangeiras DESLIGADAS durante a gravacao, de proposito: uma sessao
    pendente pode ter chamada de um aluno que o site apagou. Com as chaves
    ligadas, apagar esse aluno do local derrubaria a descida — e a aula nao
    teria cadastro atualizado por causa de uma linha que a subida ja' sabe
    pular. O PRAGMA so' muda fora de transacao, dai' o commit antes.
    """
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("SAVEPOINT descida")
        try:
            for sql, parametros, varias in operacoes:
                if varias:
                    conn.executemany(sql, parametros)
                else:
                    conn.execute(sql, parametros)
        except BaseException:
            conn.execute("ROLLBACK TO descida")
            conn.execute("RELEASE descida")
            raise
        conn.execute("RELEASE descida")
        conn.commit()
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
