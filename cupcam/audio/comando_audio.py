"""Canal de comando do microfone: API escreve, cupcam.main le.

Mesmo mecanismo de cupcam/web/comando_modo.py (leia aquele arquivo pro racional
completo): a API e a captura sao processos separados, e o projeto ja resolve isso
com arquivo JSON escrito atomicamente em vez de socket ou fila.

A diferenca que importa aqui: o padrao seguro e' DESLIGADO. No modo da camera, um
arquivo corrompido cai em "aula", que e' o comportamento normal. Aqui, cair no
padrao errado significaria gravar audio de uma sala sem o professor ter pedido —
entao qualquer duvida resolve pra False.
"""

import json
import os

from cupcam.config import COMANDO_AUDIO_PATH


def escrever_comando_audio(ativo, caminho=COMANDO_AUDIO_PATH):
    """Grava o pedido de ligar/desligar o microfone. Devolve o valor gravado.

    Escrita atomica (.tmp + os.replace): o main pode ler exatamente no instante
    da escrita, e um JSON lido pela metade derrubaria o ciclo da captura.
    """
    temporario = f"{caminho}.tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump({"ativo": bool(ativo)}, arquivo, ensure_ascii=False)
    os.replace(temporario, caminho)
    return bool(ativo)


def ler_comando_audio(caminho=COMANDO_AUDIO_PATH):
    """True se o professor pediu microfone ligado. Ausente/ilegivel = False."""
    try:
        with open(caminho, encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return False

    if not isinstance(dados, dict):
        return False
    return dados.get("ativo") is True


def limpar_comando_audio(caminho=COMANDO_AUDIO_PATH):
    """Apaga o comando pendente. Idempotente.

    Chamada ao ligar a camera: uma captura nova nao herda microfone ligado de
    ontem, mesma decisao que o modo da camera (28/07/2026).
    """
    try:
        os.remove(caminho)
    except FileNotFoundError:
        pass
