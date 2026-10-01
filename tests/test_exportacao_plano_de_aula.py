"""Arquivo do plano de aula (29/09/2026)."""

import io
from datetime import date

import docx
import pypdf

from cupcam.exportacao import plano_de_aula as exportar

PLANO = {
    "id": 7, "turma": "1ºA", "materia": "Biologia", "data": "2026-10-06", "tema": "Fotossíntese",
    "campos": {
        "objetivos": ["Explicar a fotossíntese"],
        "habilidades_bncc": [{"codigo": "EM13CNT202", "descricao": "Analisar processos"}],
        "conteudos": ["Clorofila"],
        "metodologia": [
            {"etapa": "Retomada", "minutos": 5, "descricao": "Pergunta inicial"},
            {"etapa": "Explicação", "minutos": 20, "descricao": "Quadro"},
        ],
        "recursos": ["Quadro"], "avaliacao": "Pergunta de saída",
        "recomendacoes": [{"texto": "RECOMENDACAO-SENTINELA", "base": "engajamento"}],
    },
}
HOJE = date(2026, 9, 29)


def _texto_docx(dados):
    documento = docx.Document(io.BytesIO(dados))
    partes = [p.text for p in documento.paragraphs]
    for tabela in documento.tables:
        for linha in tabela.rows:
            partes.extend(c.text for c in linha.cells)
    return "\n".join(partes)


def _paginas_pdf(dados):
    return [p.extract_text() for p in pypdf.PdfReader(io.BytesIO(dados)).pages]


def test_docx_tem_todas_as_secoes_e_avisos():
    texto = _texto_docx(exportar.gerar_plano_docx(PLANO, hoje=HOJE))
    for trecho in ["Identificação", "Objetivos", "Habilidades da BNCC", "EM13CNT202", "Conteúdos",
                   "Metodologia", "Retomada", "Recursos", "Avaliação", "1ºA", "Fotossíntese",
                   "06/10/2026", "25 min", exportar.AVISO_BNCC,
                   "Gerado com Cup AI em 29/09/2026 — revise antes de entregar.",
                   exportar.TITULO_DAS_NOTAS, "RECOMENDACAO-SENTINELA", "Engajamento da turma"]:
        assert trecho in texto, trecho


def test_docx_notas_depois_de_quebra_de_pagina():
    documento = docx.Document(io.BytesIO(exportar.gerar_plano_docx(PLANO, hoje=HOJE)))
    xml = documento.element.body.xml
    assert xml.index('w:type="page"') < xml.index("RECOMENDACAO-SENTINELA")


def test_pdf_notas_so_na_ultima_pagina():
    paginas = _paginas_pdf(exportar.gerar_plano_pdf(PLANO, hoje=HOJE))
    assert len(paginas) >= 2
    assert all("RECOMENDACAO-SENTINELA" not in p for p in paginas[:-1])
    assert "RECOMENDACAO-SENTINELA" in paginas[-1]
    assert "EM13CNT202" in "".join(paginas)


def test_secao_vazia_sai_com_travessao():
    vazio = {**PLANO, "data": None, "materia": None,
             "campos": {**PLANO["campos"], "recursos": [], "habilidades_bncc": [], "recomendacoes": []}}
    texto = _texto_docx(exportar.gerar_plano_docx(vazio, hoje=HOJE))
    assert "Recursos\n—" in texto or "Recursos" in texto and "—" in texto
    assert exportar.TITULO_DAS_NOTAS not in texto  # sem recomendacao, sem pagina de notas


def test_nome_do_arquivo_sem_acento_nem_espaco():
    assert exportar.nome_do_arquivo(PLANO) == "plano-1a-fotossintese"
