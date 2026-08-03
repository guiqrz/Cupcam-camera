"""Testes do portao de confirmacao compartilhado."""

from cupcam.ia.ferramentas import _comum


def test_pedir_confirmacao_nunca_devolve_ok_verdadeiro():
    """ok=True significa "gravado". Uma proposta nao gravou nada."""
    resposta = _comum.pedir_confirmacao("Vou cadastrar 2 alunos", {"total": 2})

    assert resposta["ok"] is False
    assert resposta["precisa_confirmacao"] is True


def test_pedir_confirmacao_devolve_o_resumo_pronto_pro_modelo_copiar():
    resposta = _comum.pedir_confirmacao("Vou cadastrar 2 alunos", {"total": 2})

    assert resposta["resumo"] == "Vou cadastrar 2 alunos"
    assert "literalmente" in resposta["erro"]
    assert "confirmado=true" in resposta["erro"]


def test_pedir_confirmacao_preserva_a_proposta_para_a_segunda_chamada():
    resposta = _comum.pedir_confirmacao("resumo", {"ra": "10234"})

    assert resposta["proposta"] == {"ra": "10234"}


def test_formatar_tabela_alinha_as_colunas():
    texto = _comum.formatar_tabela(
        ["RA", "NOME"], [["10234", "Ana Souza"], ["9", "Bo"]]
    )

    linhas = texto.splitlines()
    assert linhas[0] == "RA     NOME"
    assert linhas[1] == "10234  Ana Souza"
    assert linhas[2] == "9      Bo"


def test_formatar_tabela_sem_linhas_devolve_vazio():
    """Tabela vazia viraria um cabecalho solto, que o modelo leria como lista de zero."""
    assert _comum.formatar_tabela(["RA"], []) == ""
