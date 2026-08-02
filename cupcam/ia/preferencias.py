"""Modelo de IA escolhido pelo professor, persistido no servidor.

Fica em arquivo (nao no banco) seguindo o padrao que o projeto ja usa pra estado
de runtime — estado_camera.json, modo_camera.json. Nao mexer no banco pra isto
evita tocar num arquivo que ja corrompeu uma vez por manipulacao indevida.

Lido A CADA PERGUNTA, nao na inicializacao: e' o que faz a troca pela tela valer
na hora, sem reiniciar a API. Custa um open() de arquivo pequeno, irrelevante
perto da chamada de rede ao modelo.
"""

import json
import os

from cupcam.config import IA_CONFIG_PATH
from cupcam.ia import modelos

CAMINHO = IA_CONFIG_PATH

_VARIAVEL_DE_AMBIENTE = "CUPCAM_MODELO_IA"


def ler_modelo():
    """Modelo ativo, com fallback em tres niveis.

    arquivo valido -> variavel de ambiente -> MODELO_PADRAO. Nunca levanta: uma
    configuracao quebrada nao pode derrubar o chat, so' voltar ao padrao.
    """
    try:
        with open(CAMINHO, encoding="utf-8") as arquivo:
            escolhido = json.load(arquivo).get("modelo")
        if modelos.existe(escolhido):
            return escolhido
    except (OSError, ValueError, AttributeError):
        # Arquivo ausente, ilegivel ou com JSON quebrado: segue pro proximo nivel.
        pass

    do_ambiente = os.environ.get(_VARIAVEL_DE_AMBIENTE, "").strip()
    if modelos.existe(do_ambiente):
        return do_ambiente

    return modelos.MODELO_PADRAO


def gravar_modelo(modelo_id):
    """Grava a escolha. ValueError se o modelo nao esta na lista curada."""
    if not modelos.existe(modelo_id):
        raise ValueError(f"modelo desconhecido: {modelo_id!r}")

    with open(CAMINHO, "w", encoding="utf-8") as arquivo:
        json.dump({"modelo": modelo_id}, arquivo)
