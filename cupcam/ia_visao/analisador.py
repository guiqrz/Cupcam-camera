"""Manda os recortes das pessoas ao Gemini e devolve o que cada uma esta' fazendo.

Roda dentro do trabalhador "ia-visao" (cupcam/concorrencia.py), fora da thread
da camera. Privacidade: o recorte vira JPEG SO' em memoria e vai direto pra
chamada; nada toca o disco (CLAUDE.md proibe persistir frame de video).

`analisar` nunca levanta: qualquer falha vira um Veredito com `erro`, porque uma
excecao no trabalhador so' seria logada e a janela nao saberia o que aconteceu.
"""

import functools
import json
import logging
import os
import time

import cv2

from cupcam.config import IA_VISAO_MAX_PESSOAS, IA_VISAO_MODELO, IA_VISAO_TEMPO_MAXIMO_MS
from cupcam.ia_visao.veredito import (
    ACOES,
    ERRO_FALHA,
    ERRO_INDISPONIVEL,
    ERRO_LIMITE,
    ERRO_RESPOSTA_INVALIDA,
    ERRO_TIMEOUT,
    Veredito,
)

logger = logging.getLogger("cupcam")

QUALIDADE_JPEG = 85
# O motivo so' aparece na tela (nunca no log); curto pra caber sobre a caixa.
TAMANHO_MAXIMO_MOTIVO = 80

# As regras de escrevendo/lendo/mao levantada sao as que fizeram a prova de
# 05/10 acertar o caso que motivou tudo: cabeca baixa com caderno nao e'
# desatencao. __N__ e nao "{n}": o JSON de exemplo tem chaves.
PROMPT = (
    "Voce analisa alunos numa demonstracao de sistema de sala de aula.\n"
    "Recebe __N__ recortes de pessoas, na ordem 1..__N__. Para CADA recorte responda o que a\n"
    "pessoa esta fazendo AGORA, escolhendo exatamente uma acao desta lista: "
    + ", ".join(ACOES)
    + ".\n"
    "Cabeca baixa olhando caderno/papel com caneta = escrevendo; olhando livro/folha = lendo.\n"
    "Braco erguido acima do ombro = mao_levantada. Boca aberta falando virado para outra pessoa\n"
    "= conversando. Olhar acima da linha da lousa/teto = olhando_para_cima.\n"
    'Responda so\' JSON: lista com __N__ objetos {"pessoa": int, "acao": str, "atento": bool,\n'
    '"motivo": str curto em portugues}.'
)


def escolher_caixas(caixas, maximo=IA_VISAO_MAX_PESSOAS):
    """As `maximo` maiores (mais perto da camera), da esquerda pra direita."""
    maiores = sorted(caixas, key=lambda c: (c[2] - c[0]) * (c[3] - c[1]), reverse=True)[:maximo]
    return sorted(maiores, key=lambda c: c[0])


def recortar(frame, caixas):
    """JPEG em memoria de cada caixa, limitada ao frame. Area zero vira None."""
    altura, largura = frame.shape[:2]
    recortes = []
    for x1, y1, x2, y2 in caixas:
        x1, y1 = max(0, int(x1)), max(0, int(y1))
        x2, y2 = min(largura, int(x2)), min(altura, int(y2))
        if x2 <= x1 or y2 <= y1:
            recortes.append(None)
            continue
        ok, jpg = cv2.imencode(".jpg", frame[y1:y2, x1:x2], [cv2.IMWRITE_JPEG_QUALITY, QUALIDADE_JPEG])
        recortes.append(jpg.tobytes() if ok else None)
    return recortes


def _item_valido(bruto):
    if not isinstance(bruto, dict):
        return None
    acao, atento = bruto.get("acao"), bruto.get("atento")
    if acao not in ACOES or not isinstance(atento, bool):
        return None
    motivo = bruto.get("motivo")
    return {"acao": acao, "atento": atento, "motivo": str(motivo)[:TAMANHO_MAXIMO_MOTIVO] if motivo else ""}


def interpretar_resposta(texto, quantidade):
    """Itens alinhados aos recortes, pela POSICAO na lista (o campo "pessoa" e'
    ignorado: o modelo as vezes renumera). Levanta se nao for lista JSON."""
    dados = json.loads(texto)
    if not isinstance(dados, list):
        raise ValueError("a resposta nao e' uma lista")
    return tuple(_item_valido(dados[i]) if i < len(dados) else None for i in range(quantidade))


def classificar_erro(erro):
    """Pelo `code` dos erros do google-genai, e pelo nome no timeout do httpx —
    assim este modulo nao depende das classes internas de nenhum dos dois."""
    codigo = getattr(erro, "code", None)
    if codigo == 429:
        return ERRO_LIMITE
    if isinstance(codigo, int) and codigo >= 500:
        return ERRO_INDISPONIVEL
    if "timeout" in type(erro).__name__.lower():
        return ERRO_TIMEOUT
    return ERRO_FALHA


def analisar(frame, caixas, hora_da_foto, gerar):
    """Uma analise completa. `gerar(prompt, recortes) -> (texto, tokens_entrada, tokens_saida)`."""
    escolhidas = escolher_caixas(caixas)
    pares = [(c, r) for c, r in zip(escolhidas, recortar(frame, escolhidas)) if r is not None]
    caixas_enviadas = tuple(c for c, _ in pares)
    if not pares:
        return Veredito(hora_da_foto, (), ())

    inicio = time.monotonic()
    try:
        texto, tokens_entrada, tokens_saida = gerar(
            PROMPT.replace("__N__", str(len(pares))), [r for _, r in pares]
        )
    except Exception as erro:
        codigo = classificar_erro(erro)
        # Sem a mensagem do erro: ela pode trazer trechos da requisicao.
        logger.warning(f"[ia-visao] chamada falhou ({codigo}): {type(erro).__name__}")
        return Veredito(hora_da_foto, caixas_enviadas, (), time.monotonic() - inicio, erro=codigo)

    latencia = time.monotonic() - inicio
    try:
        itens = interpretar_resposta(texto, len(pares))
    except (ValueError, TypeError) as erro:
        logger.warning(f"[ia-visao] resposta fora do formato: {type(erro).__name__}")
        return Veredito(
            hora_da_foto, caixas_enviadas, (), latencia, tokens_entrada, tokens_saida, ERRO_RESPOSTA_INVALIDA
        )
    return Veredito(hora_da_foto, caixas_enviadas, itens, latencia, tokens_entrada, tokens_saida)


def criar_gerador_gemini(chave, modelo=IA_VISAO_MODELO, tempo_maximo_ms=IA_VISAO_TEMPO_MAXIMO_MS):
    """Cliente do Gemini SEM retry: os picos de 22-35 s da prova eram o SDK
    repetindo um 503. Pra camera ao vivo, foto nova vale mais que a velha."""
    from google import genai
    from google.genai import types

    cliente = genai.Client(
        api_key=chave,
        http_options=types.HttpOptions(
            timeout=tempo_maximo_ms, retry_options=types.HttpRetryOptions(attempts=1)
        ),
    )
    config = types.GenerateContentConfig(response_mime_type="application/json", temperature=0)

    def gerar(prompt, recortes):
        resposta = cliente.models.generate_content(
            model=modelo,
            contents=[prompt] + [types.Part.from_bytes(data=r, mime_type="image/jpeg") for r in recortes],
            config=config,
        )
        uso = resposta.usage_metadata
        if uso is None:
            return resposta.text, 0, 0
        # Pensamento e' cobrado como saida: soma pra a conta de custo bater.
        saida = (uso.candidates_token_count or 0) + (uso.thoughts_token_count or 0)
        return resposta.text, uso.prompt_token_count or 0, saida

    return gerar


def criar_analisador():
    """Funcao (frame, caixas, hora_da_foto) -> Veredito pro trabalhador, ou None sem chave."""
    chave = os.environ.get("GEMINI_API_KEY", "").strip()
    if not chave:
        return None
    return functools.partial(analisar, gerar=criar_gerador_gemini(chave))
