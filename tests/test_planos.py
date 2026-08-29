"""Testes da gestao de plano e anexo de aula (cupcam/gestao/planos.py)."""

import pytest

import cupcam.persistencia.banco as banco
from cupcam.gestao.planos import (
    AulaInexistenteError,
    LinkInvalidoError,
    buscar_anexo,
    definir_plano,
    remover_anexo,
    salvar_anexo,
    salvar_link,
)


def _criar_aula():
    """Turma + aula minimas, o suficiente pras funcoes sob teste."""
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('12A', 'sala_1')"
        )
        turma_id = cursor.lastrowid
        cursor = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) "
            "VALUES (?, 1, '08:00', '09:00')",
            (turma_id,),
        )
        return cursor.lastrowid


def test_definir_plano_grava_o_texto(banco_temporario):
    aula_id = _criar_aula()

    definir_plano(aula_id, "Ciclo da água — começar pelo experimento")

    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT plano FROM aulas WHERE id = ?", (aula_id,)
        ).fetchone()
    assert linha["plano"] == "Ciclo da água — começar pelo experimento"


def test_definir_plano_apara_espacos(banco_temporario):
    """Espaco em volta e' ruido de digitacao, nao conteudo."""
    aula_id = _criar_aula()

    definir_plano(aula_id, "   Revisão pra prova   ")

    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT plano FROM aulas WHERE id = ?", (aula_id,)
        ).fetchone()
    assert linha["plano"] == "Revisão pra prova"


def test_definir_plano_em_aula_inexistente_levanta(banco_temporario):
    with pytest.raises(AulaInexistenteError):
        definir_plano(999, "qualquer coisa")


def test_salvar_anexo_e_buscar_de_volta(banco_temporario):
    aula_id = _criar_aula()

    salvar_anexo(aula_id, "ciclo-agua.pdf", "application/pdf", b"conteudo-pdf")

    anexo = buscar_anexo(aula_id)
    assert anexo["nome"] == "ciclo-agua.pdf"
    assert anexo["tipo"] == "application/pdf"
    assert anexo["tamanho"] == len(b"conteudo-pdf")
    assert anexo["conteudo"] == b"conteudo-pdf"


def test_salvar_anexo_substitui_o_anterior(banco_temporario):
    """Um anexo por aula: o segundo envio troca o primeiro, nao acumula."""
    aula_id = _criar_aula()

    salvar_anexo(aula_id, "velho.pdf", "application/pdf", b"velho")
    salvar_anexo(aula_id, "novo.pdf", "application/pdf", b"novo")

    anexo = buscar_anexo(aula_id)
    assert anexo["nome"] == "novo.pdf"
    with banco.get_connection() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM aula_anexos WHERE aula_id = ?", (aula_id,)
        ).fetchone()
    assert total["n"] == 1


def test_buscar_anexo_inexistente_devolve_none(banco_temporario):
    aula_id = _criar_aula()
    assert buscar_anexo(aula_id) is None


def test_remover_anexo_devolve_se_havia(banco_temporario):
    aula_id = _criar_aula()
    salvar_anexo(aula_id, "a.pdf", "application/pdf", b"abc")

    assert remover_anexo(aula_id) is True
    assert remover_anexo(aula_id) is False
    assert buscar_anexo(aula_id) is None


# --- material como LINK -----------------------------------------------------
#
# Nem todo material do professor e' arquivo (slide no Drive, video, artigo).
# A regra: UM material por aula, arquivo OU link — nunca os dois.


def test_salvar_link_guarda_o_endereco(banco_temporario):
    aula_id = _criar_aula()
    salvar_link(aula_id, "https://docs.exemplo.com/slides", "slides da aula")

    anexo = buscar_anexo(aula_id)
    assert anexo["url"] == "https://docs.exemplo.com/slides"
    assert anexo["nome"] == "slides da aula"
    assert anexo["conteudo"] is None
    # Link nao ocupa bytes: 0 e' o valor honesto.
    assert anexo["tamanho"] == 0


def test_link_sem_nome_cai_no_dominio(banco_temporario):
    aula_id = _criar_aula()
    salvar_link(aula_id, "https://docs.exemplo.com/pasta/arquivo.pdf")
    assert buscar_anexo(aula_id)["nome"] == "docs.exemplo.com"


@pytest.mark.parametrize(
    "url",
    ["javascript:alert(1)", "ftp://x.com", "docs.exemplo.com", "", "   "],
)
def test_link_fora_de_http_e_recusado(banco_temporario, url):
    aula_id = _criar_aula()
    with pytest.raises(LinkInvalidoError):
        salvar_link(aula_id, url)


def test_link_em_aula_inexistente_estoura(banco_temporario):
    with pytest.raises(AulaInexistenteError):
        salvar_link(9999, "https://exemplo.com")


def test_link_substitui_arquivo_e_vice_versa(banco_temporario):
    """UM material por aula: o novo troca o anterior, seja qual for a forma."""
    aula_id = _criar_aula()

    salvar_anexo(aula_id, "prova.pdf", "application/pdf", b"abc")
    salvar_link(aula_id, "https://exemplo.com/slides")
    anexo = buscar_anexo(aula_id)
    assert anexo["url"] == "https://exemplo.com/slides"
    assert anexo["conteudo"] is None

    salvar_anexo(aula_id, "outra.pdf", "application/pdf", b"xyz")
    anexo = buscar_anexo(aula_id)
    assert anexo["url"] is None
    assert anexo["conteudo"] == b"xyz"

    with banco.get_connection() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM aula_anexos WHERE aula_id = ?", (aula_id,)
        ).fetchone()["n"]
    assert total == 1


def test_o_banco_recusa_material_com_arquivo_E_link(banco_temporario):
    import sqlite3

    aula_id = _criar_aula()
    with pytest.raises(sqlite3.IntegrityError):
        with banco.get_connection() as conn:
            conn.execute(
                "INSERT INTO aula_anexos (aula_id, nome, tipo, tamanho, conteudo, url, enviado_em) "
                "VALUES (?, 'x', 'y', 1, ?, ?, '2026-08-29')",
                (aula_id, b"bytes", "https://exemplo.com"),
            )


def test_a_grade_diz_se_o_material_e_link(banco_temporario):
    """`anexo_eh_link` vem pronto do servidor: a tela nao deduz de url != null."""
    from cupcam.persistencia.consultas import listar_aulas_da_turma

    aula_id = _criar_aula()
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "SELECT turma_id FROM aulas WHERE id = ?", (aula_id,)
        ).fetchone()["turma_id"]

    (aula,) = listar_aulas_da_turma(turma_id)
    assert aula["tem_anexo"] is False
    assert aula["anexo_eh_link"] is False

    salvar_link(aula_id, "https://exemplo.com/slides", "slides")
    (aula,) = listar_aulas_da_turma(turma_id)
    assert aula["tem_anexo"] is True
    assert aula["anexo_eh_link"] is True
    assert aula["anexo_url"] == "https://exemplo.com/slides"

    salvar_anexo(aula_id, "prova.pdf", "application/pdf", b"abc")
    (aula,) = listar_aulas_da_turma(turma_id)
    assert aula["anexo_eh_link"] is False
    assert aula["anexo_url"] is None
