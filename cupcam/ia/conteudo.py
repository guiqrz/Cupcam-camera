"""Gera o registro do conteudo de uma aula (feature C).

Modulo proprio, e nao mais uma funcao em chat.py, por duas razoes: chat.py ja
passa de 300 linhas com tres responsabilidades (conversa, resumo, imagem), e
esta e' a unica que precisa de SAIDA ESTRUTURADA — as outras devolvem texto pra
gente ler, esta devolve tres campos que o codigo vai consultar.

Nao toca no banco de proposito. Quem grava e' quem chamou (pos_sessao ou main),
que sabe qual sessao e qual fonte — aqui e' so' a fronteira com o modelo.

REGRA CENTRAL: o retorno do modelo e' VALIDADO em codigo, nunca confiado. O
projeto ja pagou por confiar no prompt — em 02/08/2026 o modelo afirmou ter
cadastrado tres alunos sem ter cadastrado nenhum, e em 04/08/2026 inventou uma
grade de aula inteira que ninguem pediu. Aqui o estrago seria pior: o texto
inventado vira historico da turma, e as features D, I e E o leem como verdade.
"""

import json
import logging
import os
import re
import time

from cupcam.ia import chat, preferencias
from cupcam.ia.prompt import montar_prompt_do_conteudo

logger = logging.getLogger("cupcam")

# Teto por campo de texto. Existe porque o registro NAO expira: um retorno
# defeituoso de 200 KB ficaria no banco pra sempre, e a tela do relatorio o
# renderiza inteiro. 20.000 caracteres cobrem com folga o resumo de uma aula de
# 100 minutos.
LIMITE_DE_TEXTO = 20_000

# Teto da lista de topicos. Uma aula tem punhado de assuntos; centenas seriam
# sinal de o modelo ter listado cada frase.
LIMITE_DE_TOPICOS = 30

# Cerca de codigo que o Gemini poe em volta do JSON mesmo quando mandado nao
# por. Tirar isso aqui e' mais barato que insistir no prompt.
_CERCA_DE_CODIGO = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$")


# Erro do Gemini que passa sozinho: cota por minuto, sobrecarga ("503 high
# demand") e falha interna. Chave invalida ou prompt recusado NAO entram —
# esperar nao conserta.
_STATUS_TRANSITORIOS = frozenset({429, 500, 502, 503, 504})

# Espera antes de cada NOVA tentativa no mesmo modelo.
#
# POR QUE (medido em 28/09/2026): as aulas 63, 64, 66 e 67 ficaram TODAS sem
# conteudo por "503 UNAVAILABLE ... high demand" — uma tentativa so', e o
# registro vazio nunca era refeito. A sobrecarga costuma passar em segundos.
_ESPERAS_ENTRE_TENTATIVAS = (4, 12)

# Modelo de reserva quando o escolhido segue sobrecarregado depois das
# tentativas. Geracao anterior do Flash-Lite: outra fila no Google, e o mais
# barato da lista curada (ver ia/modelos.py) — resumo de aula nao precisa de mais.
MODELO_DE_RESERVA = "gemini-3.1-flash-lite"


class ErroDeConteudo(Exception):
    """Falha ao gerar o registro. Quem chama loga e segue — nunca derruba a aula."""


def limpar_cerca(texto):
    """Tira ```json ... ``` em volta da resposta, se houver."""
    return _CERCA_DE_CODIGO.sub("", (texto or "").strip()).strip()


def _texto_valido(valor):
    """String cortada no limite. Qualquer outro tipo vira string vazia."""
    if not isinstance(valor, str):
        return ""
    return valor.strip()[:LIMITE_DE_TEXTO]


def _topicos_validos(valor):
    """Lista de strings nao vazias. Qualquer outra coisa vira lista vazia.

    Tipo errado NAO vira excecao: uma string onde devia ter lista faria o resto
    do registro (que pode estar perfeito) ser jogado fora. Melhor topicos vazios
    e resumo bom do que nada.

    Filtra ANTES de cortar em LIMITE_DE_TOPICOS: o limite vale para os topicos
    VALIDOS, que e' o que ele pretende limitar. Cortar antes de filtrar faria
    uma lista com muitos itens invalidos seguidos de um topico bom devolver
    lista vazia, descartando o bom junto com o lixo.
    """
    if not isinstance(valor, list):
        return []
    limpos = [
        item.strip()[:LIMITE_DE_TEXTO]
        for item in valor
        if isinstance(item, str) and item.strip()
    ]
    return limpos[:LIMITE_DE_TOPICOS]


def erro_transitorio(erro):
    """True se o erro do SDK e' do tipo que passa esperando (ver _STATUS_TRANSITORIOS)."""
    return getattr(erro, "code", None) in _STATUS_TRANSITORIOS


def enviar_com_tentativas(enviar, prompt, modelo, chave, dormir):
    """Manda o prompt insistindo em erro transitorio. Devolve (texto, modelo que respondeu).

    Tenta o modelo escolhido com as esperas de _ESPERAS_ENTRE_TENTATIVAS e,
    se ele seguir fora do ar, o MODELO_DE_RESERVA do mesmo jeito. Pior caso
    ~35s de espera: aceitavel porque roda no processo da transcricao ou num
    clique explicito do professor, nunca no caminho da camera.

    Erro NAO transitorio sobe na primeira vez. O ultimo erro transitorio sobe
    quando as tentativas acabam.

    Publica desde 01/10/2026: o roteiro da aula (ia/roteiro.py) usa a mesma
    insistencia.
    """
    modelos =[modelo] if modelo == MODELO_DE_RESERVA else [modelo, MODELO_DE_RESERVA]
    ultimo_erro = None
    for modelo_da_vez in modelos:
        for tentativa in range(len(_ESPERAS_ENTRE_TENTATIVAS) + 1):
            if tentativa:
                dormir(_ESPERAS_ENTRE_TENTATIVAS[tentativa - 1])
            try:
                return enviar(prompt, modelo_da_vez, chave), modelo_da_vez
            except Exception as erro:
                if not erro_transitorio(erro):
                    raise
                ultimo_erro = erro
                logger.info(
                    "[ia] %s sobrecarregado (tentativa %d): %r",
                    modelo_da_vez,
                    tentativa + 1,
                    getattr(erro, "code", None),
                )
    raise ultimo_erro


def gerar_conteudo(
    transcricao=None,
    texto_da_lousa=None,
    turma=None,
    materia=None,
    data=None,
    enviar=None,
    dormir=time.sleep,
):
    """Pede ao modelo o registro da aula. Devolve topicos, resumo, ate_onde e modelo.

    Levanta ErroDeConteudo quando nao ha fonte, quando falta chave, quando a
    rede falha ou quando a resposta nao e' JSON. Quem chama trata isso gravando
    uma linha vazia com fonte 'nenhuma' — a aula continua existindo no
    historico, so' sem conteudo.

    `enviar` e' injetavel pro teste rodar sem rede, mesmo padrao de
    chat.responder_na_conversa e chat.enviar_imagem. `dormir` idem, pro teste
    das novas tentativas nao esperar de verdade.
    """
    # Sem fonte nao chamamos o modelo. Pedir o registro de uma aula sem material
    # nenhum e' o cenario que produz alucinacao pura: ele descreveria uma aula
    # plausivel do zero.
    if not (transcricao or "").strip() and not (texto_da_lousa or "").strip():
        raise ErroDeConteudo("esta aula não tem transcrição nem quadro capturado")

    if not chat.chave_configurada():
        raise ErroDeConteudo(
            "assistente não configurado: defina GEMINI_API_KEY no .env para "
            "registrar o conteúdo da aula"
        )

    enviar = enviar or chat._enviar_ao_gemini
    modelo = preferencias.ler_modelo()
    prompt = montar_prompt_do_conteudo(
        transcricao=transcricao,
        texto_da_lousa=texto_da_lousa,
        turma=turma,
        materia=materia,
        data=data,
    )

    try:
        bruto, modelo = enviar_com_tentativas(
            enviar, prompt, modelo, os.environ["GEMINI_API_KEY"].strip(), dormir
        )
    except Exception as erro:
        # Mensagem fixa, nao str(erro): o erro cru do SDK carrega o
        # response_json inteiro da API do Google, e uma falha de transporte traz
        # host e detalhe de infraestrutura na str() nativa do Python. Isso e'
        # OWASP A10:2025 — detalhe interno repassado ao cliente.
        #
        # Mesma correcao feita em ia/chat.py e ia/continuidade.py em 24/08/2026.
        # O erro real vai pro log e o `from erro` preserva a cadeia.
        logger.warning("[ia] falha ao registrar o conteudo da aula: %r", erro)
        raise ErroDeConteudo(
            "Nao foi possivel registrar o conteudo da aula agora."
        ) from erro

    try:
        dados = json.loads(limpar_cerca(bruto))
    except (TypeError, ValueError) as erro:
        # O texto cru vai pro log, nao pro banco: e' o que permite entender
        # depois por que uma aula ficou sem registro.
        logger.warning(f"[conteudo] resposta nao e' JSON: {(bruto or '')[:200]!r}")
        raise ErroDeConteudo("o modelo não devolveu um registro válido") from erro

    if not isinstance(dados, dict):
        raise ErroDeConteudo("o modelo não devolveu um registro válido")

    return {
        "topicos": _topicos_validos(dados.get("topicos")),
        "resumo": _texto_valido(dados.get("resumo")),
        "ate_onde": _texto_valido(dados.get("ate_onde")),
        "modelo": modelo,
    }
