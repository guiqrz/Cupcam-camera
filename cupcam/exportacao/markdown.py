"""Le o markdown que o modelo escreveu e devolve blocos neutros.

POR QUE BLOCOS, E NAO .pptx/PDF DIRETO
--------------------------------------
Os dois geradores consomem a MESMA lista. Uma correcao de parsing conserta os
dois formatos de uma vez, e este arquivo e' testavel sozinho, sem abrir
arquivo binario nenhum.

GEMEO NO FRONTEND — LER ANTES DE MUDAR
--------------------------------------
app-cupcam/src/components/ia/texto-formatado.tsx faz o MESMO parsing, em
TypeScript, pra desenhar a resposta na tela. Nao da' pra reusar (ele produz
elementos React), entao a logica e' duplicada de proposito: gerar no navegador
exigiria embutir fonte Unicode na mao pro PDF, que e' onde esse tipo de feature
fura. Mudou uma regra aqui? Confira o .tsx.
"""

import re
from dataclasses import dataclass

# Separador ANTES de lista, sempre: "* * *" tambem casa com "* item", e na
# ordem inversa um separador viraria bullet com "* *" do lado. O .tsx documenta
# a mesma armadilha — o "***" apareceu CRU na tela do professor em 07/08/2026.
_SEPARADOR = re.compile(r"^\s*([-*_])(?:\s*\1){2,}\s*$")
_TITULO = re.compile(r"^(#{1,6})\s+(.*)$")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")

# Marcacoes de trecho, da mais longa pra mais curta: "**" precisa vir antes de
# "*", senao o italico come a primeira metade do negrito.
#
# Cada padrao exige ABERTURA e FECHAMENTO com conteudo no meio (.+?), entao
# marcador solto fica como texto: "2 * 3 = 6" continua inteiro.
#
# O "_" exige fronteira de palavra dos dois lados. Sem isso, snake_case_aqui
# virava snakecaseaqui — nome de arquivo ou variavel no material do aluno
# sairia destruido. (Verificado em 08/08/2026: a primeira versao desta funcao,
# baseada em split/join por contagem par-impar, tinha exatamente esse bug.)
_PADROES_DE_MARCACAO = (
    re.compile(r"\*\*(.+?)\*\*", re.S),
    re.compile(r"`(.+?)`", re.S),
    re.compile(r"\*(.+?)\*", re.S),
    re.compile(r"(?<![\w_])_(.+?)_(?![\w_])", re.S),
)


@dataclass(frozen=True)
class Titulo:
    nivel: int
    texto: str


@dataclass(frozen=True)
class Paragrafo:
    texto: str


@dataclass(frozen=True)
class Item:
    texto: str


@dataclass(frozen=True)
class Separador:
    pass


def _limpar_marcacoes(texto):
    """Tira negrito, italico e codigo, deixando so' o conteudo.

    REMOVE em vez de converter: python-pptx e fpdf2 tratam formatacao parcial
    de formas diferentes e trabalhosas, e o ganho pro aluno e' quase nulo — ele
    quer o conteudo. O que NAO pode acontecer e' o "**" chegar cru no arquivo.

    Marcador sem par fica como texto: "2 * 3 = 6" nao pode virar "2 3 = 6", e
    uma marcacao nunca fechada nao pode engolir o resto da linha.
    """
    resultado = texto
    for padrao in _PADROES_DE_MARCACAO:
        resultado = padrao.sub(r"\1", resultado)
    return resultado


def analisar_markdown(texto):
    """Texto do modelo -> lista de blocos.

    Linha vazia e' descartada: no arquivo final o espacamento vem do layout,
    nao de paragrafo vazio.
    """
    blocos = []

    for linha in (texto or "").split("\n"):
        if not linha.strip():
            continue

        if _SEPARADOR.match(linha):
            blocos.append(Separador())
            continue

        titulo = _TITULO.match(linha)
        if titulo:
            blocos.append(
                Titulo(len(titulo.group(1)), _limpar_marcacoes(titulo.group(2)).strip())
            )
            continue

        item = _ITEM.match(linha)
        if item:
            blocos.append(Item(_limpar_marcacoes(item.group(1)).strip()))
            continue

        blocos.append(Paragrafo(_limpar_marcacoes(linha).strip()))

    return blocos
