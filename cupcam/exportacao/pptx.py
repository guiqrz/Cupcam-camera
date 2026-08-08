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
    # True so' no instante em que o fechamento vem do TETO de volume (secao
    # estourou o limite e continua na proxima). Serve pra distinguir esse
    # fechamento do fechamento por Titulo/Separador legitimos la' embaixo.
    continuacao_pendente = False
    # False ate' o primeiro Titulo/Separador real aparecer. Sem isso, o
    # fechar() inicial (chamado no primeiro Titulo do texto, quando ainda nao
    # existe secao nenhuma aberta) tambem passaria no teste de "titulo sem
    # corpo legitimo" e geraria um slide (None, []) fantasma no INICIO do
    # arquivo — bug distinto do que este fix resolve, mas a mesma armadilha.
    secao_aberta = False

    def fechar():
        nonlocal continuacao_pendente
        # Suprime SO' dois casos de slide fantasma, nunca um titulo legitimo:
        # 1) nenhuma secao foi aberta ainda (fechar() de "abertura", chamado
        #    antes do primeiro bloco real existir);
        # 2) a continuacao sintetica do corte por TETO de volume — quando uma
        #    secao estoura o teto exatamente no fim (ex. secao com 10 itens =
        #    o teto), o loop fecha o slide cheio, cria um titulo "X (cont.)"
        #    pra continuar, e o proximo bloco real e' um Titulo ou Separador —
        #    fecha de novo, agora vazio. Ninguem escreveu esse titulo, e'
        #    artefato do corte por volume: suprimir e' correto.
        #
        # Um Titulo LEGITIMO sem corpo (professor escreveu so' "## Obs: ..."
        # sem bullet embaixo) tem que SOBREVIVER mesmo vazio — e' a forma
        # natural de redigir um titulo curto, e o aviso de "aula sem
        # registro" (ferramenta buscar_conteudo_das_aulas, CLAUDE.md) chega
        # assim com frequencia. Sumir com esse slide apaga o aviso do .pptx
        # sem erro e sem rastro: o aluno recebe material que ESCONDE aula sem
        # registro, exatamente o que o projeto proibe. Por isso so' suprime
        # pelos dois sinais explicitos acima — nunca por inferir do texto do
        # titulo (ex. checar " (cont.)" no titulo quebraria se um professor
        # escrevesse "(cont.)" no proprio titulo dele).
        if atuais or (secao_aberta and not continuacao_pendente):
            slides.append((titulo_atual, list(atuais)))
        continuacao_pendente = False

    for bloco in blocos:
        if isinstance(bloco, Titulo):
            fechar()
            titulo_atual = bloco.texto
            atuais = []
            secao_aberta = True
            continue

        if isinstance(bloco, Separador):
            fechar()
            titulo_atual = None
            atuais = []
            secao_aberta = True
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
            continuacao_pendente = True

    fechar()
    return slides


def _texto_do_bloco(bloco):
    # Invariante: so' Item e Paragrafo chegam aqui. Titulo e Separador sao consumidos
    # por _agrupar_em_slides, nunca entram em blocos_do_slide.
    if isinstance(bloco, Item):
        return f"• {bloco.texto}"
    if isinstance(bloco, Paragrafo):
        return bloco.texto
    # Espelha o isinstance explicito do pdf.py: um tipo NOVO de bloco em
    # markdown.py tem que estourar aqui, nao sumir do slide em silencio.
    # Devolver "" faria o mesmo bug que o titulo sem corpo tinha — conteudo
    # do material do aluno desaparecendo sem erro e sem rastro.
    raise TypeError(f"bloco de tipo inesperado no material: {type(bloco).__name__}")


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
