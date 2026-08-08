"""Monta o .pptx do material do aluno.

POR QUE O SLIDE E' DENSO
------------------------
O professor decidiu em 08/08/2026 que este material e' pra MANDAR pro aluno,
nao pra projetar na aula. Slide de projecao tem tres palavras e so' faz sentido
com alguem narrando por cima; o aluno que faltou abre isso sozinho em casa. Dai
corpo 18pt com o resumo inteiro, e nao bullet de tres palavras.

A REGRA DE QUEBRA E' INVENCAO NOSSA
-----------------------------------
Markdown nao tem conceito de slide. Titulo e separador sao as unicas pistas de
secao que o texto da'; o resto e' teto de volume pra nao gerar um slide
infinito. Espera-se ajuste depois do professor ver o primeiro arquivo real.
"""

import io

from pptx import Presentation
from pptx.util import Pt

from cupcam.exportacao.markdown import (
    Item,
    Paragrafo,
    Separador,
    Titulo,
    analisar_markdown,
)

# Blocos por slide quando o material nao tem titulo nenhum pra guiar o corte.
MAXIMO_DE_BLOCOS_SEM_TITULO = 6

# Teto por slide, mesmo com titulo: acima disso o texto sai da area visivel.
MAXIMO_DE_BLOCOS_POR_SLIDE = 10

TAMANHO_DO_TITULO = Pt(32)
TAMANHO_DO_CORPO = Pt(18)


def _agrupar_em_slides(blocos):
    """Blocos -> lista de (titulo_ou_None, blocos_do_slide).

    Titulo e separador abrem slide. Sem nenhum dos dois, corta por volume.
    """
    slides = []
    titulo_atual = None
    atuais = []

    def fechar():
        # Só fecha slide se houver conteudo real (blocos). Titulo sozinho (ex. "A (cont.)"
        # quando a secao A terminou exatamente no multiplo do teto) gera slide vazio, que
        # e' pior pra o aluno do que pular a continuacao.
        if atuais:
            slides.append((titulo_atual, list(atuais)))

    for bloco in blocos:
        if isinstance(bloco, Titulo):
            fechar()
            titulo_atual = bloco.texto
            atuais = []
            continue

        if isinstance(bloco, Separador):
            fechar()
            titulo_atual = None
            atuais = []
            continue

        atuais.append(bloco)

        # Sem titulo guiando o corte, o limite e' menor: material corrido vira
        # um slide unico e ilegivel sem isso.
        teto = (
            MAXIMO_DE_BLOCOS_POR_SLIDE
            if titulo_atual
            else MAXIMO_DE_BLOCOS_SEM_TITULO
        )
        if len(atuais) >= teto:
            fechar()
            titulo_atual = f"{titulo_atual} (cont.)" if titulo_atual else None
            atuais = []

    fechar()
    return slides


def _texto_do_bloco(bloco):
    # Invariante: so' Item e Paragrafo chegam aqui. Titulo e Separador sao consumidos
    # por _agrupar_em_slides, nunca entram em blocos_do_slide. Um tipo novo de bloco
    # sumiria do slide sem aviso sem este comentario.
    if isinstance(bloco, Item):
        return f"• {bloco.texto}"
    if isinstance(bloco, Paragrafo):
        return bloco.texto
    return ""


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

    for titulo_do_slide, blocos_do_slide in _agrupar_em_slides(blocos):
        slide = apresentacao.slides.add_slide(layout_conteudo)
        slide.shapes.title.text = titulo_do_slide or titulo
        slide.shapes.title.text_frame.paragraphs[0].runs[0].font.size = (
            TAMANHO_DO_TITULO
        )

        corpo = slide.placeholders[1].text_frame
        corpo.word_wrap = True
        primeiro = True
        for bloco in blocos_do_slide:
            conteudo = _texto_do_bloco(bloco)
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
