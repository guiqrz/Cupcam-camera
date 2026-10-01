"""Gera o roteiro da aula no Gemini (01/10/2026).

Mesma fronteira de ia/conteudo.py: nao toca no banco (quem grava e'
planejamento/roteiros.gerar_e_salvar), reaproveita a insistencia em erro
transitorio + modelo de reserva, e VALIDA o retorno em codigo
(planejamento/roteiro.py) em vez de confiar no modelo.

`ErroDeRoteiro.transitorio` separa os dois casos que a rota precisa
distinguir: IA sobrecarregada (tente de novo, 503) de resposta inaproveitavel
ou configuracao faltando (502).
"""

import json
import logging
import os
import time

from cupcam.ia import chat, conteudo, preferencias
from cupcam.ia.prompt import montar_prompt_do_roteiro
from cupcam.planejamento.roteiro import RoteiroVazioError, validar_roteiro

logger = logging.getLogger("cupcam")


class ErroDeRoteiro(Exception):
    def __init__(self, mensagem, transitorio=False):
        super().__init__(mensagem)
        self.transitorio = transitorio


def gerar_roteiro(plano, contexto, enviar=None, dormir=None):
    """Plano salvo + contexto da turma -> {conteudo validado, modelo que respondeu}.

    `dormir` e' resolvido NA CHAMADA (e nao como padrao `time.sleep` no def),
    pra o teste da rota conseguir zerar as esperas trocando `time.sleep`.
    """
    dormir = dormir or time.sleep
    if not chat.chave_configurada():
        raise ErroDeRoteiro("assistente não configurado: defina GEMINI_API_KEY no .env")

    enviar = enviar or chat._enviar_ao_gemini
    prompt = montar_prompt_do_roteiro(plano, contexto)
    try:
        bruto, modelo = conteudo.enviar_com_tentativas(
            enviar, prompt, preferencias.ler_modelo(), os.environ["GEMINI_API_KEY"].strip(), dormir
        )
    except Exception as erro:
        # Mensagem fixa: o erro cru do SDK carrega detalhe interno (OWASP A10),
        # mesma correcao de ia/conteudo.py. O real vai pro log.
        logger.warning("[ia] falha ao gerar o roteiro da aula: %r", erro)
        raise ErroDeRoteiro(
            "Nao foi possivel gerar o roteiro agora.", transitorio=conteudo.erro_transitorio(erro)
        ) from erro

    try:
        dados = json.loads(conteudo.limpar_cerca(bruto))
        roteiro = validar_roteiro(dados, plano["campos"].get("metodologia", []))
    except (TypeError, ValueError, RoteiroVazioError) as erro:
        logger.warning("[roteiro] resposta inaproveitavel: %r", (bruto or "")[:200])
        raise ErroDeRoteiro("o modelo não devolveu um roteiro aproveitável") from erro
    return {"conteudo": roteiro, "modelo": modelo}
