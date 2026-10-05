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

    estado.sincronizar_modo(mede_engajamento)

    if boxes and estado.pode_enviar(mede_engajamento) and not trabalhador.ocupado:
        # copiar_frame so' roda aqui: copiar 640x480 a cada frame com a IA
        # desligada seria custo a toa no loop do video.
        hora_da_foto = time.time()
        if trabalhador.enviar(copiar_frame(), list(boxes), hora_da_foto):
            estado.registrar_envio(hora_da_foto, leitura_local)

    # Ate' dar None: com o grupo (cupcam/ia_visao/grupo.py) mais de uma resposta
    # pode chegar entre dois frames; o estado fica com a da foto mais nova.
    while (veredito := trabalhador.coletar()) is not None:
        if veredito.caixas:
            # O rotulo local da MESMA pessoa no MESMO instante: o guardado no
            # envio (a leitura de agora e' de segundos depois da foto, e muda de
            # todo com a troca de modo), casado com as caixas que foram pra IA.
            local_do_envio = estado.leitura_local_do_envio(veredito.hora_da_foto)
            locais = herdar_por_sobreposicao(
                list(veredito.caixas), *(local_do_envio if local_do_envio is not None else leitura_local)
            )
            registrar(veredito, locais, caminho_log)
        estado.registrar_veredito(veredito)

    vigente = estado.veredito_vigente()
    if vigente is None:
        return [None] * len(boxes)
    return herdar_por_sobreposicao(boxes, list(vigente.caixas), list(vigente.itens))
