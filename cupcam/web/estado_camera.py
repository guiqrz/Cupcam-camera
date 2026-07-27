"""Monta e grava o estado ao vivo da captura (estado_camera.json).

Isolado do main pra ser testavel sem camera: recebe o resultado do agregador
(mesmo dict que o main ja tem em maos) e devolve o dict pronto pra virar JSON.
O alerta de atencao e' calculado aqui, no limiar unico do config.
"""

import datetime
import json
import os

from cupcam.config import LIMIAR_ALERTA_ATENCAO

_FORMATO_TIMESTAMP = "%Y-%m-%dT%H:%M:%S"


def montar_estado(*, pid, turma, sessao_id, presentes, total, resultado, fps, mqtt):
    """Dict do estado ao vivo. Campos anonimos exceto a chamada N/M (presenca).

    turma/sessao_id sao None quando a sala nao tem aula agendada no horario.
    resultado e' o dict do agregador; percentuais pode vir vazio (turma vazia).
    """
    percentuais = resultado.get("percentuais", {})
    pct_desatento = round(
        percentuais.get("desatento", 0.0) + percentuais.get("usando_celular", 0.0), 4
    )
    return {
        "atualizado_em": datetime.datetime.now().strftime(_FORMATO_TIMESTAMP),
        "pid": pid,
        "turma": turma,
        "sessao_id": sessao_id,
        "chamada": {"presentes": presentes, "total": total},
        "pct_desatento": pct_desatento,
        "media_pessoas": round(resultado.get("media_pessoas_por_frame", 0.0), 2),
        "fps": round(fps, 1) if fps is not None else None,
        "mqtt": bool(mqtt),
        "alerta_atencao": pct_desatento > LIMIAR_ALERTA_ATENCAO,
    }


def escrever_estado(caminho, estado):
    """Grava o estado como JSON. Escrita atomica: grava num .tmp e renomeia,
    pra a API nunca ler um arquivo escrito pela metade."""
    temporario = f"{caminho}.tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump(estado, arquivo, ensure_ascii=False)
    os.replace(temporario, caminho)
