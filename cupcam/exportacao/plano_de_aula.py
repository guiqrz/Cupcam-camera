"""Plano de aula em Word e PDF (29/09/2026).

Montado PELOS CAMPOS SALVOS, nunca pelo texto do modelo — mesma regra da lista
de exercicios. Ordem do plano formal da escola; as recomendacoes da turma vao
DEPOIS de uma quebra de pagina, sob "Notas para o professor": elas derivam de
engajamento e transcricao, e o plano formal costuma ir pra coordenacao
(CLAUDE.md: nenhuma tela/arquivo de coordenacao mostra transcricao).

Secao vazia sai com "—", nunca some: o professor precisa ver o que falta.
"""

import io
import re
import unicodedata
from datetime import date

import docx
from docx.enum.text import WD_BREAK
from docx.shared import Pt
from fpdf import FPDF
from fpdf.enums import XPos, YPos

from cupcam.exportacao.fonte import NOME_DA_FONTE, registrar_fonte
from cupcam.planejamento.campos import ROTULO_DA_BASE, minutos_totais

AVISO_BNCC = "Sugestão gerada por IA — confira os códigos no documento oficial da BNCC antes de entregar."
TITULO_DAS_NOTAS = "Notas para o professor — não faz parte do plano entregue"
VAZIO = "—"


def _data_br(iso):
    if not iso:
        return "____/____/______"
    return date.fromisoformat(iso).strftime("%d/%m/%Y")


def _rodape(hoje):
    return f"Gerado com Cup AI em {hoje.strftime('%d/%m/%Y')} — revise antes de entregar."


def _identificacao(plano):
    total = minutos_totais(plano["campos"])
    return [
        ("Escola", "______________________________"),
        ("Professor(a)", "______________________________"),
        ("Turma", plano["turma"]),
        ("Componente curricular", plano.get("materia") or "______________"),
        ("Data", _data_br(plano.get("data"))),
        ("Duração", f"{total} min" if total else "______"),
        ("Tema", plano["tema"]),
    ]


def _secoes_em_lista(campos):
    """(titulo, itens) das secoes que sao lista simples, na ordem do plano."""
    return [
        ("Objetivos", campos["objetivos"]),
        ("Conteúdos", campos["conteudos"]),
        ("Recursos", campos["recursos"]),
    ]


def nome_do_arquivo(plano):
    # O ordinal sai antes do NFKD: ele decompoe "º" em "o" e "1ºA" viraria "1oa".
    base = f"plano-{plano['turma']}-{plano['tema']}".replace("º", "").replace("ª", "")
    sem_acento = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-")[:80]


# ---------------------------------------------------------------- Word

def _lista_docx(documento, itens):
    if not itens:
        documento.add_paragraph(VAZIO)
        return
    for item in itens:
        documento.add_paragraph(item, style="List Bullet")


def gerar_plano_docx(plano, hoje=None):
    hoje = hoje or date.today()
    campos = plano["campos"]
    documento = docx.Document()
    documento.styles["Normal"].font.size = Pt(11)
    documento.add_heading(f"Plano de aula — {plano['tema']}", level=1)

    documento.add_heading("Identificação", level=2)
    tabela = documento.add_table(rows=0, cols=2)
    tabela.style = "Table Grid"
    for rotulo, valor in _identificacao(plano):
        celulas = tabela.add_row().cells
        celulas[0].text, celulas[1].text = rotulo, valor

    objetivos, conteudos, recursos = _secoes_em_lista(campos)
    documento.add_heading(objetivos[0], level=2)
    _lista_docx(documento, objetivos[1])

    documento.add_heading("Habilidades da BNCC", level=2)
    if campos["habilidades_bncc"]:
        for h in campos["habilidades_bncc"]:
            documento.add_paragraph(f"{h['codigo']} — {h['descricao']}".rstrip(" —"), style="List Bullet")
        documento.add_paragraph(AVISO_BNCC).runs[0].italic = True
    else:
        documento.add_paragraph(VAZIO)

    documento.add_heading(conteudos[0], level=2)
    _lista_docx(documento, conteudos[1])

    documento.add_heading("Metodologia", level=2)
    if campos["metodologia"]:
        tabela = documento.add_table(rows=1, cols=3)
        tabela.style = "Table Grid"
        for celula, titulo in zip(tabela.rows[0].cells, ("Etapa", "Tempo", "O que acontece")):
            celula.text = titulo
        for e in campos["metodologia"]:
            celulas = tabela.add_row().cells
            celulas[0].text = e["etapa"] or VAZIO
            celulas[1].text = f"{e['minutos']} min" if e["minutos"] else VAZIO
            celulas[2].text = e["descricao"] or VAZIO
    else:
        documento.add_paragraph(VAZIO)

    documento.add_heading(recursos[0], level=2)
    _lista_docx(documento, recursos[1])

    documento.add_heading("Avaliação", level=2)
    documento.add_paragraph(campos["avaliacao"] or VAZIO)

    documento.add_paragraph(_rodape(hoje)).runs[0].italic = True

    if campos["recomendacoes"]:
        documento.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        documento.add_heading(TITULO_DAS_NOTAS, level=2)
        for r in campos["recomendacoes"]:
            documento.add_paragraph(f"{r['texto']} ({ROTULO_DA_BASE[r['base']]})", style="List Bullet")

    saida = io.BytesIO()
    documento.save(saida)
    return saida.getvalue()


# ---------------------------------------------------------------- PDF

MARGEM = 18
LARGURA_UTIL = 210 - 2 * MARGEM


def _titulo_pdf(pdf, texto, tamanho=13):
    pdf.ln(3)
    pdf.set_font(NOME_DA_FONTE, "B", size=tamanho)
    pdf.multi_cell(LARGURA_UTIL, 7, texto, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font(NOME_DA_FONTE, size=11)


def _paragrafo_pdf(pdf, texto):
    pdf.multi_cell(LARGURA_UTIL, 6, texto, new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def _lista_pdf(pdf, itens):
    if not itens:
        _paragrafo_pdf(pdf, VAZIO)
        return
    for item in itens:
        _paragrafo_pdf(pdf, f"• {item}")


def gerar_plano_pdf(plano, hoje=None):
    hoje = hoje or date.today()
    campos = plano["campos"]
    pdf = FPDF(unit="mm", format="A4")
    pdf.set_margins(MARGEM, MARGEM, MARGEM)
    pdf.set_auto_page_break(auto=True, margin=MARGEM)
    registrar_fonte(pdf)
    pdf.add_page()

    _titulo_pdf(pdf, f"Plano de aula — {plano['tema']}", tamanho=16)
    _titulo_pdf(pdf, "Identificação")
    for rotulo, valor in _identificacao(plano):
        _paragrafo_pdf(pdf, f"{rotulo}: {valor}")

    objetivos, conteudos, recursos = _secoes_em_lista(campos)
    _titulo_pdf(pdf, objetivos[0])
    _lista_pdf(pdf, objetivos[1])

    _titulo_pdf(pdf, "Habilidades da BNCC")
    if campos["habilidades_bncc"]:
        _lista_pdf(pdf, [f"{h['codigo']} — {h['descricao']}".rstrip(" —") for h in campos["habilidades_bncc"]])
        pdf.set_font(NOME_DA_FONTE, "", size=10)
        _paragrafo_pdf(pdf, AVISO_BNCC)
        pdf.set_font(NOME_DA_FONTE, size=11)
    else:
        _paragrafo_pdf(pdf, VAZIO)

    _titulo_pdf(pdf, conteudos[0])
    _lista_pdf(pdf, conteudos[1])

    _titulo_pdf(pdf, "Metodologia")
    if campos["metodologia"]:
        for e in campos["metodologia"]:
            tempo = f" ({e['minutos']} min)" if e["minutos"] else ""
            _paragrafo_pdf(pdf, f"• {e['etapa'] or VAZIO}{tempo}: {e['descricao'] or VAZIO}")
    else:
        _paragrafo_pdf(pdf, VAZIO)

    _titulo_pdf(pdf, recursos[0])
    _lista_pdf(pdf, recursos[1])

    _titulo_pdf(pdf, "Avaliação")
    _paragrafo_pdf(pdf, campos["avaliacao"] or VAZIO)

    pdf.ln(4)
    pdf.set_font(NOME_DA_FONTE, "", size=9)
    _paragrafo_pdf(pdf, _rodape(hoje))

    if campos["recomendacoes"]:
        pdf.add_page()
        _titulo_pdf(pdf, TITULO_DAS_NOTAS)
        _lista_pdf(pdf, [f"{r['texto']} ({ROTULO_DA_BASE[r['base']]})" for r in campos["recomendacoes"]])

    return bytes(pdf.output())
