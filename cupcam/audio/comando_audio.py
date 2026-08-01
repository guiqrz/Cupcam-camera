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


def ler_comando_audio_pedido(caminho=COMANDO_AUDIO_PATH):
    """Pedido do professor: True (ligar), False (desligar) ou None (SEM pedido).

    Existe pelo mesmo motivo de `ler_modo_pedido` no comando do modo: `ligar()`
    apaga este arquivo a cada captura nova, entao ARQUIVO AUSENTE significa "o
    professor nao pediu nada agora" — que e' diferente de "ele pediu desligado".

    Sem essa distincao, o loop do main matava no primeiro ciclo o gravador
    criado pela escolha inicial da tela (bug de 31/07/2026): a ausencia do
    arquivo era lida como um "desliga" que ninguem tinha pedido.

    Arquivo ilegivel ou com conteudo fora do formato tambem devolve None: no
    pior caso a captura segue com o microfone como ja estava, em vez de trocar
    por causa de lixo em disco. Note que isso NAO liga audio por omissao — quem
    decide o que fazer com o None e' `_audio_pedido`, e la' o None so' preserva
    um estado que o professor ja havia pedido.
    """
    try:
        with open(caminho, encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None

    if not isinstance(dados, dict):
        return None
    ativo = dados.get("ativo")
    return ativo if isinstance(ativo, bool) else None


def ler_comando_audio(caminho=COMANDO_AUDIO_PATH):
    """True se o professor pediu microfone ligado. Ausente/ilegivel = False.

    Preferir `ler_comando_audio_pedido` em codigo novo que precise distinguir
    "sem comando" de "comando pedindo desligado". Esta funcao continua sendo a
    leitura certa pra quem so' quer saber se ha um pedido ATIVO no disco (a
    guarda que cria o gravador, e a rota da API que devolve o estado do toggle).
    """
    return ler_comando_audio_pedido(caminho) is True


def limpar_comando_audio(caminho=COMANDO_AUDIO_PATH):
    """Apaga o comando pendente. Idempotente.

    Chamada ao ligar a camera: uma captura nova nao herda microfone ligado de
    ontem, mesma decisao que o modo da camera (28/07/2026).
    """
    try:
        os.remove(caminho)
    except FileNotFoundError:
        pass
