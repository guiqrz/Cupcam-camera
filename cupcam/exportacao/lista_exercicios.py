"""Monta a lista de exercicios e o gabarito em PDF e Word (Task 9, 27/09/2026).

SO' DO BANCO, NUNCA DO MODELO
------------------------------
`questoes` aqui e' sempre a saida de `cupcam.questoes.repositorio.questoes_por_id`
-- enunciado, alternativas, gabarito e fonte que vieram do importador. O texto
que o Cup AI escreve na conversa NUNCA chega neste modulo: e' a trava mais dura
do projeto (CLAUDE.md, spec §10) -- material pro aluno vem de questao REAL do
banco, nunca de texto gerado pela IA.

IMAGEM SEM PIEDADE: NUNCA OMITIR EM SILENCIO
----------------------------------------------
Um marcador `[[imagem:ID]]` que nao abre (formato que a biblioteca nao le, ou
id que sumiu do banco) levanta ValueError, tanto no PDF quanto no Word. Pular a
imagem em silencio deixaria uma questao de grafico ou figura sem a figura -- o
aluno responderia a pergunta errada sem saber que faltou algo (mesma trava do
`bloco de tipo inesperado` em cupcam/exportacao/pdf.py).

TAMANHO DA IMAGEM: ATE' A LARGURA UTIL, NUNCA ESTICANDO
---------------------------------------------------------
Spec §8: "escala ATE' a largura util da pagina, proporcao mantida". A imagem
sai no tamanho natural dela (pixels a 96 dpi) e so' ENCOLHE quando nao cabe --
na largura util e, se for muito alta, na altura util. Esticar tudo pra largura
da pagina transformava um icone ou um grafico pequeno do ENEM numa figura
gigante, e uma figura alta passava do fim da pagina.

PILLOW: JA' VEM COM O FPDF2, NAO E' DEPENDENCIA NOVA
------------------------------------------------------
Pillow e' dependencia OBRIGATORIA do fpdf2 (`pip show fpdf2`: Requires Pillow),
entao existe onde o PDF existe. Ela le o tamanho natural de toda imagem e
converte pra PNG o que o fpdf2/python-docx nao abrem direto (o BLUEX tem GIF).
Imagem que nem a Pillow abre -> ValueError.
"""

import io
import re

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor
from fpdf import FPDF
from fpdf.enums import XPos, YPos
from PIL import Image

from cupcam.exportacao.fonte import NOME_DA_FONTE, registrar_fonte
from cupcam.questoes.repositorio import imagem as buscar_imagem

MARGEM_MM = 20
TAMANHO_DO_TITULO = 16
TAMANHO_DO_CORPO = 11
TAMANHO_DA_FONTE_QUESTAO = 9
ALTURA_DA_LINHA_MM = 6

# Largura MAXIMA da imagem no Word -- valor do brief. No PDF o teto e' a
# largura util da pagina (`pdf.epw`): A4 (210mm) menos as margens de 20mm dos
# dois lados, perto dos 16cm daqui.
LARGURA_MAXIMA_DA_IMAGEM_DOCX_CM = 16
# Teto de altura no Word (A4 menos margens padrao do python-docx, com folga pra
# texto na mesma pagina). No PDF o teto e' a altura util (`pdf.eph`).
ALTURA_MAXIMA_DA_IMAGEM_DOCX_CM = 20
# Resolucao usada pra converter pixel em tamanho de papel: 96 dpi e' o padrao
# de tela, e e' com ele que as figuras do enem.dev foram feitas pra ser vistas.
_PONTOS_POR_POLEGADA = 96
_MM_POR_POLEGADA = 25.4
# Formatos que fpdf2 e python-docx abrem direto; o resto vira PNG.
_FORMATOS_ABERTOS_DIRETO = {"PNG", "JPEG"}

# Linha de identificacao do aluno -- valor exato do brief, verbatim.
LINHA_DE_IDENTIFICACAO = (
    "Nome: ____________________  Turma: ________  Data: ___/___/_____"
)

# Creditos do rodape -- valor exato das Global Constraints, verbatim.
CREDITOS_RODAPE = "Questões: INEP/ENEM, Fuvest, Comvest/Unicamp. Dados: enem.dev, BLUEX."

_COR_CINZA = (120, 120, 120)

_MARCADOR_DE_IMAGEM = re.compile(r"\[\[imagem:(\d+)\]\]")
# So' ** e __ -- o dataset do enem.dev nao usa titulo/item/backtick como o
# texto do modelo usa (ver cupcam/exportacao/markdown.py, que trata o caso
# geral). Aqui e' so' o que o dataset realmente produz.
_NEGRITO_OU_SUBLINHADO = re.compile(r"\*\*(.+?)\*\*|__(.+?)__", re.S)
# Escape de markdown que o enem.dev deixa no texto: "\[", "\*", "\_"...
_ESCAPE_DE_MARKDOWN = re.compile(r"\\([\[\]*_#()\-.!])")


def _limpar_markdown(texto):
    """Tira ** e __ do enunciado/alternativa do ENEM, deixando so' o conteudo.

    Marcador nunca chega cru no arquivo do aluno (mesma regra de
    cupcam/exportacao/markdown.py._limpar_marcacoes). Tambem desfaz o escape
    de markdown do enem.dev (`\\[`, `\\*`...): 3 de 237 questoes da amostra
    local sairiam com a barra invertida no texto.
    """
    sem_escape = _ESCAPE_DE_MARKDOWN.sub(r"\1", texto)
    return _NEGRITO_OU_SUBLINHADO.sub(
        lambda m: m.group(1) if m.group(1) is not None else m.group(2), sem_escape
    )


def _segmentos_do_texto(texto):
    """Texto com marcadores `[[imagem:ID]]` -> paragrafos de segmentos.

    Paragrafo separa por LINHA EM BRANCO (regra do brief) -- quebra de linha
    simples dentro do paragrafo e' so' embrulho do dataset, vira espaco. Cada
    paragrafo e' uma lista de tuplas `("texto", str)` / `("imagem", id)`, na
    ordem em que aparecem; o marcador NAO abre paragrafo novo, so' interrompe
    o texto no lugar onde a figura entra.
    """
    paragrafos = []
    for bruto in re.split(r"\n\s*\n", (texto or "").strip()):
        bruto = re.sub(r"\s*\n\s*", " ", bruto).strip()
        if not bruto:
            continue
        segmentos = []
        posicao = 0
        for marcador in _MARCADOR_DE_IMAGEM.finditer(bruto):
            antes = _limpar_markdown(bruto[posicao : marcador.start()]).strip()
            if antes:
                segmentos.append(("texto", antes))
            segmentos.append(("imagem", int(marcador.group(1))))
            posicao = marcador.end()
        resto = _limpar_markdown(bruto[posicao:]).strip()
        if resto:
            segmentos.append(("texto", resto))
        if segmentos:
            paragrafos.append(segmentos)
    return paragrafos


def _segmentos_da_questao(numero, questao):
    """Paragrafos do enunciado com "{numero}." colado no comeco do primeiro."""
    paragrafos = _segmentos_do_texto(questao["enunciado"])
    if not paragrafos:
        paragrafos = [[]]
    primeiro = paragrafos[0]
    if primeiro and primeiro[0][0] == "texto":
        primeiro[0] = ("texto", f"{numero}. {primeiro[0][1]}")
    else:
        primeiro.insert(0, ("texto", f"{numero}."))
    return paragrafos


def _segmentos_da_alternativa(alternativa):
    """Uma alternativa -> paragrafo de segmentos: "A) texto" e/ou imagem.

    `alternativa["texto"]` pode vir None quando a alternativa e' so' figura
    (`imagem_id` presente) -- comum em questao de grafico.
    """
    prefixo = f"{alternativa['letra']}) "
    texto = _limpar_markdown((alternativa.get("texto") or "").strip())
    segmentos = [("texto", f"{prefixo}{texto}".rstrip())]
    if alternativa.get("imagem_id"):
        segmentos.append(("imagem", alternativa["imagem_id"]))
    return segmentos


def _imagem_pronta(imagem_id):
    """(bytes que fpdf2 e python-docx abrem, largura em mm, altura em mm).

    Um lugar so' pra PDF e Word: busca no banco, abre com Pillow (que tambem
    valida), converte pra PNG o que nao e' PNG/JPEG, e devolve o tamanho
    NATURAL da figura. Quem desenha decide se precisa encolher.
    """
    dados = buscar_imagem(imagem_id)
    if dados is None:
        raise ValueError(
            f"a imagem {imagem_id} referenciada na questao sumiu do banco -- "
            "a questao nao pode sair sem a figura"
        )
    try:
        figura = Image.open(io.BytesIO(dados["bytes"]))
        figura.load()
    except Exception as erro:
        raise ValueError(
            f"não foi possível abrir a imagem {imagem_id} (tipo {dados['tipo']})"
        ) from erro

    largura_px, altura_px = figura.size
    if figura.format in _FORMATOS_ABERTOS_DIRETO:
        conteudo = dados["bytes"]
    else:
        # RGBA preserva a transparencia do GIF; PNG aceita os dois modos.
        buffer = io.BytesIO()
        figura.convert("RGBA").save(buffer, format="PNG")
        conteudo = buffer.getvalue()

    por_pixel = _MM_POR_POLEGADA / _PONTOS_POR_POLEGADA
    return conteudo, largura_px * por_pixel, altura_px * por_pixel


def _caber(largura, altura, largura_maxima, altura_maxima):
    """Tamanho final: o natural, reduzido (nunca ampliado) pra caber nos tetos."""
    escala = min(1.0, largura_maxima / largura, altura_maxima / altura)
    return largura * escala, altura * escala


def _exigir_questoes(questoes):
    if not questoes:
        raise ValueError("a lista está vazia -- não há questão para exportar")


# ------------------------------------------------------------------ PDF -----


class _PDFDaLista(FPDF):
    """FPDF com o rodape de creditos fixo, repetido em toda pagina."""

    def footer(self):
        self.set_y(-15)
        self.set_font(NOME_DA_FONTE, size=8)
        self.set_text_color(*_COR_CINZA)
        self.cell(0, 5, CREDITOS_RODAPE, align="C")
        self.set_text_color(0, 0, 0)


def _novo_pdf():
    pdf = _PDFDaLista()
    pdf.set_auto_page_break(auto=True, margin=MARGEM_MM)
    pdf.set_margins(MARGEM_MM, MARGEM_MM, MARGEM_MM)
    registrar_fonte(pdf)
    pdf.add_page()
    return pdf


def _titulo_no_pdf(pdf, titulo):
    pdf.set_font(NOME_DA_FONTE, "B", size=TAMANHO_DO_TITULO)
    pdf.multi_cell(0, ALTURA_DA_LINHA_MM + 2, titulo, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(2)


def _inserir_imagem_pdf(pdf, imagem_id):
    conteudo, largura_mm, altura_mm = _imagem_pronta(imagem_id)
    largura, altura = _caber(largura_mm, altura_mm, pdf.epw, pdf.eph)
    pdf.image(io.BytesIO(conteudo), w=largura, h=altura)
    pdf.ln(2)


def _escrever_paragrafos_pdf(pdf, paragrafos, tamanho=TAMANHO_DO_CORPO):
    for paragrafo in paragrafos:
        for tipo, valor in paragrafo:
            if tipo == "imagem":
                _inserir_imagem_pdf(pdf, valor)
                continue
            pdf.set_font(NOME_DA_FONTE, size=tamanho)
            pdf.multi_cell(0, ALTURA_DA_LINHA_MM, valor, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(1)


def _escrever_fonte_pdf(pdf, fonte):
    pdf.set_font(NOME_DA_FONTE, size=TAMANHO_DA_FONTE_QUESTAO)
    pdf.set_text_color(*_COR_CINZA)
    pdf.multi_cell(0, ALTURA_DA_LINHA_MM - 1, fonte, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(0, 0, 0)
    pdf.ln(3)


def gerar_lista_pdf(titulo, questoes):
    """Bytes do PDF da lista: titulo, linha de identificacao e as questoes."""
    _exigir_questoes(questoes)

    pdf = _novo_pdf()
    _titulo_no_pdf(pdf, titulo)

    pdf.set_font(NOME_DA_FONTE, size=TAMANHO_DO_CORPO)
    pdf.multi_cell(
        0, ALTURA_DA_LINHA_MM, LINHA_DE_IDENTIFICACAO, new_x=XPos.LMARGIN, new_y=YPos.NEXT
    )
    pdf.ln(4)

    for numero, questao in enumerate(questoes, start=1):
        _escrever_paragrafos_pdf(pdf, _segmentos_da_questao(numero, questao))
        for alternativa in questao["alternativas"]:
            _escrever_paragrafos_pdf(pdf, [_segmentos_da_alternativa(alternativa)])
        _escrever_fonte_pdf(pdf, questao["fonte"])

    return bytes(pdf.output())


def gerar_gabarito_pdf(titulo, questoes):
    """Bytes do PDF do gabarito: titulo + "Gabarito" + uma linha por questao."""
    _exigir_questoes(questoes)

    pdf = _novo_pdf()
    _titulo_no_pdf(pdf, titulo)

    pdf.set_font(NOME_DA_FONTE, "B", size=TAMANHO_DO_TITULO - 2)
    pdf.multi_cell(0, ALTURA_DA_LINHA_MM, "Gabarito", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(2)

    pdf.set_font(NOME_DA_FONTE, size=TAMANHO_DO_CORPO)
    for numero, questao in enumerate(questoes, start=1):
        linha = f"{numero}. {questao['gabarito']} — {questao['fonte']}"
        pdf.multi_cell(0, ALTURA_DA_LINHA_MM, linha, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    return bytes(pdf.output())


# ----------------------------------------------------------------- Word -----


def _novo_docx():
    documento = docx.Document()
    paragrafo_do_rodape = documento.sections[0].footer.paragraphs[0]
    paragrafo_do_rodape.text = CREDITOS_RODAPE
    paragrafo_do_rodape.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in paragrafo_do_rodape.runs:
        run.font.size = Pt(8)
        run.font.color.rgb = RGBColor(*_COR_CINZA)
    return documento


def _escrever_titulo_docx(documento, titulo):
    paragrafo = documento.add_paragraph()
    corrida = paragrafo.add_run(titulo)
    corrida.bold = True
    corrida.font.size = Pt(TAMANHO_DO_TITULO)


def _inserir_imagem_docx(documento, imagem_id):
    conteudo, largura_mm, altura_mm = _imagem_pronta(imagem_id)
    largura, altura = _caber(
        largura_mm / 10,
        altura_mm / 10,
        LARGURA_MAXIMA_DA_IMAGEM_DOCX_CM,
        ALTURA_MAXIMA_DA_IMAGEM_DOCX_CM,
    )
    documento.add_picture(io.BytesIO(conteudo), width=Cm(largura), height=Cm(altura))


def _escrever_paragrafos_docx(documento, paragrafos):
    for paragrafo in paragrafos:
        texto_acumulado = []
        for tipo, valor in paragrafo:
            if tipo == "texto":
                texto_acumulado.append(valor)
                continue
            if texto_acumulado:
                documento.add_paragraph(" ".join(texto_acumulado))
                texto_acumulado = []
            _inserir_imagem_docx(documento, valor)
        if texto_acumulado:
            documento.add_paragraph(" ".join(texto_acumulado))


def _escrever_fonte_docx(documento, fonte):
    paragrafo = documento.add_paragraph(fonte)
    for run in paragrafo.runs:
        run.font.size = Pt(TAMANHO_DA_FONTE_QUESTAO)
        run.font.color.rgb = RGBColor(*_COR_CINZA)


def gerar_lista_docx(titulo, questoes):
    """Bytes do .docx da lista: titulo, linha de identificacao e as questoes."""
    _exigir_questoes(questoes)

    documento = _novo_docx()
    _escrever_titulo_docx(documento, titulo)
    documento.add_paragraph(LINHA_DE_IDENTIFICACAO)

    for numero, questao in enumerate(questoes, start=1):
        _escrever_paragrafos_docx(documento, _segmentos_da_questao(numero, questao))
        for alternativa in questao["alternativas"]:
            _escrever_paragrafos_docx(documento, [_segmentos_da_alternativa(alternativa)])
        _escrever_fonte_docx(documento, questao["fonte"])

    saida = io.BytesIO()
    documento.save(saida)
    return saida.getvalue()


def gerar_gabarito_docx(titulo, questoes):
    """Bytes do .docx do gabarito: titulo + "Gabarito" + uma linha por questao."""
    _exigir_questoes(questoes)

    documento = _novo_docx()
    _escrever_titulo_docx(documento, titulo)

    subtitulo = documento.add_paragraph()
    corrida = subtitulo.add_run("Gabarito")
    corrida.bold = True

    for numero, questao in enumerate(questoes, start=1):
        documento.add_paragraph(f"{numero}. {questao['gabarito']} — {questao['fonte']}")

    saida = io.BytesIO()
    documento.save(saida)
    return saida.getvalue()
