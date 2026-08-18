"""Testes da gestao de lembretes (cupcam/gestao/lembretes.py)."""

import pytest

from cupcam.gestao.lembretes import (
    LembreteInexistenteError,
    TextoVazioError,
    atualizar,
    criar,
    listar,
    remover,
)


def test_criar_e_listar(banco_temporario):
    criar("Levar as provas impressas", data="2026-08-14")

    lembretes = listar()
    assert len(lembretes) == 1
    assert lembretes[0]["texto"] == "Levar as provas impressas"
    assert lembretes[0]["data"] == "2026-08-14"
    assert lembretes[0]["feito"] is False


def test_criar_sem_data(banco_temporario):
    """Data e' opcional: o lembrete vale sem prazo nenhum."""
    criar("Cobrar o trabalho atrasado da 12A")

    assert listar()[0]["data"] is None


def test_criar_com_texto_vazio_levanta(banco_temporario):
    """Sem isto, um Enter distraido no campo cria lembrete fantasma."""
    with pytest.raises(TextoVazioError):
        criar("   ")


def test_atualizar_marca_como_feito(banco_temporario):
    lembrete_id = criar("Pedir o projetor")

    atualizar(lembrete_id, feito=True)

    assert listar()[0]["feito"] is True


def test_atualizar_so_o_feito_preserva_texto_e_data(banco_temporario):
    """PATCH parcial: marcar feito nao pode limpar os outros campos."""
    lembrete_id = criar("Levar as provas", data="2026-08-14")

    atualizar(lembrete_id, feito=True)

    lembrete = listar()[0]
    assert lembrete["texto"] == "Levar as provas"
    assert lembrete["data"] == "2026-08-14"


def test_atualizar_limpa_a_data_quando_pedido(banco_temporario):
    """Passar data=None explicitamente APAGA a data, e nao e' o mesmo que omitir."""
    lembrete_id = criar("Levar as provas", data="2026-08-14")

    atualizar(lembrete_id, data=None)

    assert listar()[0]["data"] is None


def test_atualizar_inexistente_levanta(banco_temporario):
    with pytest.raises(LembreteInexistenteError):
        atualizar(999, feito=True)


def test_remover(banco_temporario):
    lembrete_id = criar("Pedir o projetor")

    assert remover(lembrete_id) is True
    assert remover(lembrete_id) is False
    assert listar() == []


def test_ordem_abertos_antes_de_feitos(banco_temporario):
    """O que falta fazer vem primeiro; o feito desce pro fim da lista."""
    primeiro = criar("Primeiro")
    criar("Segundo")
    atualizar(primeiro, feito=True)

    textos = [l["texto"] for l in listar()]
    assert textos == ["Segundo", "Primeiro"]
