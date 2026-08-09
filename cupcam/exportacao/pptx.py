"""Monta o .pptx do material do aluno.

POR QUE O SLIDE E' DENSO
------------------------
O professor decidiu em 08/08/2026 que este material e' pra MANDAR pro aluno,
nao pra projetar na aula. Slide de projecao tem tres palavras e so' faz sentido
com alguem narrando por cima; o aluno que faltou abre isso sozinho em casa. Dai
corpo 18pt com o resumo inteiro, e nao bullet de tres palavras.

A REGRA DE CORTE MORA EM secoes.py
----------------------------------
Este gerador e o pdf_slides.py quebram o material no MESMO lugar — sao dois
formatos do mesmo arquivo. A regra vive em cupcam/exportacao/secoes.py pra que
uma correcao nao entre so' em um dos dois.
"""

import io

from pptx import Presentation
from pptx.util import Pt

from cupcam.exportacao.markdown import analisar_markdown
from cupcam.exportacao.secoes import agrupar_em_slides, texto_do_bloco

TAMANHO_DO_TITULO = Pt(32)
TAMANHO_DO_CORPO = Pt(18)


def gerar_pptx(texto, titulo):
    """Bytes de um .pptx com o material.

    Levanta ValueError se o texto nao tem conteudo aproveitavel — arquivo vazio
    no celular do aluno e' pior que um erro na tela do professor.
    """
    blocos = analisar_markdown(texto)
    if not blocos:
        raise ValueError("o material está vazio")

    apresentacao = Presentation()
    layout_capa = apresentacao.slide_layouts[0]
    layout_conteudo = apresentacao.slide_layouts[1]

    capa = apresentacao.slides.add_slide(layout_capa)
    capa.shapes.title.text = titulo
    if len(capa.placeholders) > 1:
        capa.placeholders[1].text = "Material de estudo"

    for titulo_do_slide, blocos_do_slide in agrupar_em_slides(blocos):
        slide = apresentacao.slides.add_slide(layout_conteudo)
        slide.shapes.title.text = titulo_do_slide or titulo
        # python-pptx nao cria run nenhum quando o texto do titulo e' "" — os
        # dois "or titulo" acima cobrem o caso comum, mas se o titulo da capa
        # (`titulo`) TAMBEM vier vazio, .runs fica vazio e o indice [0]
        # estoura IndexError. A rota HTTP hoje sempre manda um titulo nao
        # vazio, mas o gerador nao pode depender de quem chama pra nao
        # crashar — ele tem que ser seguro sozinho.
        runs = slide.shapes.title.text_frame.paragraphs[0].runs
        if runs:
            runs[0].font.size = TAMANHO_DO_TITULO

        corpo = slide.placeholders[1].text_frame
        corpo.word_wrap = True
        primeiro = True
        for bloco in blocos_do_slide:
            conteudo = texto_do_bloco(bloco)
            if not conteudo:
                continue
            paragrafo = corpo.paragraphs[0] if primeiro else corpo.add_paragraph()
            paragrafo.text = conteudo
            for run in paragrafo.runs:
                run.font.size = TAMANHO_DO_CORPO
            primeiro = False

    saida = io.BytesIO()
    apresentacao.save(saida)
    return saida.getvalue()
