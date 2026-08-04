"""Testes do portao de confirmacao compartilhado."""

import pytest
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


def test_formatar_tabela_recusa_linha_com_colunas_a_menos():
    """Coluna cortada em silencio faria a tabela mentir sobre o que sera' gravado."""
    with pytest.raises(ValueError):
        _comum.formatar_tabela(["RA", "NOME"], [["10234"]])


def test_formatar_tabela_recusa_linha_com_colunas_a_mais():
    with pytest.raises(ValueError):
        _comum.formatar_tabela(["RA"], [["10234", "sobrando"]])


# --- _achar_anexo ------------------------------------------------------------


def _anexo(nome):
    return {"nome": nome, "tipo_mime": "image/jpeg", "dados": b"x"}


def test_acha_anexo_pelo_nome():
    anexos = [_anexo("ana.jpg"), _anexo("bruno.jpg")]

    assert _comum._achar_anexo("bruno.jpg", anexos)["nome"] == "bruno.jpg"


def test_acha_anexo_ignorando_maiuscula():
    """A IA copia o nome do jeito que leu; reprovar por caixa seria pedantismo."""
    anexos = [_anexo("ana.jpg"), _anexo("bruno.jpg")]

    assert _comum._achar_anexo("ANA.JPG", anexos)["nome"] == "ana.jpg"


def test_nome_errado_com_UM_anexo_devolve_a_unica_foto():
    """O modelo erra o nome do arquivo com frequencia.

    Em 03/08/2026 ele mandava "file_0.png"; em 04/08/2026, ja com o nome real
    escrito no prompt, mandou "input_file_0.png". Nos dois casos a foto certa
    era a unica anexada, e o cadastro falhava por causa do rotulo.

    Com uma foto so' nao ha ambiguidade: "a foto" e' aquela.
    """
    anexos = [_anexo("rosto-teste.jpg")]

    achado = _comum._achar_anexo("input_file_0.png", anexos)

    assert achado["nome"] == "rosto-teste.jpg"


def test_nome_errado_com_DOIS_anexos_recusa():
    """Com mais de uma foto o nome volta a ser exigido.

    Aqui um palpite gravaria a imagem de um aluno no cadastro de outro — o
    dano exato que esta funcao existe pra impedir.
    """
    anexos = [_anexo("ana.jpg"), _anexo("bruno.jpg")]

    assert _comum._achar_anexo("file_0.png", anexos) is None


def test_sem_anexo_nenhum_recusa():
    assert _comum._achar_anexo("ana.jpg", []) is None
    assert _comum._achar_anexo("ana.jpg", None) is None
