"""Canal de pedido de captura do quadro: API escreve, cupcam.main le.

Mesmo mecanismo de comando_modo.py e comando_audio.json — a API e a captura sao
processos separados, e o projeto ja resolve essa conversa com um arquivo JSON
escrito atomicamente, sem socket, fila ou MQTT so' pra isso.

O que muda aqui: o pedido carrega um ID em vez de um booleano.

Com um booleano, os dois caminhos dao errado. Se o main nao apaga o arquivo,
ele ve "capturar = true" a cada ciclo e captura em loop, enchendo a aula de
fotos que ninguem pediu. Se apaga, perde o pedido que a API escreveu no mesmo
instante — e o professor aperta "ler de novo" sem nada acontecer.

Com um id, o main guarda o ultimo id atendido e compara: id diferente = pedido
novo, id igual = ja atendi. O arquivo pode ficar em disco sem causar captura
repetida, e nada se perde numa corrida de escrita.

O id e' o horario da requisicao com microssegundos. Nao precisa ser
criptografico — precisa so' ser diferente do anterior, e dois cliques do
professor nunca caem no mesmo microssegundo.
"""

import datetime
import json
import os

from cupcam.config import COMANDO_LOUSA_PATH


def pedir_captura(caminho=COMANDO_LOUSA_PATH):
    """Registra o pedido do professor e devolve o id gerado.

    Escrita atomica (.tmp + os.replace), igual aos outros canais: o main pode
    ler exatamente no instante em que a API escreve, e um JSON lido pela metade
    derrubaria o ciclo da captura.
    """
    identificador = datetime.datetime.now().strftime("%Y%m%d%H%M%S%f")

    temporario = f"{caminho}.tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump({"id": identificador}, arquivo, ensure_ascii=False)
    os.replace(temporario, caminho)
    return identificador


def ler_pedido(caminho=COMANDO_LOUSA_PATH):
    """Id do pedido pendente, ou None quando nao ha pedido valido.

    Leitura tolerante, como nos outros canais: arquivo ausente, ilegivel, sem
    id ou com id vazio devolve None. Aqui isso e' mais importante que no modo —
    la', lixo em disco faria a captura seguir no modo padrao; aqui, faria o
    sistema GRAVAR UMA IMAGEM que ninguem pediu, que e' exatamente o que a
    regra de privacidade nao admite.
    """
    try:
        with open(caminho, encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None

    if not isinstance(dados, dict):
        return None
    identificador = dados.get("id")
    if not isinstance(identificador, str) or not identificador:
        return None
    return identificador


def limpar_pedido(caminho=COMANDO_LOUSA_PATH):
    """Apaga o pedido pendente. Idempotente.

    Chamada ao ligar a camera, pra a captura nova nao herdar um pedido da
    anterior — um clique de ontem nao pode virar foto de hoje.
    """
    try:
        os.remove(caminho)
    except FileNotFoundError:
        pass
