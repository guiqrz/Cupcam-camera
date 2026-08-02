"""Chat sobre UMA aula, via Gemini.

Escopo do v1: a transcricao daquela aula, inteira, no prompt. Sem historico de
conversa e sem busca semantica — "com base nas ultimas 3 aulas" e' etapa
seguinte, e exige acumular transcricao antes de dar pra testar de verdade.

Chave SEMPRE do ambiente, nunca de config.py: chave em codigo versionado vaza no
primeiro push.

Modelo: Flash-Lite. Resumir transcricao nao precisa de raciocinio pesado, e
gastar a cota do Pro nisso seria desperdicio de um limite escasso.
"""

import os

from cupcam.ia import preferencias
from cupcam.ia.prompt import (
    montar_prompt_da_aula,
    montar_prompt_do_assistente,
    montar_prompt_do_resumo,
)

# ID VERSIONADO de proposito. O plano original pedia "gemini-flash-lite-latest",
# que NAO EXISTE: conferido em 30/07/2026 na doc oficial (ai.google.dev), a
# familia Flash-Lite nao tem alias "-latest" — so' "gemini-flash-latest" (Flash
# normal) tem. Um alias inventado passa em todo teste com duble e so' quebra na
# primeira chamada real, com 404 do modelo.
#
# gemini-3.5-flash-lite: GA, free tier, 1.048.576 tokens de entrada — folga de
# sobra pra uma aula de 50 min (~9 mil tokens).
#
# Ao trocar de versao, confira em ai.google.dev/gemini-api/docs/models: a
# familia muda rapido e modelo antigo e' desligado (o 2.0-flash-lite saiu em
# 01/06/2026).
MODELO_PADRAO = "gemini-3.5-flash-lite"
_VARIAVEL_DA_CHAVE = "GEMINI_API_KEY"


class ErroDeChat(Exception):
    """Falha ao responder. A API devolve isto como 4xx/5xx com a mensagem."""


def chave_configurada():
    """True se existe chave no ambiente. O app usa pra esconder/avisar na tela."""
    return bool(os.environ.get(_VARIAVEL_DA_CHAVE, "").strip())


def _enviar_ao_gemini(prompt, modelo, chave, arquivos=None):
    """Chamada real. Import tardio: sem chave ninguem precisa do SDK instalado.

    `arquivos` viram partes inline (base64) na mesma requisicao — e' assim que o
    Gemini le PDF e imagem sem a gente extrair texto no servidor.
    """
    from google import genai
    from google.genai import types

    cliente = genai.Client(api_key=chave)

    partes = [prompt]
    for arquivo in arquivos or []:
        partes.append(
            types.Part.from_bytes(
                data=arquivo["dados"], mime_type=arquivo["tipo_mime"]
            )
        )

    resposta = cliente.models.generate_content(model=modelo, contents=partes)
    return resposta.text


def responder(pergunta, transcricao, turma=None, materia=None, data=None, enviar=None):
    """Responde a pergunta do professor sobre aquela aula.

    `enviar` e' injetavel pro teste rodar sem rede e sem chave real.
    """
    if not chave_configurada():
        raise ErroDeChat(
            "chat não configurado: defina GEMINI_API_KEY no .env para usar o assistente"
        )
    if not (transcricao or "").strip():
        raise ErroDeChat("esta aula está sem transcrição para conversar")

    enviar = enviar or _enviar_ao_gemini
    prompt = montar_prompt_da_aula(
        pergunta, transcricao, turma=turma, materia=materia, data=data
    )

    try:
        texto = enviar(prompt, MODELO_PADRAO, os.environ[_VARIAVEL_DA_CHAVE].strip())
    except Exception as erro:
        raise ErroDeChat(f"falha ao consultar o assistente: {erro}") from erro

    return {"resposta": texto, "modelo": MODELO_PADRAO}


def responder_na_conversa(
    pergunta, historico=None, aulas=None, arquivos=None, enviar=None
):
    """Responde dentro de uma conversa do Cup AI.

    Diferente de responder(): aqui a pergunta pode vir SEM aula anexada — o
    professor conversa sobre o que quiser. O modelo vem da preferencia, lida
    agora e nao na inicializacao, pra a troca pela tela valer sem reiniciar.

    `arquivos` sao dicts {nome, tipo_mime, dados} ja lidos em memoria.
    """
    if not chave_configurada():
        raise ErroDeChat(
            "chat não configurado: defina GEMINI_API_KEY no .env para usar o assistente"
        )
    if not (pergunta or "").strip():
        raise ErroDeChat("escreva uma pergunta")

    enviar = enviar or _enviar_ao_gemini
    modelo = preferencias.ler_modelo()
    texto_do_prompt = montar_prompt_do_assistente(
        pergunta, historico=historico, aulas=aulas
    )

    try:
        texto = enviar(
            texto_do_prompt, modelo, os.environ[_VARIAVEL_DA_CHAVE].strip(), arquivos
        )
    except Exception as erro:
        raise ErroDeChat(f"falha ao consultar o assistente: {erro}") from erro

    return {"resposta": texto, "modelo": modelo}


def resumir_aula(transcricao, turma=None, materia=None, data=None, enviar=None):
    """Resumo da aula pro botao do relatorio.

    Usa o modelo escolhido pelo professor (lido AGORA, nao na inicializacao),
    igual a `responder_na_conversa` — trocar o modelo na tela vale aqui tambem.

    Transcricao vazia levanta ErroDeChat em vez de chamar o modelo: sem texto
    ele inventaria uma aula inteira, que e' o pior resultado possivel num
    resumo que o professor vai ler como registro do que aconteceu.
    """
    if not chave_configurada():
        raise ErroDeChat(
            "assistente não configurado: defina GEMINI_API_KEY no .env para gerar o resumo"
        )
    if not (transcricao or "").strip():
        raise ErroDeChat("esta aula está sem transcrição para resumir")

    enviar = enviar or _enviar_ao_gemini
    modelo = preferencias.ler_modelo()
    prompt = montar_prompt_do_resumo(
        transcricao, turma=turma, materia=materia, data=data
    )

    try:
        texto = enviar(prompt, modelo, os.environ[_VARIAVEL_DA_CHAVE].strip())
    except Exception as erro:
        raise ErroDeChat(f"falha ao gerar o resumo: {erro}") from erro

    return {"resumo": texto, "modelo": modelo}
