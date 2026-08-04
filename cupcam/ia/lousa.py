"""Leitura do quadro capturado, via Gemini.

Roda no processo da API, sob demanda — quando a tela pede as lousas da aula.
Nao roda na captura (chamada de rede na thread de frames derrubaria o FPS) nem
num processo separado depois da aula, como a transcricao: o ponto do modo
Lousa e' o professor VER o texto em segundos, numa demonstracao ao vivo.

Idempotente por construcao: so' lousa em estado 'lendo' vai ao modelo. Abrir a
tela duas vezes nao custa duas leituras, e recarregar a pagina depois de uma
falha nao reprocessa em silencio — o professor pede de novo se quiser.
"""

import logging

from cupcam.ia import chat as chat_ia
from cupcam.ia import preferencias
from cupcam.persistencia.banco import (
    ESTADO_LOUSA_LENDO,
    buscar_lousa,
    concluir_lousa,
    falhar_lousa,
    listar_lousas_da_sessao,
)
from cupcam.ia.prompt import montar_prompt_da_lousa

logger = logging.getLogger("cupcam")

# O que a camera grava. Fixo porque quem produz a imagem e' o nosso proprio
# codigo (cupcam/capture/quadro.py), nao um upload do professor.
TIPO_MIME = "image/jpeg"


def ler_lousa(lousa_id):
    """Le o quadro de UMA lousa e grava o texto. Devolve a lousa atualizada.

    Nao levanta em falha de modelo: a lousa vai pra 'falhou' com o motivo, que
    o professor le na tela. A imagem CONTINUA guardada — o quadro foi
    capturado de verdade, e perder o registro por uma cota estourada seria a
    troca errada.

    Levanta ValueError se a lousa nao existe: ai' e' erro de programacao ou id
    inventado, que merece 404 na rota em vez de virar uma falha silenciosa.
    """
    lousa = buscar_lousa(lousa_id)
    if lousa is None:
        raise ValueError(f"lousa {lousa_id} nao existe")

    # Ja lida (ou ja falhou): devolve o que esta guardado. E' o que torna a
    # leitura idempotente — a tela pode chamar a vontade.
    if lousa["estado"] != ESTADO_LOUSA_LENDO:
        return lousa

    if not chat_ia.chave_configurada():
        # Nao marca como falha: nao ha nada de errado com a imagem, so' falta
        # configurar o servidor. Marcar aqui congelaria a lousa em 'falhou' e o
        # professor teria que capturar de novo depois de por a chave.
        return lousa

    modelo = preferencias.ler_modelo()
    try:
        texto = chat_ia.enviar_imagem(
            montar_prompt_da_lousa(),
            imagem=lousa["imagem"],
            tipo_mime=TIPO_MIME,
            modelo=modelo,
        )
    except Exception as erro:
        logger.warning(f"[lousa] falha ao ler o quadro {lousa_id}: {erro!r}")
        falhar_lousa(lousa_id, str(erro))
        return buscar_lousa(lousa_id)

    concluir_lousa(lousa_id, (texto or "").strip(), modelo)
    return buscar_lousa(lousa_id)


def ler_lousas_pendentes(sessao_id):
    """Le todas as lousas da aula que ainda nao foram lidas. Devolve a lista.

    A lista NAO traz a imagem (listar_lousas_da_sessao ja' a omite): a tela
    mostra o texto e busca cada JPEG pela rota propria.

    Uma falha numa lousa nao impede as outras de serem lidas — cada uma guarda
    seu proprio estado.
    """
    for lousa in listar_lousas_da_sessao(sessao_id):
        if lousa["estado"] == ESTADO_LOUSA_LENDO:
            ler_lousa(lousa["id"])
    return listar_lousas_da_sessao(sessao_id)
