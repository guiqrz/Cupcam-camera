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

A FONTE VEM DO PACOTE, NAO DO SISTEMA (09/08/2026)
---------------------------------------------------
Ate' 08/08 este modulo caçava `C:\\Windows\\Fonts\\arial.ttf` e caia pro
DejaVuSans do matplotlib — o que funciona na maquina do professor e falha em
qualquer outro lugar (servidor Linux, Windows sem Arial, container), e ainda
dependia do matplotlib, que NAO e' dependencia declarada. Agora usa a mesma
Poppins embarcada do `pdf_slides.py` (ver `fonte.py`): o A4 e o 16:9 sao dois
formatos do MESMO material e o professor compara os dois lado a lado, entao
tipografia diferente entre eles seria diferenca sem motivo.

O subset embarcado foi conferido em 09/08/2026 e tem os glifos que este modulo
usa alem do texto do modelo: o BULLET ("•", montado aqui em `Item`), travessao,
aspas curvas e reticencias. O bullet e' o especifico daqui — o slide nao usa.
"""

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from cupcam.exportacao.fonte import NOME_DA_FONTE, registrar_fonte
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


def gerar_pdf(texto, titulo):
    """Bytes de um PDF com o material.

    Levanta ValueError se o material esta' vazio, e FonteIndisponivelError se
    a fonte embarcada sumiu do pacote.
    """
    blocos = analisar_markdown(texto)
    if not blocos:
        raise ValueError("o material está vazio")

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=MARGEM_MM)
    pdf.set_margins(MARGEM_MM, MARGEM_MM, MARGEM_MM)
    registrar_fonte(pdf)
    pdf.add_page()

    # Titulo do documento no peso 600: com a Poppins ha' negrito de verdade,
    # entao a hierarquia nao depende so' do tamanho como dependia com a Arial
    # de peso unico.
    pdf.set_font(NOME_DA_FONTE, "B", size=TAMANHO_DO_TITULO)
    pdf.multi_cell(0, ALTURA_DA_LINHA_MM + 2, titulo, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(4)

    for bloco in blocos:
        if isinstance(bloco, Separador):
            pdf.ln(4)
            continue

        if isinstance(bloco, Titulo):
            pdf.ln(3)
            pdf.set_font(NOME_DA_FONTE, "B", size=TAMANHO_DO_TITULO - 2)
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

        pdf.set_font(NOME_DA_FONTE, size=TAMANHO_DO_CORPO)
        conteudo = f"• {bloco.texto}" if isinstance(bloco, Item) else bloco.texto
        pdf.multi_cell(0, ALTURA_DA_LINHA_MM, conteudo, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    saida = pdf.output()
    return bytes(saida)
