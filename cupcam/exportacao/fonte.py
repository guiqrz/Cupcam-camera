"""Registra no fpdf2 a fonte Unicode que os PDFs do material usam.

POR QUE A FONTE E' EMBARCADA, E NAO A DO SISTEMA
------------------------------------------------
As fontes internas do fpdf2 (helvetica etc.) sao Latin-1. Com elas o fpdf2
LEVANTA FPDFUnicodeEncodingException em caractere fora da faixa — nao gera
arquivo corrompido em silencio, entao o modo de falha ja' e' seguro. O detalhe
que so' o teste real revelou em 08/08/2026: o primeiro caractere a quebrar foi
o TRAVESSAO ("—"), que o modelo usa o tempo todo, e nao o "a til" — acento
latino cabe no Latin-1, travessao nao. Um teste so' com "ao" teria passado.

Depender de fonte do sistema (`C:\\Windows\\Fonts\\arial.ttf`) funciona na
maquina do professor e falha em qualquer outro lugar — servidor Linux, outro
Windows sem Arial, container. A Poppins vai versionada junto do codigo
(subset com os 217 glifos que o portugues precisa, ~16 KB por peso) pra que o
PDF saia identico em qualquer maquina. Licenca OFL em `fontes/OFL.txt`.

Os pesos: 400 pro corpo, 600 pros titulos ("B"). O 700 acompanha o pacote mas
nao esta registrado — nao ha uso pra ele hoje, e cada peso registrado entra no
arquivo final.
"""

import os

_PASTA_DAS_FONTES = os.path.join(os.path.dirname(__file__), "fontes")

# (estilo do fpdf2, arquivo). "" e' o peso normal, "B" o negrito.
_PESOS = (
    ("", "Poppins-400.ttf"),
    ("B", "Poppins-600.ttf"),
)

NOME_DA_FONTE = "material"


class FonteIndisponivelError(RuntimeError):
    """A fonte embarcada nao foi encontrada no pacote.

    Falhar alto de proposito: gerar o PDF com a fonte interna Latin-1 poria
    material com acento quebrado na mao do aluno, e ninguem do outro lado tem
    como perceber que o arquivo saiu errado.
    """


def registrar_fonte(pdf, nome=NOME_DA_FONTE):
    """Registra os pesos da Poppins no documento, sob `nome`.

    Depois disso, `pdf.set_font(nome, size=...)` e `pdf.set_font(nome, "B",
    size=...)` funcionam com acento e travessao.
    """
    for estilo, arquivo in _PESOS:
        caminho = os.path.join(_PASTA_DAS_FONTES, arquivo)
        if not os.path.exists(caminho):
            raise FonteIndisponivelError(
                f"a fonte {arquivo} sumiu do pacote; sem ela o material sairia "
                "com os acentos e travessões quebrados"
            )
        pdf.add_font(nome, estilo, caminho)
