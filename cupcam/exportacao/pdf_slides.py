"""Monta o material do aluno como slides, direto em PDF.

POR QUE ELE EXISTE, SE JA' HA' pptx.py E pdf.py
------------------------------------------------
O professor nao tem PowerPoint. Em 08/08/2026 ele converteu o .pptx pra PDF na
mao so' pra conseguir abrir — e descobriu que o PDF em pagina 16:9 "Apresenta"
sozinho (o leitor entra em modo slide show em tela cheia). Ou seja: da' pra
entregar a experiencia de slide sem exigir Office de ninguem, nem do professor
nem do aluno.

A diferenca pro pdf.py: aquele e' um DOCUMENTO A4 corrido, pra ler e imprimir.
Este e' uma APRESENTACAO — uma pagina 16:9 por secao, capa, cor de fundo. Os
dois continuam existindo porque servem a leituras diferentes.

O CORTE E' O MESMO DO .pptx, DE PROPOSITO
-----------------------------------------
`secoes.agrupar_em_slides` e' compartilhada com o pptx.py: os dois sao formatos
do MESMO arquivo, e o professor compara os dois lado a lado. Regra duplicada
seria regra que diverge.

OS DOIS RISCOS HERDADOS DOS IRMAOS
----------------------------------
1. ACENTO/TRAVESSAO so' e' confiavel por CODEPOINT. A fonte interna do fpdf2 e'
   Latin-1 e o travessao ("—", que o modelo usa o tempo todo) nao cabe nela.
   Daqui sai sempre a Poppins embarcada — ver `fonte.py`.
2. TITULO SEM CORPO tem que sobreviver. Foi o bloqueador de 08/08/2026: um
   titulo sem bullet embaixo sumia do arquivo, e e' exatamente assim que chega
   o aviso de "aula sem registro". Material que ESCONDE aula sem registro e' o
   que o CLAUDE.md proibe em primeiro lugar. O teste anti-perda
   (`test_todo_bloco_de_entrada_aparece_na_saida`) existe pra travar isso.
"""

from fpdf import FPDF
from fpdf.enums import Align, XPos, YPos

from cupcam.exportacao.estilos import escolher_estilo
from cupcam.exportacao.fonte import registrar_fonte
from cupcam.exportacao.markdown import Titulo, analisar_markdown
from cupcam.exportacao.secoes import agrupar_em_slides, texto_do_bloco
from cupcam.exportacao.titulo import derivar_titulo

# 16:9 em milimetros — mesma dimensao fisica do slide do .pptx (estilos.py).
LARGURA_MM = 338.7
ALTURA_MM = 190.5

# Altura da linha como fator do tamanho da fonte. 1.35 e' o entrelinha confortavel
# pra leitura em tela; abaixo de 1.2 as linhas colam em texto com acento.
FATOR_DA_LINHA = 1.35

# mm por ponto tipografico — fpdf2 mede fonte em pt e pagina em mm.
MM_POR_PONTO = 25.4 / 72

# Piso do autofit de bloco gigante (ver `_escrever_slide`). 10pt projetado numa
# tela de sala ja' e' o limite do que o fundo da sala enxerga; abaixo disso o
# slide deixa de cumprir a funcao. Um bloco que nem a 10pt caiba transborda —
# preferivel a um texto ilegivel que finge estar tudo certo.
TAMANHO_MINIMO_DO_CORPO = 10


def _altura_da_linha(tamanho_em_pontos):
    return tamanho_em_pontos * MM_POR_PONTO * FATOR_DA_LINHA


def _pintar_fundo(pdf, estilo):
    """Pinta a pagina inteira antes de qualquer texto.

    fpdf2 nao tem cor de fundo de pagina: e' um retangulo preenchido cobrindo
    tudo. Tem que vir primeiro, senao cobre o texto ja' escrito.
    """
    pdf.set_fill_color(*estilo.fundo)
    pdf.rect(0, 0, LARGURA_MM, ALTURA_MM, style="F")


def _escrever_capa(pdf, estilo, titulo):
    """Capa: titulo grande centralizado na vertical, com uma regua de destaque."""
    pdf.add_page()
    _pintar_fundo(pdf, estilo)

    largura_util = LARGURA_MM - 2 * estilo.margem
    altura_do_titulo = _altura_da_linha(estilo.tamanho_titulo)

    # Sobe um pouco do centro geometrico: titulo exatamente no meio parece
    # baixo, porque o subtitulo abaixo dele puxa o peso visual pra baixo.
    pdf.set_xy(estilo.margem, ALTURA_MM / 2 - altura_do_titulo)
    pdf.set_font("material", "B", size=estilo.tamanho_titulo)
    pdf.set_text_color(*estilo.titulo_cor)
    pdf.multi_cell(
        largura_util,
        altura_do_titulo,
        titulo,
        align=Align.C,
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )

    pdf.ln(4)
    pdf.set_font("material", size=estilo.tamanho_subtitulo)
    pdf.set_text_color(*estilo.destaque)
    pdf.multi_cell(
        largura_util,
        _altura_da_linha(estilo.tamanho_subtitulo),
        "Material de estudo",
        align=Align.C,
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )


def _altura_do_texto(pdf, largura_util, texto, altura_da_linha):
    """Quantos mm este texto vai ocupar, ANTES de escrever.

    `dry_run=True` com `output="LINES"` faz o fpdf2 rodar a quebra de linha de
    verdade (mesma fonte, mesmo tamanho, mesma largura) sem desenhar nada nem
    mover o cursor. Contar caractere na mao erraria: a quebra depende da
    largura de cada glifo, nao do numero de letras.
    """
    linhas = pdf.multi_cell(
        largura_util,
        altura_da_linha,
        texto,
        dry_run=True,
        output="LINES",
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )
    return len(linhas) * altura_da_linha


def _escrever_cabecalho(pdf, estilo, titulo_do_slide, subtitulo, largura_util):
    """Titulo + subtitulo no topo da pagina atual. Devolve nada."""
    if titulo_do_slide:
        pdf.set_font("material", "B", size=estilo.tamanho_titulo)
        pdf.set_text_color(*estilo.titulo_cor)
        pdf.multi_cell(
            largura_util,
            _altura_da_linha(estilo.tamanho_titulo),
            titulo_do_slide,
            new_x=XPos.LMARGIN,
            new_y=YPos.NEXT,
        )

    # A data original quando o titulo do slide veio de um topico: sem isso,
    # QUANDO a aula aconteceu some do material.
    if subtitulo:
        pdf.set_font("material", size=estilo.tamanho_subtitulo)
        pdf.set_text_color(*estilo.destaque)
        pdf.multi_cell(
            largura_util,
            _altura_da_linha(estilo.tamanho_subtitulo),
            subtitulo,
            new_x=XPos.LMARGIN,
            new_y=YPos.NEXT,
        )

    if titulo_do_slide or subtitulo:
        pdf.ln(6)


def _escrever_slide(pdf, estilo, titulo_do_slide, blocos_do_slide, subtitulo=""):
    """Uma pagina 16:9 com titulo e corpo, abrindo continuacao se nao couber.

    Escreve a pagina mesmo com `blocos_do_slide` vazio: um titulo sozinho e' um
    slide legitimo (ver o risco 2 no topo do modulo). Quem decide o que e'
    fantasma e' `secoes.agrupar_em_slides`, nao esta funcao.

    POR QUE A ALTURA E' MEDIDA AQUI, E NAO SO' NO TETO DE `secoes.py`
    -----------------------------------------------------------------
    O teto de `agrupar_em_slides` conta BLOCOS; o que estoura a pagina e'
    ALTURA RENDERIZADA. Sao grandezas diferentes: 6 topicos de 200 caracteres
    ocupam muito mais que 10 bullets de tres palavras, e o teto de 10 nao
    barra os primeiros. Achado no review de 09/08/2026 — com
    `auto_page_break=False` o fpdf2 seguia escrevendo ABAIXO de y=0, o texto
    entrava no arquivo (o extrator ate' o encontra) mas nenhum leitor de PDF
    desenha fora do /MediaBox. Ou seja: sumia da vista do aluno sem erro
    nenhum, que e' o pior modo de falha desta feature.

    Densidade alta e' o OBJETIVO declarado do formato (ver pptx.py: "o resumo
    inteiro, nao bullet de tres palavras"), entao a saida nao pode ser encolher
    a fonte ate' caber — e' abrir continuacao, que preserva o corpo legivel.
    """
    largura_util = LARGURA_MM - 2 * estilo.margem
    limite_y = ALTURA_MM - estilo.margem

    pdf.add_page()
    _pintar_fundo(pdf, estilo)
    pdf.set_xy(estilo.margem, estilo.margem)
    _escrever_cabecalho(pdf, estilo, titulo_do_slide, subtitulo, largura_util)

    pdf.set_font("material", size=estilo.tamanho_corpo)
    pdf.set_text_color(*estilo.texto_cor)
    altura_do_corpo = _altura_da_linha(estilo.tamanho_corpo)
    espaco_entre_blocos = 2

    for bloco in blocos_do_slide:
        conteudo = texto_do_bloco(bloco)
        if not conteudo:
            continue

        preciso = _altura_do_texto(pdf, largura_util, conteudo, altura_do_corpo)

        # `pdf.get_y() > estilo.margem` distingue "nao cabe no que sobrou desta
        # pagina" (abre continuacao) de "nao cabe nem numa pagina vazia" (ja'
        # estamos no topo — abrir outra pagina so' geraria paginas em branco
        # pra sempre). O segundo caso cai no autofit logo abaixo.
        if pdf.get_y() + preciso > limite_y and pdf.get_y() > estilo.margem:
            pdf.add_page()
            _pintar_fundo(pdf, estilo)
            pdf.set_xy(estilo.margem, estilo.margem)
            titulo_da_continuacao = (
                f"{titulo_do_slide} (cont.)" if titulo_do_slide else ""
            )
            # Sem repetir o subtitulo: a data ja' foi dita na primeira pagina
            # da secao, e repeti-la sugeriria uma aula nova.
            _escrever_cabecalho(pdf, estilo, titulo_da_continuacao, "", largura_util)
            pdf.set_font("material", size=estilo.tamanho_corpo)
            pdf.set_text_color(*estilo.texto_cor)
            preciso = _altura_do_texto(pdf, largura_util, conteudo, altura_do_corpo)

        # Bloco unico mais alto que a pagina INTEIRA (~1.200 caracteres num
        # bullet so'): quebrar em pagina nao resolve, porque ele nao cabe em
        # pagina nenhuma. Encolhe a fonte so' deste bloco ate' caber. Texto
        # miudo e' ruim; texto desenhado fora do /MediaBox some da vista do
        # aluno sem erro nenhum, que e' o modo de falha que esta feature
        # existe pra impedir.
        tamanho_do_bloco = estilo.tamanho_corpo
        altura_do_bloco = altura_do_corpo
        while (
            pdf.get_y() + preciso > limite_y
            and tamanho_do_bloco > TAMANHO_MINIMO_DO_CORPO
        ):
            tamanho_do_bloco -= 1
            pdf.set_font("material", size=tamanho_do_bloco)
            altura_do_bloco = _altura_da_linha(tamanho_do_bloco)
            preciso = _altura_do_texto(pdf, largura_util, conteudo, altura_do_bloco)

        pdf.multi_cell(
            largura_util,
            altura_do_bloco,
            conteudo,
            new_x=XPos.LMARGIN,
            new_y=YPos.NEXT,
        )
        pdf.ln(espaco_entre_blocos)

        if tamanho_do_bloco != estilo.tamanho_corpo:
            pdf.set_font("material", size=estilo.tamanho_corpo)


def _subtitulo_do_slide(titulo_original, titulo_exibido):
    """A data original, quando ela foi trocada por um tema no titulo.

    `derivar_titulo` troca "## 06/08" pelo primeiro topico da aula, porque data
    nao diz ao aluno o que ele vai estudar. Mas a data nao pode simplesmente
    sumir — ela volta como subtitulo.
    """
    if not titulo_original or titulo_original == titulo_exibido:
        return ""
    return titulo_original


def gerar_pdf_slides(texto, titulo):
    """Bytes de um PDF em formato de slides (paginas 16:9).

    Levanta ValueError se o material esta' vazio — arquivo vazio no celular do
    aluno e' pior que um erro na tela do professor.
    """
    blocos = analisar_markdown(texto)
    if not blocos:
        raise ValueError("o material está vazio")

    estilo = escolher_estilo(texto)

    # orientation="L" com format explicito: o fpdf2 registra a pagina no
    # /MediaBox com o lado curto como largura mesmo em paisagem, entao o que
    # importa e' a PROPORCAO entre os lados, nao qual eixo e' maior.
    pdf = FPDF(orientation="L", unit="mm", format=(ALTURA_MM, LARGURA_MM))
    # Sem quebra automatica: cada secao e' uma pagina, e o corte e' decidido
    # por secoes.agrupar_em_slides. Deixar o fpdf2 quebrar sozinho criaria
    # pagina extra no meio de um slide, fora do controle do agrupador.
    pdf.set_auto_page_break(auto=False)
    pdf.set_margins(estilo.margem, estilo.margem, estilo.margem)
    registrar_fonte(pdf)

    _escrever_capa(pdf, estilo, titulo)

    for titulo_do_slide, blocos_do_slide in agrupar_em_slides(blocos):
        # `derivar_titulo` precisa dos blocos da secao pra achar o tema quando
        # o titulo e' so' data. Monta a secao de volta com o titulo na frente.
        exibido = titulo_do_slide
        subtitulo = ""
        if titulo_do_slide:
            secao = [Titulo(2, titulo_do_slide), *blocos_do_slide]
            exibido = derivar_titulo(secao, padrao=titulo_do_slide)
            subtitulo = _subtitulo_do_slide(titulo_do_slide, exibido)

        _escrever_slide(
            pdf,
            estilo,
            exibido or titulo,
            blocos_do_slide,
            subtitulo=subtitulo,
        )

    return bytes(pdf.output())
