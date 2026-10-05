"""A IA de visao dentro de UM ciclo do loop da camera.

Fica fora do main.py pra ele ganhar so' uma chamada: enviar se pode, colher o
que voltou, registrar no log e devolver a acao casada com as caixas ATUAIS (a
resposta chega ~2 s depois e as pessoas se mexeram — mesmo problema e mesma
solucao da pose, cupcam/vision/casamento.py).
"""

import time

from cupcam.ia_visao.log_comparacao import registrar
from cupcam.vision.casamento import herdar_por_sobreposicao


def rodar_ciclo(estado, trabalhador, copiar_frame, boxes, mede_engajamento, leitura_local, caminho_log):
    if trabalhador is None:
        return [None] * len(boxes)

    if boxes and estado.pode_enviar(mede_engajamento) and not trabalhador.ocupado:
        # copiar_frame so' roda aqui: copiar 640x480 a cada frame com a IA
        # desligada seria custo a toa no loop do video.
        if trabalhador.enviar(copiar_frame(), list(boxes), time.time()):
            estado.registrar_envio()

    veredito = trabalhador.coletar()
    if veredito is not None:
        if veredito.caixas:
            # O rotulo local da MESMA pessoa no mesmo instante: a ultima pose,
            # casada com as caixas que foram pra IA.
            locais = herdar_por_sobreposicao(list(veredito.caixas), *leitura_local)
            registrar(veredito, locais, caminho_log)
        estado.registrar_veredito(veredito)

    vigente = estado.veredito_vigente()
    if vigente is None:
        return [None] * len(boxes)
    return herdar_por_sobreposicao(boxes, list(vigente.caixas), list(vigente.itens))
