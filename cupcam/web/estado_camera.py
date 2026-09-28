"""Monta e grava o estado ao vivo da captura (estado_camera.json).

Isolado do main pra ser testavel sem camera: recebe o resultado do agregador
(mesmo dict que o main ja tem em maos) e devolve o dict pronto pra virar JSON.
O alerta de atencao e' calculado aqui, no limiar unico do config.
"""

import datetime
import json
import os

from cupcam import modos
from cupcam.config import LIMIAR_ALERTA_ATENCAO

_FORMATO_TIMESTAMP = "%Y-%m-%dT%H:%M:%S"


def montar_estado(
    *,
    pid,
    turma,
    sessao_id,
    presentes,
    total,
    resultado,
    fps,
    mqtt,
    modo=modos.PADRAO,
    audio_ativo=False,
    iniciada_em=None,
    cadastro_desatualizado=False,
):
    """Dict do estado ao vivo. Campos anonimos exceto a chamada N/M (presenca).

    turma/sessao_id sao None quando a sala nao tem aula agendada no horario.
    resultado e' o dict do agregador; percentuais pode vir vazio (turma vazia)
    ou o dict inteiro pode vir vazio num modo que nao mede atencao.

    `mede_atencao` existe pro site distinguir "0% de dispersao" de "nao estamos
    medindo": nos modos Descanso e Prova nao ha classificacao de pose, entao
    pct_desatento fica em 0.0 por ausencia de dado, nao porque a turma esta
    atenta. Sem essa flag o app mostraria "0% disperso" como se fosse otimo.

    `iniciada_em` e' QUANDO A SESSAO COMECOU, e nao se confunde com
    `atualizado_em` (que e' o instante deste ciclo, reescrito a cada segundo).
    A tela de Camera mostra ha quanto tempo a captura esta no ar, e essa conta
    so' e' possivel com o inicio — sem ele a unica alternativa seria o app
    cronometrar do momento em que ABRIU a tela, o que mentiria toda vez que o
    professor entrasse com a aula ja em andamento.

    Vem de `sessoes.iniciada_em`, que ja existia no banco: e' o mesmo timestamp
    do registro da aula, nao um relogio paralelo que poderia divergir dele.
    None quando nao ha sessao (sala sem aula no horario).
    """
    percentuais = resultado.get("percentuais", {})
    pct_desatento = round(
        percentuais.get("desatento", 0.0) + percentuais.get("usando_celular", 0.0), 4
    )
    mede_atencao = modos.grava_engajamento(modo)
    return {
        "atualizado_em": datetime.datetime.now().strftime(_FORMATO_TIMESTAMP),
        "pid": pid,
        "turma": turma,
        "sessao_id": sessao_id,
        "iniciada_em": iniciada_em,
        "chamada": {"presentes": presentes, "total": total},
        "pct_desatento": pct_desatento,
        "media_pessoas": round(resultado.get("media_pessoas_por_frame", 0.0), 2),
        "fps": round(fps, 1) if fps is not None else None,
        "mqtt": bool(mqtt),
        # Alerta so' faz sentido onde a atencao esta sendo medida — senao o modo
        # Descanso dispararia "turma dispersa" com base num zero inventado.
        "alerta_atencao": mede_atencao and pct_desatento > LIMIAR_ALERTA_ATENCAO,
        "modo": modo,
        "mede_atencao": mede_atencao,
        # Alimenta o aviso "gravando audio" na tela de Camera. Default False de
        # proposito: o app so' mostra o aviso com confirmacao positiva do main,
        # nunca por omissao — gravar sem o professor ver seria gravacao
        # silenciosa de uma sala com menores.
        "audio_ativo": bool(audio_ativo),
        # A sincronizacao falhou ao ligar (subida ou descida, qualquer causa:
        # rede, Turso, schema): a aula segue com a copia do notebook, e aluno
        # cadastrado pelo site ha' pouco pode nao ser reconhecido. O professor
        # precisa saber (spec, decisao D2).
        "cadastro_desatualizado": bool(cadastro_desatualizado),
    }


def escrever_estado(caminho, estado):
    """Grava o estado como JSON. Escrita atomica: grava num .tmp e renomeia,
    pra a API nunca ler um arquivo escrito pela metade."""
    temporario = f"{caminho}.tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump(estado, arquivo, ensure_ascii=False)
    os.replace(temporario, caminho)
