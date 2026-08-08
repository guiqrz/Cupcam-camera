"""Monta o PDF do material do aluno.

A FONTE E' O PONTO CRITICO — VERIFICADO EM 08/08/2026
-----------------------------------------------------
As fontes internas do fpdf2 (helvetica etc.) sao Latin-1. Com elas, o fpdf2
LEVANTA FPDFUnicodeEncodingException em caractere fora da faixa — nao gera
arquivo corrompido em silencio. Ou seja: o modo de falha ja' e' seguro, e o
cenario "acento quebrado chega no aluno" nao existe.

Detalhe que so' o teste real revelou: o primeiro caractere a quebrar foi o
TRAVESSAO ("—"), que o modelo usa o tempo todo — nao o "a til". Acento latino
cabe no Latin-1; travessao nao. Um teste so' com "ao" teria passado.

O fpdf2 2.8.7 NAO empacota mais DejaVuSans (a pasta do pacote nao tem .ttf).
Daí a busca por fonte do sistema abaixo.
"""

import os

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from cupcam.exportacao.markdown import (
    Item,
    Paragrafo,
    Separador,
    Titulo,
    analisar_markdown,
)

MARGEM_MM = 20
TAMANHO_DO_TITULO = 16
TAMANHO_DO_CORPO = 11
ALTURA_DA_LINHA_MM = 6

# Ordem deliberada: Arial e' garantida no Windows, que e' o ambiente real do
# projeto. O matplotlib traz DejaVuSans mas NAO e' dependencia declarada — pode
# sumir numa limpeza de ambiente sem ninguem notar.
_CAMINHOS_DE_FONTE = (
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
)


class FonteIndisponivelError(RuntimeError):
    """Nenhuma fonte Unicode foi encontrada.

    Falhar alto de proposito: gerar o PDF com a fonte interna Latin-1 poria
    material com acento quebrado na mao do aluno, e ninguem do outro lado tem
    como perceber que o arquivo saiu errado.
    """


def _localizar_fonte():
    for caminho in _CAMINHOS_DE_FONTE:
        if os.path.exists(caminho):
            return caminho

    # Ultima tentativa: o matplotlib empacota DejaVuSans.
    try:
        import matplotlib

        caminho = os.path.join(
            os.path.dirname(matplotlib.__file__),
            "mpl-data",
            "fonts",
            "ttf",
            "DejaVuSans.ttf",
        )
        if os.path.exists(caminho):
            return caminho
    except ImportError:
        pass

    raise FonteIndisponivelError(
        "nenhuma fonte Unicode encontrada para gerar o PDF; "
        "sem ela o material sairia com os acentos quebrados"
    )


def gerar_pdf(texto, titulo):
    """Bytes de um PDF com o material.

    Levanta ValueError se o material esta' vazio, e FonteIndisponivelError se
    nao ha' fonte Unicode no sistema.
    """
    blocos = analisar_markdown(texto)
    if not blocos:
        raise ValueError("o material está vazio")

    caminho_da_fonte = _localizar_fonte()

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=MARGEM_MM)
    pdf.set_margins(MARGEM_MM, MARGEM_MM, MARGEM_MM)
    pdf.add_font("material", "", caminho_da_fonte)
    pdf.add_page()

    pdf.set_font("material", size=TAMANHO_DO_TITULO)
    pdf.multi_cell(0, ALTURA_DA_LINHA_MM + 2, titulo, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(4)

    for bloco in blocos:
        if isinstance(bloco, Separador):
            pdf.ln(4)
            continue

        if isinstance(bloco, Titulo):
            pdf.ln(3)
            pdf.set_font("material", size=TAMANHO_DO_TITULO - 2)
            pdf.multi_cell(0, ALTURA_DA_LINHA_MM, bloco.texto, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.ln(1)
            continue

        # So' Item e Paragrafo chegam aqui — Separador e Titulo ja' foram
        # tratados acima. O isinstance explicito existe pra que um tipo NOVO de
        # bloco em markdown.py estoure aqui em vez de sumir do PDF em silencio:
        # material do aluno perdendo conteudo e' o pior modo de falha desta
        # feature, porque ninguem do outro lado tem como perceber.
        if not isinstance(bloco, (Item, Paragrafo)):
            raise TypeError(f"bloco de tipo inesperado no material: {type(bloco).__name__}")

        pdf.set_font("material", size=TAMANHO_DO_CORPO)
        conteudo = f"• {bloco.texto}" if isinstance(bloco, Item) else bloco.texto
        pdf.multi_cell(0, ALTURA_DA_LINHA_MM, conteudo, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    saida = pdf.output()
    return bytes(saida)
