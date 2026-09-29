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

E uma que MUDA o comportamento: as imagens do BLUEX nao vem por URL.
`associated_images`, quando a linha tem imagem, e' uma lista de string com os
BYTES da imagem em base64 direto na linha do dataset (checado nas 566 linhas
com imagem, das 1422 da base toda -- todas base64, nenhuma URL nem caminho).
Sem URL pra baixar, `urls_de_imagem_do_bluex` nao tem o que devolver: decidir
como tratar bytes ja' embutidos (decodificar e gravar direto, por exemplo) e'
decisao de quem desenhar o importador, fora desta task. Por ora, toda questao
que precisaria de uma imagem assim e' descartada.
"""

import ast
import re

MOTIVOS = ("sem gabarito", "alternativa faltando", "imagem nao baixada",
           "imagem quebrada", "formato desconhecido")
_LETRAS = ("A", "B", "C", "D", "E")
_IMAGEM_MARKDOWN = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")
_PREFIXO_DA_ALTERNATIVA = re.compile(r"^\s*[a-eA-E]\)\s*")
_ID_BLUEX = re.compile(r"^(USP|UNICAMP)_(\d{4})_(\d+)")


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


def _tem_imagem_associada(linha):
    """`has_associated_images` e' bool na API viva; fixtures antigas usam string."""
    valor = linha.get("has_associated_images")
    return valor is True or valor == "True"


def urls_de_imagem_do_bluex(linha):
    """Sempre vazia: o BLUEX nao tem imagem por URL (ver o achado no topo do

    modulo). `associated_images` e' base64 cru embutido na linha, nao um link
    nem um caminho -- nao ha' nada aqui pra baixar.
    """
    return []


def converter_bluex(linha, imagem_por_url):
    from cupcam.questoes.assuntos import MATERIA_BLUEX

    origem = _ID_BLUEX.match(linha.get("id") or "")
    if origem is None or linha.get("alternatives_type") != "string":
        raise Descarte("formato desconhecido")

    urls = urls_de_imagem_do_bluex(linha)
    if _tem_imagem_associada(linha) and not urls:
        # A questao depende de uma imagem que so' existe embutida em base64:
        # sem URL pra baixar, ela fica sem a figura. Descarta em vez de
        # publicar uma questao incompleta.
        raise Descarte("imagem nao baixada")

    gabarito = (linha.get("answer") or "").strip().upper()
    if gabarito not in _LETRAS:
        raise Descarte("sem gabarito")

    textos = [_PREFIXO_DA_ALTERNATIVA.sub("", str(t)).strip() for t in _lista_python(linha.get("alternatives"))]
    if len(textos) != 5 or not all(textos):
        raise Descarte("alternativa faltando")

    usadas = [_conferir_url(u, imagem_por_url) for u in urls]
    enunciado = (linha.get("question") or "").strip()
    for imagem_id in usadas:
        enunciado += f"\n\n[[imagem:{imagem_id}]]"

    materia = next(
        (MATERIA_BLUEX[r] for r in _lista_python(linha.get("subject")) if r in MATERIA_BLUEX), None
    )
    return {
        "vestibular": "fuvest" if origem.group(1) == "USP" else "unicamp",
        "ano": int(origem.group(2)), "numero": int(origem.group(3)),
        "area": None, "materia": materia, "enunciado": enunciado,
        "alternativas": [{"letra": l, "texto": t, "imagem_id": None} for l, t in zip(_LETRAS, textos)],
        "gabarito": gabarito, "fonte_dataset": "bluex", "imagem_ids": usadas,
    }
