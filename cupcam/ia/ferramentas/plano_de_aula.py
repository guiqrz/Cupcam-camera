"""Plano de aula pelo Cup AI (29/09/2026): ler o historico de cada turma e gravar os planos.

`preparar_planejamento` so' le (nunca chama IA). `salvar_planos_de_aula` so'
CRIA — nunca sobrescreve nada, por isso nao pede confirmacao (mesmo criterio
de montar_lista_de_exercicios). Sobrescrever a agenda e' botao do professor
no cartao, nunca acao do modelo.
"""

from cupcam.ia.ferramentas._comum import _texto
from cupcam.planejamento import contexto, planos
from cupcam.planejamento.campos import CamposInvalidosError

MAXIMO_DE_TURMAS = 6


def _ids_de_turma(valor):
    if not isinstance(valor, list):
        return []
    return [i for i in valor if isinstance(i, int) and not isinstance(i, bool) and i > 0][:MAXIMO_DE_TURMAS]


def _preparar_planejamento(argumentos):
    turma_ids = _ids_de_turma(argumentos.get("turma_ids"))
    tema = _texto(argumentos.get("tema"))
    if not turma_ids:
        return {"ok": False, "erro": "informe turma_ids (use listar_turmas se não souber o id)."}
    if not tema:
        return {"ok": False, "erro": "informe o tema: pergunte ao professor o que ele vai ensinar."}
    data = _texto(argumentos.get("data")) or None
    turmas, erros = [], []
    for turma_id in turma_ids:
        ctx = contexto.montar_contexto(turma_id, data=data)
        if ctx is None:
            erros.append(f"turma {turma_id} não existe.")
        else:
            turmas.append(ctx)
    return {"ok": bool(turmas), "tema": tema, "turmas": turmas, "erros": erros}


def _salvar_planos_de_aula(argumentos):
    brutos = argumentos.get("planos")
    if not isinstance(brutos, list) or not brutos:
        return {"ok": False, "erro": "informe planos: um por turma, com turma_id, tema e campos."}
    criados, erros = [], []
    for bruto in brutos[:MAXIMO_DE_TURMAS]:
        if not isinstance(bruto, dict):
            erros.append("um dos planos não é um objeto.")
            continue
        turma_id = bruto.get("turma_id")
        try:
            criados.append(planos.criar_plano(
                turma_id, bruto.get("tema"), bruto.get("campos"),
                aula_id=bruto.get("aula_id"), data=_texto(bruto.get("data")) or None,
            ))
        except (planos.TurmaInexistenteError, CamposInvalidosError) as erro:
            erros.append(f"turma {turma_id}: {erro}")
    return {
        "ok": bool(criados),
        "plano_ids": [c["id"] for c in criados],
        "planos": [
            {"id": c["id"], "turma_id": c["turma_id"], "data": c["data"], "tema": c["tema"], "avisos": c["avisos"]}
            for c in criados
        ],
        "erros": erros,
    }
