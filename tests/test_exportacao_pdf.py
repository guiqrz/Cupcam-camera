"""Testes do gerador de PDF.

O acento e' o risco numero 1 aqui, e foi verificado no ambiente real em
08/08/2026: as fontes internas do fpdf2 sao Latin-1 e LEVANTAM excecao em
caractere fora da faixa (nao geram arquivo corrompido em silencio). O primeiro
caractere a quebrar foi o TRAVESSAO, que o modelo usa muito — nao o "a til".
"""

import io

import pytest
from pypdf import PdfReader

from cupcam.exportacao.pdf import gerar_pdf

FRASE_COM_ACENTO = "Revisão de fotossíntese — composição química e função"


def _ler_texto(bytes_do_pdf):
    leitor = PdfReader(io.BytesIO(bytes_do_pdf))
    return "".join(pagina.extract_text() for pagina in leitor.pages)


def test_gera_pdf_valido():
    dados = gerar_pdf("# Aula\n- ponto", "Material")
    assert dados.startswith(b"%PDF")


def test_acento_e_travessao_sobrevivem_a_releitura():
    """Compara CODEPOINTS, nunca print.

    O console do Windows mostra 'Revis?o' para um PDF integro — um teste que
    imprimisse e olhasse concluiria que a fonte quebrou quando esta' certa.
    """
    lido = _ler_texto(gerar_pdf(FRASE_COM_ACENTO, "M")).replace("\n", "")
    assert [ord(c) for c in FRASE_COM_ACENTO] == [
        ord(c) for c in lido[lido.index("Revis") :][: len(FRASE_COM_ACENTO)]
    ]


def test_titulo_aparece_no_documento():
    lido = _ler_texto(gerar_pdf("- ponto", "Revisão de Biologia"))
    assert "Revis" in lido


def test_itens_de_lista_aparecem():
    lido = _ler_texto(gerar_pdf("- primeiro\n- segundo", "M")).replace("\n", "")
    assert "primeiro" in lido
    assert "segundo" in lido


def test_asterisco_de_negrito_nunca_chega_no_pdf():
    lido = _ler_texto(gerar_pdf("muito **importante**", "M"))
    assert "**" not in lido
    assert "importante" in lido.replace("\n", "")


def test_material_longo_gera_mais_de_uma_pagina():
    texto = "\n".join(f"- item numero {n} do material" for n in range(120))
    leitor = PdfReader(io.BytesIO(gerar_pdf(texto, "M")))
    assert len(leitor.pages) > 1


def test_texto_vazio_levanta_erro():
    with pytest.raises(ValueError):
        gerar_pdf("   ", "M")
