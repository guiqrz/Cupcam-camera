import pytest

from apoio_sincronizacao import NuvemQueContaViagens, banco_completo, popular_cadastro
from cupcam.persistencia.sincronizacao.acumulador import (
    Acumulador,
    enfileirar_upsert,
    ler_em_lote,
)
from cupcam.persistencia.sincronizacao.erros import ErroDeSincronizacao


def test_ler_em_lote_contra_sqlite_devolve_colunas_e_linhas():
    conn = banco_completo()
    popular_cadastro(conn)
    [(colunas, linhas), (_, vazias)] = ler_em_lote(
        conn, [("SELECT ra, nome FROM alunos", ()), ("SELECT id FROM lembretes", ())]
    )
    assert colunas == ["ra", "nome"]
    assert linhas == [("RA1", "Ana")]
    assert vazias == []


def test_ler_em_lote_contra_o_turso_e_uma_viagem_so_e_decodifica_blob():
    interno = banco_completo()
    popular_cadastro(interno)
    nuvem = NuvemQueContaViagens(interno)

    resultados = ler_em_lote(
        nuvem,
        [
            ("SELECT embedding FROM faces_cadastradas", ()),
            ("SELECT nome FROM turmas WHERE id = ?", (1,)),
        ],
    )

    assert nuvem.viagens == 1
    assert resultados[0][1] == [(b"\x01",)]
    assert resultados[1][1] == [("8A",)]


def test_upsert_insere_e_atualiza_so_as_colunas_pedidas():
    conn = banco_completo()
    popular_cadastro(conn)
    conn.execute(
        "INSERT INTO sessoes (id, turma_id, aula_id, iniciada_em) VALUES (1, 1, NULL, '2026-09-28 14:00:00')"
    )
    acumulador = Acumulador(conn)

    enfileirar_upsert(
        acumulador,
        "sessoes",
        ["id", "turma_id", "aula_id", "iniciada_em", "encerrada_em"],
        [(1, 1, 1, "2026-09-28 14:00:00", "2026-09-28 15:00:00"), (2, 1, 1, "2026-09-29 14:00:00", None)],
        chave=("id",),
        atualizar=("encerrada_em",),
    )

    linhas = conn.execute("SELECT id, aula_id, encerrada_em FROM sessoes ORDER BY id").fetchall()
    assert [tuple(l) for l in linhas] == [(1, None, "2026-09-28 15:00:00"), (2, 1, None)]


def test_upsert_respeita_a_condicao_so_se():
    conn = banco_completo()
    popular_cadastro(conn)
    conn.execute("INSERT INTO sessoes (id, turma_id, iniciada_em) VALUES (1, 1, 'x')")
    conn.execute(
        "INSERT INTO conteudos_aula (sessao_id, resumo, fonte, gerado_em, editado_em)"
        " VALUES (1, 'do professor', 'transcricao', 'x', '2026-09-28 16:00:00')"
    )
    enfileirar_upsert(
        Acumulador(conn),
        "conteudos_aula",
        ["sessao_id", "resumo", "fonte", "gerado_em"],
        [(1, "da IA", "transcricao", "y")],
        chave=("sessao_id",),
        so_se="conteudos_aula.editado_em IS NULL",
    )
    assert conn.execute("SELECT resumo FROM conteudos_aula").fetchone()[0] == "do professor"


def test_upsert_carrega_varias_linhas_por_statement():
    conn = banco_completo()
    nuvem = NuvemQueContaViagens(conn)
    acumulador = Acumulador(nuvem)
    linhas = [(i, "sala", "t", 1.0, "{}") for i in range(1, 251)]

    enfileirar_upsert(
        acumulador,
        "engajamento",
        ["id", "sala_id", "registrado_em", "media_pessoas_por_frame", "percentuais_json"],
        linhas,
        chave=("id",),
    )
    acumulador.enviar()

    assert nuvem.viagens == 1
    assert len([c for c in nuvem.comandos if c.startswith("INSERT")]) == 2  # 200 + 50
    assert conn.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 250


def test_upsert_recusa_tabela_do_login():
    conn = banco_completo()
    with pytest.raises(ErroDeSincronizacao):
        enfileirar_upsert(Acumulador(conn), "usuarios", ["id"], [(1,)], chave=("id",))
