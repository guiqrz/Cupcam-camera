"""Transforma o material escrito pelo Cup AI em arquivo pro aluno.

Formatacao PURA: nao importa de cupcam.ia nem de cupcam.persistencia, nao le
banco, nao chama IA, nao faz rede. Recebe texto, devolve bytes. E' a mesma
natureza do cupcam/persistencia/diario.py — e pelo mesmo motivo: o que sai
daqui vai pro ALUNO, entao precisa ser auditavel linha a linha.
"""

from cupcam.exportacao.markdown import analisar_markdown
from cupcam.exportacao.pdf import gerar_pdf
from cupcam.exportacao.pdf_slides import gerar_pdf_slides
from cupcam.exportacao.pptx import gerar_pptx

__all__ = ["analisar_markdown", "gerar_pdf", "gerar_pdf_slides", "gerar_pptx"]
