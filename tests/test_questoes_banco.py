"""Tabelas do banco de questoes e das listas de exercicios (27/09/2026)."""

import cupcam.persistencia.banco as banco
from cupcam.persistencia.sincronizacao import tabelas as sincronizacao

TABELAS = ("questoes", "questao_assuntos", "questao_imagens", "listas_exercicios")


def _colunas(conn, tabela):
    return {l["name"] for l in conn.execute(f"PRAGMA table_info({tabela})").fetchall()}


def test_banco_novo_nasce_com_as_tabelas(banco_temporario):
    with banco.get_connection() as conn:
        for tabela in TABELAS:
            assert _colunas(conn, tabela), tabela
        assert "lista_exercicios_id" in _colunas(conn, "conversa_mensagens")
        assert {"vestibular", "ano", "numero", "enunciado", "alternativas", "gabarito",
                "fonte_dataset", "etiquetada_em", "materia", "area"} <= _colunas(conn, "questoes")


def test_migracao_em_banco_antigo_e_idempotente(banco_temporario):
    with banco.get_connection() as conn:
        for tabela in TABELAS:
            conn.execute(f"DROP TABLE {tabela}")
        banco._migrar_banco_de_questoes(conn)
        banco._migrar_banco_de_questoes(conn)
        for tabela in TABELAS:
            assert _colunas(conn, tabela), tabela
        assert "lista_exercicios_id" in _colunas(conn, "conversa_mensagens")


def test_migracao_fica_na_24a_posicao():
    # Era a ultima ate' 29/09/2026; a dos planos de aula entrou depois dela.
    assert banco._MIGRACOES[23] is banco._migrar_banco_de_questoes


def test_questao_repetida_na_origem_e_barrada(banco_temporario):
    linha = ("enem", 2019, 142, "t", "[]", "A", "enem.dev", "2026-09-27T10:00:00")
    sql = ("INSERT INTO questoes (vestibular, ano, numero, enunciado, alternativas, "
           "gabarito, fonte_dataset, importada_em) VALUES (?,?,?,?,?,?,?,?)")
    with banco.get_connection() as conn:
        conn.execute(sql, linha)
    import sqlite3
    try:
        with banco.get_connection() as conn:
            conn.execute(sql, linha)
        assert False, "deveria ter barrado a duplicata"
    except sqlite3.IntegrityError:
        pass


def test_tabelas_novas_sao_so_da_nuvem():
    for tabela in TABELAS:
        assert tabela in sincronizacao.TABELAS_SO_DA_NUVEM
        assert tabela not in sincronizacao.ORDEM_PAI_FILHO


def test_todas_as_tabelas_continuam_cobertas_pelo_sync(banco_temporario):
    with banco.get_connection() as conn:
        assert sincronizacao.verificar_cobertura_das_tabelas(conn) == []
