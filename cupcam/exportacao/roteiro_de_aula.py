"""Roteiro da aula em Word e PDF (01/10/2026).

Montado PELO ROTEIRO SALVO, nunca pelo texto do modelo — mesma regra do
plano. Diferente do plano, secao vazia de um bloco NAO aparece: o roteiro e'
pra estudar de cima a baixo, e "Exemplos: —" so' polui a leitura.
"""

import io
from datetime import date

import docx
from docx.shared import Pt
from fpdf import FPDF
from fpdf.enums import XPos, YPos

from cupcam.exportacao import plano_de_aula as exportacao_do_plano
from cupcam.exportacao.fonte import NOME_DA_FONTE, registrar_fonte
from cupcam.planejamento.campos import minutos_totais

AVISO_DO_ROTEIRO = "Material de estudo do professor — não é pra entregar."
_DIAS = ["dom", "seg", "ter", "qua", "qui", "sex", "sáb"]


def nome_do_arquivo(plano):
    return "roteiro-" + exportacao_do_plano.nome_do_arquivo(plano).removeprefix("plano-")


def _data_curta(iso):
    if not iso:
        return "sem data"
    dia = date.fromisoformat(iso)
    return f"{_DIAS[dia.isoweekday() % 7]}, {dia.strftime('%d/%m')}"


def _linha_de_identificacao(plano):
    total = minutos_totais(plano["campos"])
    partes = [plano["turma"], _data_curta(plano.get("data"))]
    if total:
        partes.append(f"{total} min")
    return " · ".join(partes)


def _cabecalho_do_bloco(numero, bloco):
    tempo = f" · {bloco['minutos']} min" if bloco.get("minutos") else ""
    return f"Bloco {numero} · {bloco['etapa'] or '—'}{tempo}"


def _secoes_do_bloco(bloco):
    """(titulo, linhas) so' das secoes com conteudo, na ordem do roteiro."""
    secoes = [
        ("Tópicos", [f"• {t}" for t in bloco["topicos"]]),
        ("O que dizer", [f"“{f}”" for f in bloco["falas"]]),
        ("Pergunte à turma", [
            linha
            for p in bloco["perguntas"]
            for linha in (f"? {p['pergunta']}",
                          *([f"Resposta esperada: {p['resposta_esperada']}"] if p["resposta_esperada"] else []))
        ]),
        ("Dúvidas prováveis", [
            linha
            for d in bloco["duvidas_provaveis"]
            for linha in (f"! {d['duvida']}",
                          *([f"Como responder: {d['como_responder']}"] if d["como_responder"] else []))
        ]),
        ("Exemplos e analogias", [f"• {e}" for e in bloco["exemplos"]]),
    ]
    return [(titulo, linhas) for titulo, linhas in secoes if linhas]


def _rodape(hoje):
    return f"Gerado com Cup AI em {hoje.strftime('%d/%m/%Y')} — revise antes de usar."


# ---------------------------------------------------------------- Word

def gerar_roteiro_docx(plano, roteiro, hoje=None):
    hoje = hoje or date.today()
    documento = docx.Document()
    documento.styles["Normal"].font.size = Pt(11)
    documento.add_heading(f"Roteiro da aula — {plano['tema']}", level=1)
    documento.add_paragraph(_linha_de_identificacao(plano))
    documento.add_paragraph(AVISO_DO_ROTEIRO).runs[0].italic = True

    if roteiro["abertura"]:
        documento.add_heading("Abertura", level=2)
        documento.add_paragraph(f"“{roteiro['abertura']}”")

    for numero, bloco in enumerate(roteiro["blocos"], start=1):
        documento.add_heading(_cabecalho_do_bloco(numero, bloco), level=2)
        for titulo, linhas in _secoes_do_bloco(bloco):
            documento.add_heading(titulo, level=3)
            for linha in linhas:
                documento.add_paragraph(linha)

    if roteiro["fechamento"]:
        documento.add_heading("Fechamento", level=2)
        documento.add_paragraph(f"“{roteiro['fechamento']}”")

    documento.add_paragraph(_rodape(hoje)).runs[0].italic = True
    saida = io.BytesIO()
    documento.save(saida)
    return saida.getvalue()


# ---------------------------------------------------------------- PDF

MARGEM = 18
LARGURA_UTIL = 210 - 2 * MARGEM


def _titulo_pdf(pdf, texto, tamanho):
    pdf.ln(3)
    pdf.set_font(NOME_DA_FONTE, "B", size=tamanho)
    pdf.multi_cell(LARGURA_UTIL, 7, texto, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font(NOME_DA_FONTE, size=11)


def _paragrafo_pdf(pdf, texto):
    pdf.multi_cell(LARGURA_UTIL, 6, texto, new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def gerar_roteiro_pdf(plano, roteiro, hoje=None):
    hoje = hoje or date.today()
    pdf = FPDF(unit="mm", format="A4")
    pdf.set_margins(MARGEM, MARGEM, MARGEM)
    pdf.set_auto_page_break(auto=True, margin=MARGEM)
    registrar_fonte(pdf)
    pdf.add_page()

    _titulo_pdf(pdf, f"Roteiro da aula — {plano['tema']}", 16)
    _paragrafo_pdf(pdf, _linha_de_identificacao(plano))
    _paragrafo_pdf(pdf, AVISO_DO_ROTEIRO)

    if roteiro["abertura"]:
        _titulo_pdf(pdf, "Abertura", 13)
        _paragrafo_pdf(pdf, f"“{roteiro['abertura']}”")

    for numero, bloco in enumerate(roteiro["blocos"], start=1):
        _titulo_pdf(pdf, _cabecalho_do_bloco(numero, bloco), 13)
        for titulo, linhas in _secoes_do_bloco(bloco):
            _titulo_pdf(pdf, titulo, 11)
            for linha in linhas:
                _paragrafo_pdf(pdf, linha)

    if roteiro["fechamento"]:
        _titulo_pdf(pdf, "Fechamento", 13)
        _paragrafo_pdf(pdf, f"“{roteiro['fechamento']}”")

    pdf.ln(4)
    pdf.set_font(NOME_DA_FONTE, size=9)
    _paragrafo_pdf(pdf, _rodape(hoje))
    return bytes(pdf.output())
