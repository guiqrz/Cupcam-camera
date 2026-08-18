"""Testes da gestao de plano e anexo de aula (cupcam/gestao/planos.py)."""

import pytest

import cupcam.persistencia.banco as banco
from cupcam.gestao.planos import (
    AulaInexistenteError,
    buscar_anexo,
    definir_plano,
    remover_anexo,
    salvar_anexo,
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
