"""Testes do parser de markdown da exportacao.

O gemeo deste parser vive no frontend, em
app-cupcam/src/components/ia/texto-formatado.tsx. Os casos aqui espelham os
que ele trata — quando um dos dois mudar, o outro precisa mudar junto.
"""

import pytest

from cupcam.exportacao.markdown import (
    Item,
    Paragrafo,
    Separador,
    Titulo,
    analisar_markdown,
)


def test_titulo_de_cada_nivel():
    blocos = analisar_markdown("# Um\n## Dois\n###### Seis")
    assert blocos == [Titulo(1, "Um"), Titulo(2, "Dois"), Titulo(6, "Seis")]


def test_item_de_lista_com_marcadores_diferentes():
    blocos = analisar_markdown("- traco\n* asterisco\n1. numero\n2) parenteses")
    assert blocos == [
        Item("traco"),
        Item("asterisco"),
        Item("numero"),
        Item("parenteses"),
    ]


def test_separador_vem_antes_da_regra_de_lista():
    """'* * *' e' separador, nao um item comecando com '*'.

    Esta e' a armadilha que o texto-formatado.tsx documenta: na ordem inversa,
    um separador viraria bullet com '* *' do lado.
    """
    for linha in ["---", "***", "___", "- - -", "* * *"]:
        assert analisar_markdown(linha) == [Separador()], linha


def test_separador_cru_nao_sobra_como_paragrafo():
    """O bug que o professor viu na tela em 07/08/2026: '***' aparecendo cru."""
    blocos = analisar_markdown("Antes\n***\nDepois")
    assert blocos == [Paragrafo("Antes"), Separador(), Paragrafo("Depois")]


def test_negrito_italico_e_codigo_sao_removidos():
    """O ALUNO quer o conteudo, nao os asteriscos.

    O que nao pode acontecer e' o '**' chegar cru no arquivo.
    """
    blocos = analisar_markdown("Tem **negrito**, *italico* e `codigo` aqui")
    assert blocos == [Paragrafo("Tem negrito, italico e codigo aqui")]


def test_negrito_dentro_de_titulo_e_de_item():
    blocos = analisar_markdown("# Titulo **forte**\n- item **forte**")
    assert blocos == [Titulo(1, "Titulo forte"), Item("item forte")]


def test_marcador_sozinho_fica_como_texto():
    """Um '*' solto no meio da frase nao pode sumir com o resto da linha."""
    assert analisar_markdown("2 * 3 = 6") == [Paragrafo("2 * 3 = 6")]


def test_underscore_no_meio_da_palavra_nao_e_marcacao():
    """snake_case_aqui nao pode virar snakecaseaqui.

    Bug real da primeira versao de _limpar_marcacoes, pego em 08/08/2026 antes
    de virar codigo: contar marcadores por par/impar comia os dois underscores.
    Nome de arquivo ou variavel no material do aluno sairia destruido.
    """
    assert analisar_markdown("snake_case_aqui") == [Paragrafo("snake_case_aqui")]
    assert analisar_markdown("arquivo_de_teste e _enfase_") == [
        Paragrafo("arquivo_de_teste e enfase")
    ]


def test_linhas_vazias_sao_descartadas():
    blocos = analisar_markdown("Um\n\n\nDois\n   \nTres")
    assert blocos == [Paragrafo("Um"), Paragrafo("Dois"), Paragrafo("Tres")]


def test_texto_vazio_devolve_lista_vazia():
    assert analisar_markdown("") == []
    assert analisar_markdown("   \n\n  ") == []


def test_acento_e_travessao_sobrevivem_ao_parser():
    """Travessao importa: o modelo usa muito, e foi ele que quebrou o PDF."""
    blocos = analisar_markdown("Revisão de fotossíntese — a composição")
    assert blocos == [Paragrafo("Revisão de fotossíntese — a composição")]
