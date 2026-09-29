"""Importador do banco de questoes: ENEM (enem.dev) e Fuvest/Unicamp (BLUEX).

O QUE FAZ
---------
Baixa questoes de vestibular com as imagens que elas usam, grava tudo no
banco de questoes (cupcam/questoes/repositorio.py) e, opcionalmente, etiqueta
cada questao por materia + 1 a 3 assuntos via Gemini
(cupcam/questoes/etiquetagem.py). E' a unica porta de ENTRADA do banco de
questoes -- depois de rodado, o Cup AI so' LE o que ja' esta gravado
(cupcam/questoes/repositorio.py busca, nunca importa).

QUANTO TEMPO LEVA
------------------
~20-30 minutos pra importar as duas fontes inteiras (ENEM anos disponiveis +
BLUEX completo) e etiquetar tudo. O gargalo e' rede/rate-limit do enem.dev e o
volume de chamadas ao Gemini na etiquetagem -- nao CPU local.

RODA UMA VEZ
------------
E' idempotente pela chave (vestibular, ano, numero): rodar de nome' nunca
duplica, so' soma em "ja existiam". Rodar so' --so-etiquetar depois de
importar mais fontes tambem e' seguro (so' pega o que ainda esta sem
etiqueta).

COMO RODAR CONTRA O TURSO (producao)
-------------------------------------
Com CUPCAM_TURSO_URL e CUPCAM_TURSO_TOKEN definidas no ambiente (o comando
exato de configuracao esta na Task 14). Sem `--sim`, o script SEMPRE mostra
"Banco de destino: TURSO (producao)" e pede Enter antes de gravar -- e aborta
se nao houver terminal interativo pra confirmar.

USO
    py tools/importar_questoes.py --fonte todas        (ENEM 2009-2023 + BLUEX: o da publicacao)
    py tools/importar_questoes.py --fonte enem --anos 2019 2020 2021
    py tools/importar_questoes.py --fonte bluex
    py tools/importar_questoes.py --fonte todas --anos 2019 2020 --sim
    py tools/importar_questoes.py --so-etiquetar --materia Matemática
    py tools/importar_questoes.py --fonte enem --anos 2019 --limite 30 --sem-etiquetar --sim
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field

# Permite rodar como script direto (`py tools/importar_questoes.py`), nao so'
# como modulo (`py -m tools.importar_questoes`): executado direto, o Python
# poe SO' a pasta tools/ no sys.path, e os imports de cupcam.* abaixo
# quebrariam com ModuleNotFoundError sem a raiz do projeto tambem la'.
_RAIZ_DO_PROJETO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _RAIZ_DO_PROJETO not in sys.path:
    sys.path.insert(0, _RAIZ_DO_PROJETO)

from cupcam.ia import preferencias
from cupcam.persistencia.banco import DB_PATH, usando_turso
from cupcam.questoes import repositorio
from cupcam.questoes.conversao import (
    Descarte,
    chave_bluex,
    converter_bluex,
    converter_enem,
    imagens_do_bluex,
    urls_de_imagem_do_enem,
)
from cupcam.questoes import etiquetagem

USER_AGENT = "cupcam-importador"
TIMEOUT_SEGUNDOS = 30

ENEM_URL = "https://api.enem.dev/v1/exams/{ano}/questions"
# Anos que o enem.dev publica (medido em 27/09/2026, spec §3/§6). E' o padrao
# de --anos: o comando da publicacao (`--fonte todas`) importa todos.
ANOS_DO_ENEM = tuple(range(2009, 2024))
ENEM_PAGINA = 50

BLUEX_URL = (
    "https://datasets-server.huggingface.co/rows"
    "?dataset=portuguese-benchmark-datasets/BLUEX&config=default&split=questions"
)
BLUEX_PAGINA = 100

# R13 (achado real 29/09/2026: o datasets-server do BLUEX devolveu 502 numa
# checagem ao vivo): erro TRANSITORIO -- 429 do enem.dev, 5xx, timeout e erro
# de rede/conexao -- tenta de novo em vez de descartar a pagina inteira ou
# abortar a importacao por uma falha passageira do lado do servidor. Ate'
# TENTATIVAS_TRANSITORIO tentativas; na ultima, o erro sobe e para a rodada
# com uma mensagem clara -- como a importacao e' idempotente, o que ja' foi
# gravado fica, e rodar de novo retoma dai' (conta em `ja_existiam`).
TENTATIVAS_TRANSITORIO = 5
ESPERA_429_SEGUNDOS = 10  # fixa: e' limite de COTA, esperar mais nao ajuda
ESPERAS_CRESCENTES = (2, 4, 8, 16)  # 5xx/rede: crescente, uma por tentativa (exceto a ultima)


@dataclass
class Relatorio:
    importadas: int = 0
    ja_existiam: int = 0
    descartes: Counter = field(default_factory=Counter)
    imagens: int = 0
    bytes_de_imagem: int = 0


def _tipo_da_imagem(url):
    """Tipo MIME pela extensao da URL. Sem extensao reconhecida, assume PNG."""
    baixo = url.lower().split("?")[0]
    if baixo.endswith(".png"):
        return "image/png"
    if baixo.endswith(".jpg") or baixo.endswith(".jpeg"):
        return "image/jpeg"
    return "image/png"


def _apagar(ids):
    if ids:
        repositorio.apagar_imagens(ids)


# --------------------------------------------------------------------------
# ENEM
# --------------------------------------------------------------------------

def _cabecalho(cabecalhos, nome):
    """Busca um cabecalho HTTP sem se importar com maiusc/minusc do nome."""
    if not cabecalhos:
        return None
    alvo = nome.lower()
    for chave, valor in cabecalhos.items():
        if chave.lower() == alvo:
            return valor
    return None


def _esperar_se_limite_zerado(cabecalhos, dormir):
    """`X-Ratelimit-Remaining` = 0: espera o `X-Ratelimit-Reset` (em ms) antes

    da PROXIMA chamada, pra nao estourar o limite do enem.dev.
    """
    restante = _cabecalho(cabecalhos, "X-Ratelimit-Remaining")
    reset_ms = _cabecalho(cabecalhos, "X-Ratelimit-Reset")
    if restante is None or reset_ms is None:
        return
    try:
        if int(restante) <= 0:
            dormir(max(int(reset_ms), 0) / 1000)
    except (TypeError, ValueError):
        pass  # cabecalho com lixo: nao trava a importacao por isso


def _chamar_com_retentativas(chamar, dormir):
    """Chama `chamar()` (uma closure sem argumento) tolerando erro TRANSITORIO:

    429 (espera fixa `ESPERA_429_SEGUNDOS`), 5xx, timeout e erro de rede
    (`OSError` que nao seja um HTTPError 4xx "de verdade", ex. 404 -- esse
    nao e' transitorio, tentar de novo nao muda nada, sobe na hora).

    Usada tanto pra `baixar_json` quanto pra `baixar_bytes` (R13): as duas
    tem o mesmo contrato de erro (`urllib.error.HTTPError`/`OSError`), entao
    um retry generico serve pras duas sem duplicar o laco.

    Na ultima tentativa, deixa o erro ORIGINAL subir (mensagem clara de
    verdade, nao uma reembalada) -- quem chama decide o que fazer: parar a
    rodada inteira (paginacao) ou descartar so' aquele item (imagem).
    """
    for tentativa in range(1, TENTATIVAS_TRANSITORIO + 1):
        ultima = tentativa == TENTATIVAS_TRANSITORIO
        try:
            return chamar()
        except urllib.error.HTTPError as erro:
            transitorio = erro.code == 429 or erro.code >= 500
            if not transitorio or ultima:
                raise
            dormir(ESPERA_429_SEGUNDOS if erro.code == 429 else ESPERAS_CRESCENTES[tentativa - 1])
        except OSError:
            # Timeout, DNS, conexao recusada etc -- HTTPError ja' foi tratado
            # acima (e' subclasse de OSError, mas com codigo pra decidir se e'
            # transitorio); aqui e' sempre erro de rede, sempre vale tentar.
            if ultima:
                raise
            dormir(ESPERAS_CRESCENTES[tentativa - 1])


def _obter_pagina_enem(baixar_json, url, dormir):
    """Uma pagina do enem.dev, com retry em erro transitorio e espera pro rate limit."""
    dados, cabecalhos = _chamar_com_retentativas(lambda: baixar_json(url), dormir)
    _esperar_se_limite_zerado(cabecalhos, dormir)
    return dados


def _baixar_imagens_enem(item, baixar_bytes, dormir):
    """Baixa e grava cada imagem do item (com retry em erro transitorio --

    R13). Levanta Descarte se uma imagem nao baixar mesmo depois das
    retentativas, apagando ANTES as que ja' tinham sido gravadas nesta mesma
    chamada (nao fica imagem orfa pra tras).

    Devolve (imagem_por_url, ids_gravados, bytes_totais).
    """
    imagem_por_url = {}
    ids = []
    total_bytes = 0
    for url in urls_de_imagem_do_enem(item):
        try:
            dados, _ = _chamar_com_retentativas(lambda u=url: baixar_bytes(u), dormir)
        except OSError:
            _apagar(ids)
            raise Descarte("imagem nao baixada")
        imagem_id = repositorio.gravar_imagem(dados, _tipo_da_imagem(url))
        ids.append(imagem_id)
        imagem_por_url[url] = imagem_id
        total_bytes += len(dados)
    return imagem_por_url, ids, total_bytes


def _importar_item_enem(item, baixar_bytes, relatorio, dormir):
    ano, numero = int(item["year"]), int(item["index"])
    if repositorio.existe_questao("enem", ano, numero):
        relatorio.ja_existiam += 1
        return

    ids = []
    try:
        imagem_por_url, ids, total_bytes = _baixar_imagens_enem(item, baixar_bytes, dormir)
        questao = converter_enem(item, imagem_por_url)
    except Descarte as descarte:
        _apagar(ids)  # no-op se a imagem ja' foi apagada dentro de _baixar_imagens_enem
        relatorio.descartes[descarte.motivo] += 1
        return

    questao_id = repositorio.gravar_questao(questao)
    if questao_id is None:
        # Corrida rara (mesma chave gravada entre a checagem e agora): desfaz
        # a imagem em vez de deixa-la sem dono.
        _apagar(ids)
        relatorio.ja_existiam += 1
        return

    relatorio.importadas += 1
    relatorio.imagens += len(ids)
    relatorio.bytes_de_imagem += total_bytes


def importar_enem(baixar_json, baixar_bytes, anos, limite=None, dormir=time.sleep):
    relatorio = Relatorio()
    for ano in anos:
        offset = 0
        while True:
            if limite is not None and relatorio.importadas >= limite:
                return relatorio
            url = f"{ENEM_URL.format(ano=ano)}?limit={ENEM_PAGINA}&offset={offset}"
            pagina = _obter_pagina_enem(baixar_json, url, dormir)
            for item in pagina.get("questions", []):
                if limite is not None and relatorio.importadas >= limite:
                    return relatorio
                _importar_item_enem(item, baixar_bytes, relatorio, dormir)
            if not pagina.get("metadata", {}).get("hasMore"):
                break
            offset += ENEM_PAGINA
    return relatorio


# --------------------------------------------------------------------------
# BLUEX
# --------------------------------------------------------------------------

def _importar_linha_bluex(linha, relatorio):
    """R8: as imagens do BLUEX sao base64 EMBUTIDO na linha, nunca URL -- por

    isso este fluxo nao usa `baixar_bytes` (ao contrario do ENEM). Cada linha
    ja' traz os bytes; `imagens_do_bluex` so' decodifica e confere a
    assinatura do arquivo.
    """
    chave = chave_bluex(linha)
    if chave is not None and repositorio.existe_questao(*chave):
        relatorio.ja_existiam += 1
        return

    try:
        imagens = imagens_do_bluex(linha)
    except Descarte as descarte:
        # Base64 quebrado: nada foi gravado ainda, so' conta o descarte.
        relatorio.descartes[descarte.motivo] += 1
        return

    ids = []
    imagem_por_url = {}
    total_bytes = 0
    for chave_imagem, dados, mime in imagens:
        imagem_id = repositorio.gravar_imagem(dados, mime)
        ids.append(imagem_id)
        imagem_por_url[chave_imagem] = imagem_id
        total_bytes += len(dados)

    try:
        questao = converter_bluex(linha, imagem_por_url)
    except Descarte as descarte:
        _apagar(ids)
        relatorio.descartes[descarte.motivo] += 1
        return

    questao_id = repositorio.gravar_questao(questao)
    if questao_id is None:
        _apagar(ids)
        relatorio.ja_existiam += 1
        return

    relatorio.importadas += 1
    relatorio.imagens += len(ids)
    relatorio.bytes_de_imagem += total_bytes


def importar_bluex(baixar_json, baixar_bytes, limite=None, dormir=time.sleep):
    """`baixar_bytes` fica na assinatura por simetria com `importar_enem`, mas

    NAO e' chamado (ver R8/`_importar_linha_bluex`): fica aqui documentado, e'
    proposital, nao esquecimento.
    """
    del baixar_bytes
    relatorio = Relatorio()
    offset = 0
    total_linhas = None
    while total_linhas is None or offset < total_linhas:
        if limite is not None and relatorio.importadas >= limite:
            return relatorio
        url = f"{BLUEX_URL}&offset={offset}&length={BLUEX_PAGINA}"
        dados, _ = _chamar_com_retentativas(lambda u=url: baixar_json(u), dormir)
        total_linhas = dados.get("num_rows_total", 0)
        linhas = [r["row"] for r in dados.get("rows", [])]
        if not linhas:
            break
        for linha in linhas:
            if limite is not None and relatorio.importadas >= limite:
                return relatorio
            _importar_linha_bluex(linha, relatorio)
        offset += BLUEX_PAGINA
    return relatorio


# --------------------------------------------------------------------------
# Etiquetagem
# --------------------------------------------------------------------------

class ModeloIndisponivel(Exception):
    """O Gemini continuou fora do ar (429/5xx) depois de todas as tentativas."""


# Status do Gemini que valem nova tentativa: cota por minuto (429) e o "modelo
# sobrecarregado" que ele devolve em pico de uso (503, visto de verdade no
# teste de 29/09/2026 -- derrubou a etiquetagem com o traceback cru).
_STATUS_TRANSITORIOS_DO_MODELO = {429, 500, 502, 503, 504}
_ESPERAS_DO_MODELO = (5, 10, 20, 40)


def _com_retentativas_do_modelo(chamar, dormir=time.sleep):
    """Chama o modelo, esperando e tentando de novo em erro transitorio.

    Erro que nao e' transitorio (chave invalida, prompt recusado) sobe na hora:
    esperar nao conserta. Depois da ultima espera, ModeloIndisponivel.
    """
    for tentativa in range(len(_ESPERAS_DO_MODELO) + 1):
        try:
            return chamar()
        except Exception as erro:
            if getattr(erro, "code", None) not in _STATUS_TRANSITORIOS_DO_MODELO:
                raise
            if tentativa == len(_ESPERAS_DO_MODELO):
                raise ModeloIndisponivel(str(erro)) from erro
            dormir(_ESPERAS_DO_MODELO[tentativa])


def etiquetar(perguntar_ao_modelo, materia=None, limite=None):
    """Etiqueta em lotes de `etiquetagem.TAMANHO_DO_LOTE`. `limite` conta questoes.

    Para quando um lote inteiro volta sem NENHUMA etiqueta valida (resposta
    ilegivel, ou so' nomes fora da lista fixa) -- sem isso um lote ruim faria o
    laco pedir a mesma coisa pra sempre.

    Se o modelo ficar indisponivel (ModeloIndisponivel), PARA sem derrubar a
    rodada: o que ja' foi etiquetado fica gravado, o relatorio sai, e rodar
    `--so-etiquetar` depois continua de onde parou.
    """
    total = 0
    while limite is None or total < limite:
        tamanho = etiquetagem.TAMANHO_DO_LOTE if limite is None else min(
            etiquetagem.TAMANHO_DO_LOTE, limite - total
        )
        lote = repositorio.questoes_sem_etiqueta(tamanho, materia)
        if not lote:
            break

        try:
            resposta = perguntar_ao_modelo(etiquetagem.montar_prompt(lote))
        except ModeloIndisponivel as erro:
            print(
                f"\nO Gemini ficou indisponivel ({erro}). Etiquetagem interrompida: "
                "o que ja' foi etiquetado esta' salvo. Rode de novo com --so-etiquetar "
                "mais tarde pra continuar."
            )
            break
        etiquetas = etiquetagem.interpretar_resposta(resposta, lote)
        if not etiquetas:
            break

        for questao_id, dados in etiquetas.items():
            try:
                repositorio.gravar_etiquetas(questao_id, dados["materia"], dados["assuntos"])
            except ValueError:
                continue
            total += 1
    return total


# --------------------------------------------------------------------------
# Baixadores reais (usados so' pela CLI -- os testes injetam os proprios)
# --------------------------------------------------------------------------

def _baixar_json_real(url):
    requisicao = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(requisicao, timeout=TIMEOUT_SEGUNDOS) as resposta:
        cabecalhos = dict(resposta.headers)
        dados = json.loads(resposta.read().decode("utf-8"))
    return dados, cabecalhos


def _baixar_bytes_real(url):
    # urllib.error.HTTPError/URLError (e socket.timeout) sao subclasse de
    # OSError: qualquer falha de rede aqui ja' satisfaz o contrato de
    # `baixar_bytes` ("levanta OSError quando falha") sem conversao extra.
    requisicao = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(requisicao, timeout=TIMEOUT_SEGUNDOS) as resposta:
        cabecalhos = dict(resposta.headers)
        dados = resposta.read()
    return dados, cabecalhos


def _perguntar_ao_modelo_real(prompt):
    chave = os.environ.get("GEMINI_API_KEY", "").strip()
    if not chave:
        raise SystemExit(
            "GEMINI_API_KEY nao definida no ambiente -- necessaria pra etiquetar."
        )
    from google import genai

    modelo = preferencias.ler_modelo()
    cliente = genai.Client(api_key=chave)
    resposta = _com_retentativas_do_modelo(
        lambda: cliente.models.generate_content(model=modelo, contents=[prompt])
    )
    return resposta.text


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _confirmar_destino(sim):
    if usando_turso():
        print("Banco de destino: TURSO (producao)")
    else:
        print(f"Banco de destino: LOCAL ({DB_PATH})")
    if sim:
        return
    if not sys.stdin.isatty():
        raise SystemExit(
            "Sem terminal interativo pra confirmar -- rode de novo com --sim."
        )
    input("Pressione Enter para continuar, Ctrl+C para cancelar... ")


def _imprimir_relatorio_de_importacao(nome, r):
    if r is None:
        return
    print(f"\n--- {nome} ---")
    print(f"  importadas:  {r.importadas}")
    print(f"  ja existiam: {r.ja_existiam}")
    for motivo, quantidade in sorted(r.descartes.items()):
        print(f"  descarte ({motivo}): {quantidade}")
    print(f"  imagens: {r.imagens} ({r.bytes_de_imagem / 1024 / 1024:.2f} MB)")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Importa questoes de vestibular (ENEM/BLUEX) pro banco de questoes."
    )
    parser.add_argument("--fonte", choices=["enem", "bluex", "todas"], default="todas")
    parser.add_argument(
        "--anos", type=int, nargs="+", default=list(ANOS_DO_ENEM),
        help=f"anos do ENEM a importar (padrao: {ANOS_DO_ENEM[0]}-{ANOS_DO_ENEM[-1]})",
    )
    parser.add_argument("--limite", type=int, help="teto de questoes NOVAS importadas/etiquetadas")
    parser.add_argument("--so-etiquetar", action="store_true", help="pula a importacao, so' etiqueta")
    parser.add_argument("--sem-etiquetar", action="store_true", help="importa mas nao etiqueta")
    parser.add_argument("--materia", help="etiqueta so' questoes desta materia")
    parser.add_argument("--sim", action="store_true", help="pula a confirmacao do destino")
    argumentos = parser.parse_args(argv)

    if argumentos.so_etiquetar and argumentos.sem_etiquetar:
        parser.error("--so-etiquetar e --sem-etiquetar juntos nao fazem nada")

    _confirmar_destino(argumentos.sim)

    relatorio_enem = relatorio_bluex = None
    if not argumentos.so_etiquetar:
        if argumentos.fonte in ("enem", "todas"):
            relatorio_enem = importar_enem(
                _baixar_json_real, _baixar_bytes_real, argumentos.anos, limite=argumentos.limite
            )
        if argumentos.fonte in ("bluex", "todas"):
            relatorio_bluex = importar_bluex(
                _baixar_json_real, _baixar_bytes_real, limite=argumentos.limite
            )

    etiquetadas = 0
    if not argumentos.sem_etiquetar:
        etiquetadas = etiquetar(
            _perguntar_ao_modelo_real, materia=argumentos.materia, limite=argumentos.limite
        )

    _imprimir_relatorio_de_importacao("ENEM", relatorio_enem)
    _imprimir_relatorio_de_importacao("BLUEX", relatorio_bluex)
    print(f"\netiquetadas nesta rodada: {etiquetadas}")
    # Teto alto de proposito: e' UMA consulta final de relatorio, nao um
    # round-trip por item (ver a restricao de performance da task).
    restantes = len(repositorio.questoes_sem_etiqueta(1_000_000, argumentos.materia))
    print(f"sem etiqueta restantes:  {restantes}")


if __name__ == "__main__":
    sys.exit(main())
