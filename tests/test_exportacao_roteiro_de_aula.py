"""Arquivo do roteiro da aula (01/10/2026)."""

import io
from datetime import date

import docx
import pypdf

from cupcam.exportacao import roteiro_de_aula as exportar

PLANO = {"id": 7, "turma": "1ºA", "data": "2026-10-06", "tema": "Mutações",
         "campos": {"metodologia": [{"etapa": "Início", "minutos": 10, "descricao": "d"},
                                    {"etapa": "Fim", "minutos": 5, "descricao": "d"}]}}
ROTEIRO = {
    "abertura": "ABERTURA-X",
    "blocos": [
        {"etapa": "Início", "minutos": 10, "topicos": ["TOPICO-X"], "falas": ["FALA-X"],
         "perguntas": [{"pergunta": "PERGUNTA-X", "resposta_esperada": "RESPOSTA-X"}],
         "duvidas_provaveis": [{"duvida": "DUVIDA-X", "como_responder": "COMO-X"}],
         "exemplos": ["EXEMPLO-X"]},
        {"etapa": "Fim", "minutos": 5, "topicos": [], "falas": [], "perguntas": [],
         "duvidas_provaveis": [], "exemplos": []},
    ],
    "fechamento": "FECHAMENTO-X",
}
HOJE = date(2026, 10, 1)


def _texto_docx(dados):
    return "\n".join(p.text for p in docx.Document(io.BytesIO(dados)).paragraphs)


def _texto_pdf(dados):
    return "\n".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(dados)).pages)


def test_docx_tem_tudo():
    texto = _texto_docx(exportar.gerar_roteiro_docx(PLANO, ROTEIRO, hoje=HOJE))
    for trecho in ["Roteiro da aula — Mutações", "1ºA", "ter, 06/10", "15 min", exportar.AVISO_DO_ROTEIRO,
                   "ABERTURA-X", "Bloco 1 · Início · 10 min", "Tópicos", "TOPICO-X", "O que dizer", "FALA-X",
                   "Pergunte à turma", "PERGUNTA-X", "Resposta esperada: RESPOSTA-X", "Dúvidas prováveis",
                   "DUVIDA-X", "Como responder: COMO-X", "Exemplos e analogias", "EXEMPLO-X",
                   "Bloco 2 · Fim · 5 min", "FECHAMENTO-X",
                   "Gerado com Cup AI em 01/10/2026 — revise antes de usar."]:
        assert trecho in texto, trecho


def test_secao_vazia_nao_aparece():
    texto = _texto_docx(exportar.gerar_roteiro_docx(PLANO, ROTEIRO, hoje=HOJE))
    depois_do_bloco_2 = texto.split("Bloco 2 · Fim · 5 min")[1]
    assert "Tópicos" not in depois_do_bloco_2 and "O que dizer" not in depois_do_bloco_2


def test_pdf_tem_o_essencial():
    texto = _texto_pdf(exportar.gerar_roteiro_pdf(PLANO, ROTEIRO, hoje=HOJE))
    for trecho in ["ABERTURA-X", "PERGUNTA-X", "COMO-X", "FECHAMENTO-X"]:
        assert trecho in texto, trecho


def test_etapa_sem_nome_sai_com_travessao():
    sem_nome = {**ROTEIRO, "blocos": [{**ROTEIRO["blocos"][0], "etapa": ""}]}
    assert "Bloco 1 · — · 10 min" in _texto_docx(exportar.gerar_roteiro_docx(PLANO, sem_nome, hoje=HOJE))


def test_nome_do_arquivo():
    assert exportar.nome_do_arquivo(PLANO) == "roteiro-1a-mutacoes"
