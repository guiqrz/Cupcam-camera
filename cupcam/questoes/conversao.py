"""Converte o que vem do enem.dev e do BLUEX no formato do banco (29/09/2026).

Funcoes PURAS: recebem o item da fonte e um mapa URL -> id da imagem ja'
baixada, e devolvem a questao pronta pra repositorio.gravar_questao -- ou
levantam Descarte com o motivo. Nada aqui baixa ou grava: isso e' do
tools/importar_questoes.py, que conta os descartes por motivo no relatorio.

Descartar e' o comportamento certo pra questao incompleta: uma questao sem a
figura de que ela depende, ou sem gabarito, chegaria ao aluno sem resposta
possivel ou com gabarito errado. Melhor um banco menor e inteiro.

Checagem contra a API viva (29/09/2026, datasets-server config=default/
split=questions -- os mesmos da task) achou duas coisas que a fixture original
nao previa:

  - `alternatives`, `associated_images` e `subject` chegam como LISTA de
    verdade, nao como string repr de lista python. `_lista_python` aceita os
    dois formatos porque a fixture com string continua sendo o formato de
    outras fontes/versoes e a API pode voltar a mudar.
  - `has_associated_images` chega como bool de verdade (True/False).

Achado revisto em 29/09/2026 (2a passada): as imagens do BLUEX nao vem por
URL -- `associated_images`, quando a linha tem imagem, e' uma lista de string
com os BYTES da imagem em base64 direto na linha do dataset (checado nas 566
linhas com imagem, das 1422 da base toda -- todas base64, nenhuma URL nem
caminho). Isso e' a MESMA fonte (BLUEX), so' que embutida em vez de linkada:
nao e' "inventar outra fonte" decodificar o que a propria linha ja' traz.
`imagens_do_bluex` decodifica cada string em bytes + mime (pela assinatura do
arquivo); `urls_de_imagem_do_bluex` devolve uma CHAVE SINTETICA por imagem
(nao uma URL de verdade, ja' que nao existe) na mesma ordem. Quem grava
(tools/importar_questoes.py, Task 6) chama `imagens_do_bluex`, grava os bytes
com `repositorio.gravar_imagem` e povoa `imagem_por_url` com essa chave
sintetica -- so' assim `converter_bluex` liga a imagem certa a' questao certa.
Base64 que nao decodifica, ou que decodifica pra algo sem assinatura de
PNG/JPEG/GIF conhecida, e' "imagem quebrada" (mesmo motivo do enem.dev pra
imagem corrompida).

Segundo achado: alguns ids da Unicamp 2021 repetem numero de questao entre
dois dias de prova (`UNICAMP_2021_47_day1` e `UNICAMP_2021_47_day2` sao DUAS
questoes diferentes, mas cairiam na MESMA chave (vestibular, ano, numero) que
`repositorio.gravar_questao` usa pra idempotencia -- a segunda seria perdida
em silencio, tratada como "questao repetida"). `_day1` (ou nenhum sufixo)
converte normal; `_day2` em diante descarta com o motivo novo
"numero repetido na origem" em vez de arriscar a colisao.
"""

import ast
import base64
import binascii
import re

MOTIVOS = ("sem gabarito", "alternativa faltando", "imagem nao baixada",
           "imagem quebrada", "formato desconhecido", "numero repetido na origem")
_LETRAS = ("A", "B", "C", "D", "E")
_IMAGEM_MARKDOWN = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")
_PREFIXO_DA_ALTERNATIVA = re.compile(r"^\s*[a-eA-E]\)\s*")
_ID_BLUEX = re.compile(r"^(USP|UNICAMP)_(\d{4})_(\d+)(?:_day(\d+))?$")
_ASSINATURA_PNG = b"\x89PNG\r\n\x1a\n"
_ASSINATURA_JPEG = b"\xff\xd8\xff"
_ASSINATURAS_GIF = (b"GIF87a", b"GIF89a")


class Descarte(Exception):
    def __init__(self, motivo):
        super().__init__(motivo)
        self.motivo = motivo


def _conferir_url(url, imagem_por_url):
    if "broken-image" in url:
        raise Descarte("imagem quebrada")
    if url not in imagem_por_url:
        raise Descarte("imagem nao baixada")
    return imagem_por_url[url]


def urls_de_imagem_do_enem(item):
    vistas = []
    candidatas = (
        _IMAGEM_MARKDOWN.findall(item.get("context") or "")
        + list(item.get("files") or [])
        + [a.get("file") for a in item.get("alternatives") or [] if a.get("file")]
    )
    for url in candidatas:
        if url not in vistas:
            vistas.append(url)
    return vistas


def converter_enem(item, imagem_por_url):
    gabarito = item.get("correctAlternative")
    if gabarito not in _LETRAS:
        raise Descarte("sem gabarito")

    usadas = []

    def _marcar(correspondencia):
        imagem_id = _conferir_url(correspondencia.group(1), imagem_por_url)
        usadas.append(imagem_id)
        return f"[[imagem:{imagem_id}]]"

    contexto = _IMAGEM_MARKDOWN.sub(_marcar, item.get("context") or "")
    for url in item.get("files") or []:
        imagem_id = _conferir_url(url, imagem_por_url)
        if imagem_id not in usadas:
            usadas.append(imagem_id)
            contexto += f"\n\n[[imagem:{imagem_id}]]"
    introducao = (item.get("alternativesIntroduction") or "").strip()
    enunciado = f"{contexto.strip()}\n\n{introducao}".strip() if introducao else contexto.strip()

    alternativas = []
    por_letra = {a.get("letter"): a for a in item.get("alternatives") or []}
    for letra in _LETRAS:
        alt = por_letra.get(letra)
        if alt is None:
            raise Descarte("alternativa faltando")
        imagem_id = _conferir_url(alt["file"], imagem_por_url) if alt.get("file") else None
        texto = (alt.get("text") or "").strip()
        if not texto and imagem_id is None:
            raise Descarte("alternativa faltando")
        if imagem_id is not None and imagem_id not in usadas:
            usadas.append(imagem_id)
        alternativas.append({"letra": letra, "texto": texto, "imagem_id": imagem_id})

    return {
        "vestibular": "enem", "ano": int(item["year"]), "numero": int(item["index"]),
        "area": item.get("discipline"), "materia": None, "enunciado": enunciado,
        "alternativas": alternativas, "gabarito": gabarito, "fonte_dataset": "enem.dev",
        "imagem_ids": usadas,
    }


def _lista_python(valor):
    """BLUEX ora serializa listas como repr de Python ("['a) x', 'b) y']"), ora

    (na API viva do datasets-server, checado em 29/09/2026) como lista de
    verdade -- aceita os dois pra nao depender de qual formato a fonte usa.
    """
    if isinstance(valor, list):
        return valor
    try:
        lido = ast.literal_eval(valor or "[]")
    except (ValueError, SyntaxError):
        raise Descarte("formato desconhecido")
    return lido if isinstance(lido, list) else []


def _id_da_linha(linha):
    """Acesso defensivo ao id: sem ele nao da pra montar a chave sintetica nem

    saber o vestibular/ano/numero (e' o mesmo campo que `converter_bluex` usa
    com `_ID_BLUEX`) -- formato desconhecido, nunca KeyError.
    """
    id_ = linha.get("id")
    if not id_:
        raise Descarte("formato desconhecido")
    return id_


def urls_de_imagem_do_bluex(linha):
    """Uma chave sintetica por imagem, na ordem de `associated_images`.

    Nao e' URL de verdade (o BLUEX nao tem uma -- ver o topo do modulo): e' so'
    o identificador que liga cada imagem decodificada por `imagens_do_bluex` a'
    posicao dela na linha, pro importador povoar `imagem_por_url` e
    `converter_bluex` achar a imagem certa.
    """
    id_ = _id_da_linha(linha)
    quantidade = len(_lista_python(linha.get("associated_images")))
    return [f"bluex:{id_}:{i}" for i in range(quantidade)]


def imagens_do_bluex(linha):
    """Decodifica as imagens da linha (base64 cru, ver o topo do modulo).

    Devolve (chave, bytes, mime) na mesma ordem/chave de
    `urls_de_imagem_do_bluex`. O mime vem da assinatura dos bytes decodificados
    (PNG/JPEG/GIF), nao do texto: e' o jeito de confirmar que o base64 virou
    uma imagem de verdade, nao lixo. Base64 invalido ou sem assinatura
    conhecida e' "imagem quebrada" -- mesmo motivo do enem.dev pra imagem
    corrompida, porque o problema e' o mesmo (a imagem que a questao precisa
    nao esta usavel).

    O base64 chega sem espaco/quebra de linha na maioria das linhas, mas o
    `validate=True` do `b64decode` rejeita ate' um "\n" no meio de um base64
    por sinal valido -- e' assim que RFC 2045 (MIME) costuma vir, quebrado a
    cada 76 colunas. Tirar o whitespace ANTES de validar evita descartar
    imagem boa por causa da formatacao, sem abrir mao de pegar lixo de
    verdade (caracter invalido continua estourando `binascii.Error`).
    """
    id_ = _id_da_linha(linha)
    imagens = []
    for i, codificado in enumerate(_lista_python(linha.get("associated_images"))):
        limpo = "".join(str(codificado).split())
        try:
            dados = base64.b64decode(limpo, validate=True)
        except (ValueError, binascii.Error):
            raise Descarte("imagem quebrada")
        if dados.startswith(_ASSINATURA_PNG):
            mime = "image/png"
        elif dados.startswith(_ASSINATURA_JPEG):
            mime = "image/jpeg"
        elif dados.startswith(_ASSINATURAS_GIF):
            mime = "image/gif"
        else:
            raise Descarte("imagem quebrada")
        imagens.append((f"bluex:{id_}:{i}", dados, mime))
    return imagens


def chave_bluex(linha):
    """(vestibular, ano, numero) a partir do id da linha, ou None se nao bate.

    So' o suficiente pra `tools/importar_questoes.py` checar idempotencia
    (`repositorio.existe_questao`) ANTES de baixar/gravar imagem -- nao valida
    o resto da linha (isso e' `converter_bluex`, chamado depois). Reusa a MESMA
    regex de `converter_bluex` de proposito: reescrever o parsing do id em dois
    lugares e' como duas fontes de verdade divergem sem ninguem notar.

    Dia 2+ (`_dayN`, N>1) devolve None: essa linha nunca deve casar com uma
    questao ja' existente pela chave (vestibular, ano, numero) -- ela e' sempre
    NOVA (ou um descarte de "numero repetido na origem", decidido por
    `converter_bluex`), nunca um "ja existia".
    """
    origem = _ID_BLUEX.match(linha.get("id") or "")
    if origem is None:
        return None
    dia = origem.group(4)
    if dia is not None and int(dia) > 1:
        return None
    vestibular = "fuvest" if origem.group(1) == "USP" else "unicamp"
    return vestibular, int(origem.group(2)), int(origem.group(3))


# O BLUEX marca ONDE a figura entra com "[IMAGE N]" (N = indice em
# associated_images). Medido na base real em 29/09/2026: 679 marcadores em 583
# enunciados e 51 alternativas, sempre nesse formato. Sem trocar, o arquivo do
# aluno saia com "[IMAGE 0]" escrito e a figura no fim da questao.
_MARCADOR_DO_BLUEX = re.compile(r"\[IMAGE (\d+)\]")


def _trocar_marcadores_do_bluex(texto, usadas, na_alternativa=False):
    """Troca "[IMAGE N]" pelo marcador do banco. Devolve (texto, indices citados).

    No enunciado vira `[[imagem:ID]]` no mesmo lugar. Na alternativa o marcador
    SAI do texto (a figura vai no `imagem_id` dela). Indice sem imagem
    correspondente -> Descarte "imagem nao baixada": a figura que o texto cita
    nao existe, e a questao nao pode sair sem ela.
    """
    indices = []

    def _trocar(correspondencia):
        indice = int(correspondencia.group(1))
        if indice >= len(usadas):
            raise Descarte("imagem nao baixada")
        indices.append(indice)
        return "" if na_alternativa else f"[[imagem:{usadas[indice]}]]"

    trocado = _MARCADOR_DO_BLUEX.sub(_trocar, texto)
    return trocado.strip(), indices


def converter_bluex(linha, imagem_por_url):
    from cupcam.questoes.assuntos import MATERIA_BLUEX

    origem = _ID_BLUEX.match(linha.get("id") or "")
    if origem is None or linha.get("alternatives_type") != "string":
        raise Descarte("formato desconhecido")
    dia = origem.group(4)
    if dia is not None and int(dia) > 1:
        # UNICAMP_2021_47_day1 e UNICAMP_2021_47_day2 sao questoes DIFERENTES
        # mas cairiam na mesma chave (vestibular, ano, numero) do banco -- a
        # segunda seria perdida em silencio pela idempotencia de
        # repositorio.gravar_questao. Descarta em vez de colidir.
        raise Descarte("numero repetido na origem")

    urls = urls_de_imagem_do_bluex(linha)

    # R12 (achado real contra o datasets-server, 29/09/2026): a Unicamp tem 4
    # alternativas (A-D) em vez de 5 -- as 685 questoes de texto da Unicamp na
    # base real vinham TODAS com 4, e o "== 5" fixo descartava o vestibular
    # INTEIRO por "alternativa faltando". As letras validas (e as validas pro
    # gabarito) dependem de quantas a linha tem: sem isso, um gabarito "E"
    # numa questao Unicamp de 4 alternativas passaria como valido por
    # acidente (E nunca foi oferecida). Fuvest continua com 5 (A-E).
    brutas = _lista_python(linha.get("alternatives"))
    if len(brutas) not in (4, 5):
        raise Descarte("alternativa faltando")
    letras = _LETRAS[: len(brutas)]

    gabarito = (linha.get("answer") or "").strip().upper()
    if gabarito not in letras:
        raise Descarte("sem gabarito")

    usadas = [_conferir_url(u, imagem_por_url) for u in urls]
    referenciadas = set()

    enunciado, indices = _trocar_marcadores_do_bluex(linha.get("question") or "", usadas)
    referenciadas.update(indices)

    alternativas = []
    for letra, bruta in zip(letras, brutas):
        texto, indices = _trocar_marcadores_do_bluex(
            _PREFIXO_DA_ALTERNATIVA.sub("", str(bruta)), usadas, na_alternativa=True
        )
        if len(indices) > 1:
            # Uma alternativa so' tem lugar pra UMA figura (imagem_id). Duas
            # nao cabem no formato, e sair sem uma delas mudaria a alternativa.
            raise Descarte("formato desconhecido")
        imagem_id = usadas[indices[0]] if indices else None
        if not texto and imagem_id is None:
            raise Descarte("alternativa faltando")
        referenciadas.update(indices)
        alternativas.append({"letra": letra, "texto": texto, "imagem_id": imagem_id})

    # Figura que o texto nunca citou (29 questoes da base real) vai pro fim do
    # enunciado, como antes: melhor no fim do que fora da questao.
    for indice, imagem_id in enumerate(usadas):
        if indice not in referenciadas:
            enunciado += f"\n\n[[imagem:{imagem_id}]]"

    materia = next(
        (MATERIA_BLUEX[r] for r in _lista_python(linha.get("subject")) if r in MATERIA_BLUEX), None
    )
    return {
        "vestibular": "fuvest" if origem.group(1) == "USP" else "unicamp",
        "ano": int(origem.group(2)), "numero": int(origem.group(3)),
        "area": None, "materia": materia, "enunciado": enunciado,
        "alternativas": alternativas,
        "gabarito": gabarito, "fonte_dataset": "bluex", "imagem_ids": usadas,
    }
