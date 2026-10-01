"""Roteiros da aula (01/10/2026). Unica porta pra `roteiros_de_aula`.

Um roteiro por plano. `salvar_roteiro` substitui o anterior, e por isso so'
e' chamado com um roteiro JA validado: se a geracao nova falhar, o antigo
continua la' (o professor nunca fica sem nada por um clique em "gerar de novo").
"""

import json
from datetime import datetime

from cupcam.ia.roteiro import gerar_roteiro
from cupcam.persistencia.banco import get_connection, inicializar_banco
from cupcam.planejamento import contexto, planos


class PlanoInexistenteError(LookupError):
    pass


class SemEtapasError(ValueError):
    """O plano nao tem etapas: o roteiro e' um bloco por etapa, sem elas nao ha roteiro."""


def salvar_roteiro(plano_id, conteudo, modelo):
    inicializar_banco()
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO roteiros_de_aula (plano_id, conteudo_json, modelo, gerado_em) "
            "VALUES (?, ?, ?, ?)",
            (plano_id, json.dumps(conteudo, ensure_ascii=False), modelo,
             datetime.now().isoformat(timespec="seconds")),
        )


def buscar_roteiro(plano_id):
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT plano_id, conteudo_json, modelo, gerado_em FROM roteiros_de_aula WHERE plano_id = ?",
            (plano_id,),
        ).fetchone()
    if linha is None:
        return None
    resultado = dict(linha)
    resultado["conteudo"] = json.loads(resultado.pop("conteudo_json"))
    return resultado


def gerar_e_salvar(plano_id, enviar=None, dormir=None):
    """Gera o roteiro do plano e substitui o anterior SO' se o novo validou.

    `contexto.montar_contexto` e' lido pelo modulo (e nao importado por nome)
    de proposito: o teste da sentinela troca essa funcao pra provar que o
    contexto chega ao modelo e nunca e' gravado.
    """
    plano = planos.buscar_plano(plano_id)
    if plano is None:
        raise PlanoInexistenteError(plano_id)
    if not plano["campos"].get("metodologia"):
        raise SemEtapasError()
    ctx = contexto.montar_contexto(plano["turma_id"], data=plano["data"])
    gerado = gerar_roteiro(plano, ctx, enviar=enviar, dormir=dormir)
    salvar_roteiro(plano_id, gerado["conteudo"], gerado["modelo"])
    return buscar_roteiro(plano_id)
