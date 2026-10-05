"""Plano de aula pelo Cup AI (29/09/2026): ler o historico de cada turma e gravar os planos.

`preparar_planejamento` so' le (nunca chama IA). `salvar_planos_de_aula` so'
CRIA — nunca sobrescreve nada, por isso nao pede confirmacao (mesmo criterio
de montar_lista_de_exercicios). Sobrescrever a agenda e' botao do professor
no cartao, nunca acao do modelo.
"""

from cupcam.gestao import escopo as esc
from cupcam.ia.ferramentas._comum import _texto
from cupcam.planejamento import contexto, planos
from cupcam.planejamento.campos import CamposInvalidosError

MAXIMO_DE_TURMAS = 6


def _id_valido(valor):
    """Inteiro positivo, ou None. bool e' subclasse de int e nao e' id."""
    return valor if isinstance(valor, int) and not isinstance(valor, bool) and valor > 0 else None


def _ids_de_turma(valor):
    if not isinstance(valor, list):
        return []
    return [i for i in map(_id_valido, valor) if i is not None][:MAXIMO_DE_TURMAS]


def _preparar_planejamento(argumentos):
    turma_ids = _ids_de_turma(argumentos.get("turma_ids"))
    tema = _texto(argumentos.get("tema"))
    if not turma_ids:
        return {"ok": False, "erro": "informe turma_ids (use listar_turmas se não souber o id)."}
    if not tema:
        return {"ok": False, "erro": "informe o tema: pergunte ao professor o que ele vai ensinar."}
    data = _texto(argumentos.get("data")) or None
    turmas, erros = [], []
    escopo = esc.escopo_atual()
    for turma_id in turma_ids:
        # Papeis: turma onde o professor nao da' aula responde igual a
        # inexistente (o contexto traz conteudo e falas das aulas dela).
        if escopo is not None and not _turma_visivel(escopo, turma_id):
            ctx = None
        else:
            ctx = contexto.montar_contexto(turma_id, data=data, escopo=escopo)
        if ctx is None:
            erros.append(f"turma {turma_id} não existe.")
        else:
            turmas.append(ctx)
    return {"ok": bool(turmas), "tema": tema, "turmas": turmas, "erros": erros}


def _turma_visivel(escopo, turma_id):
    """pode_ver_turma tolerante a id de tipo errado (vem do modelo)."""
    return isinstance(turma_id, int) and esc.pode_ver_turma(escopo, turma_id)


def _salvar_planos_de_aula(argumentos):
    brutos = argumentos.get("planos")
    if not isinstance(brutos, list) or not brutos:
        return {"ok": False, "erro": "informe planos: um por turma, com turma_id, tema e campos."}
    criados, erros = [], []
    for bruto in brutos[:MAXIMO_DE_TURMAS]:
        if not isinstance(bruto, dict):
            erros.append("um dos planos não é um objeto.")
            continue
        # Id de tipo errado (objeto, lista) chegaria ao SQLite e derrubaria a
        # resposta inteira; aqui vira erro do plano (turma) ou plano sem aula.
        turma_id = _id_valido(bruto.get("turma_id"))
        if turma_id is None:
            erros.append(f"turma_id inválido: {bruto.get('turma_id')!r} (use o id de listar_turmas).")
            continue
        escopo = esc.escopo_atual()
        if escopo is not None and not _turma_visivel(escopo, turma_id):
            erros.append(f"turma {turma_id} não existe.")
            continue
        aula_id = _id_valido(bruto.get("aula_id"))
        # Papeis: plano so' aponta pra aula do proprio professor (gravar na
        # agenda escreveria na preparacao de outra pessoa).
        if escopo is not None and aula_id is not None and not esc.pode_ver_aula(escopo, aula_id):
            erros.append(f"turma {turma_id}: a aula {aula_id} não é sua.")
            continue
        try:
            criados.append(planos.criar_plano(
                turma_id, bruto.get("tema"), bruto.get("campos"),
                aula_id=aula_id, data=_texto(bruto.get("data")) or None,
                professor_id=esc.dono_para_gravar(),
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
