"""Deriva o titulo do slide a partir do tema da aula, nunca da data.

POR QUE ESTE ARQUIVO EXISTE
----------------------------
O professor viu em 08/08/2026 os slides saindo com "Aula de 2026-08-05" no
titulo. Data nao diz ao aluno o que ele vai estudar — o tema diz. Os topicos
ja existem nos blocos (`Item`), so' nao chegavam ao titulo porque o gerador
usava o texto do `Titulo` cru, e o modelo as vezes escreve so' a data ali.

REGRA DE OURO: NUNCA INVENTAR TEMA
-----------------------------------
Este material vai direto pro aluno. Se nao existe tema aproveitavel nos
blocos (nem item, nem paragrafo), a funcao devolve o texto original do
titulo — preferimos "Aula de 2026-08-05" cru a um tema fabricado.
"""

import re

from cupcam.exportacao.markdown import Item, Paragrafo, Titulo

# Casa "2026-08-06", "06/08/2026" e "06/08", com ou sem o prefixo "Aula de"
# (varios espacos, ou nenhum) na frente. Ancorado nas duas pontas (^...$)
# porque um titulo tipo "Revisao de 06/08" tem tema de verdade antes da data
# e nao pode cair nesta regra.
_SO_DATA = re.compile(
    r"^\s*(?:aula\s+de\s+)?(?:\d{4}-\d{2}-\d{2}|\d{2}/\d{2}(?:/\d{4})?)\s*$",
    re.IGNORECASE,
)

_TAMANHO_MAXIMO_RESUMO = 45


def _e_so_data(texto):
    """True quando o titulo nao carrega nada alem de uma data."""
    return bool(_SO_DATA.match(texto))


def _cortar_na_palavra(texto, tamanho=_TAMANHO_MAXIMO_RESUMO):
    """Corta `texto` perto de `tamanho`, sem partir palavra ao meio.

    Corta no ULTIMO espaco antes do limite, nao no primeiro depois — cortar
    depois estouraria o tamanho maximo que o slide/PDF reserva pro titulo.
    Sem espaco nenhum antes do limite (uma palavra gigante), corta no
    tamanho mesmo: nao ha fronteira melhor pra usar.
    """
    if len(texto) <= tamanho:
        return texto

    fatia = texto[:tamanho]
    ultimo_espaco = fatia.rfind(" ")
    if ultimo_espaco > 0:
        fatia = fatia[:ultimo_espaco]

    return fatia.rstrip(" ,.;:") + "…"


def derivar_titulo(blocos, padrao=""):
    """Blocos do markdown -> titulo do slide, priorizando o TEMA sobre a data.

    Ordem das regras (a primeira que se aplica vence):
    1. Titulo que ja tem tema escrito ("## Heranca genetica") -> usa como esta.
    2. Titulo que e' so' data ("## Aula de 2026-08-06") -> usa o primeiro
       `Item` que aparecer depois dele como tema.
    3. Sem item nenhum -> primeiras palavras do primeiro `Paragrafo`,
       cortadas na fronteira de palavra.
    4. Nada aproveitavel -> devolve o texto original do titulo (nunca inventa).

    Sem nenhum `Titulo` nos blocos, devolve `padrao` — nao ha o que derivar.
    """
    # Usa o ULTIMO Titulo da lista: e' a secao "atual" (documento com varias
    # aulas acumula varios titulos, e este e' o que estamos fechando agora).
    #
    # A busca teria que achar o INDICE deste titulo especifico pra saber onde
    # a secao dele comeca. `blocos.index(titulo)` pareceria equivalente, mas
    # as dataclasses de markdown.py sao frozen=True -> igualdade ESTRUTURAL,
    # e list.index() devolve a posicao do primeiro bloco IGUAL, nao deste
    # titulo. Duas aulas com o mesmo cabecalho de data colidiam: a segunda
    # secao herdava silenciosamente o indice da primeira e roubava o tema
    # dela. Por isso a busca abaixo compara por IDENTIDADE (`is`), nao por
    # valor — mesma armadilha e mesma correcao documentadas em
    # cupcam/ia/ferramentas/material.py sobre usar id() em vez de valor pra
    # identidade de registro.
    titulos = [bloco for bloco in blocos if isinstance(bloco, Titulo)]
    if not titulos:
        return padrao
    titulo = titulos[-1]
    indice_titulo = next(i for i, bloco in enumerate(blocos) if bloco is titulo)

    if not _e_so_data(titulo.texto):
        return titulo.texto

    # A partir daqui o titulo e' so' data: procura tema nos blocos que vem
    # depois dele especificamente, nao em qualquer item/paragrafo do
    # documento (um item de uma secao anterior nao e' o tema desta aula).
    blocos_seguintes = blocos[indice_titulo + 1 :]

    # `.strip()` no filtro: bloco so' de espaco nao e' tema aproveitavel (a
    # regra 4 e' quem decide o que fazer com um titulo sem nada de verdade
    # depois dele). Na pratica `analisar_markdown` ja descarta linha vazia,
    # mas esta funcao recebe `blocos` como dado externo — nao pode confiar
    # que quem os montou fez a mesma limpeza.
    primeiro_item = next(
        (bloco for bloco in blocos_seguintes if isinstance(bloco, Item) and bloco.texto.strip()),
        None,
    )
    if primeiro_item is not None:
        # Cortado igual ao paragrafo logo abaixo. Passou despercebido ate' o
        # review de 09/08/2026: um topico de 197 caracteres virava titulo
        # inteiro, a 32pt, enquanto o mesmo texto como Paragrafo era cortado em
        # 45. E' o caminho MAIS comum dos dois (topico de aula chega como
        # Item), justamente o que escapava da regra.
        return _cortar_na_palavra(primeiro_item.texto)

    primeiro_paragrafo = next(
        (
            bloco
            for bloco in blocos_seguintes
            if isinstance(bloco, Paragrafo) and bloco.texto.strip()
        ),
        None,
    )
    if primeiro_paragrafo is not None:
        return _cortar_na_palavra(primeiro_paragrafo.texto)

    return titulo.texto
