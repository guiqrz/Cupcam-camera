"""Grava o plano de aula na agenda (aula_conteudos) — so' por clique do professor.

Sobrescrever o plano de um encontro e' o passo dificil de desfazer (a coluna
guarda um texto so'), entao ele nunca e' acao do modelo: e' o botao do cartao,
e com plano ja' escrito ele so' passa com `substituir=True`.
"""

from cupcam.gestao import planos as gestao_planos
from cupcam.planejamento import planos
from cupcam.planejamento.campos import ROTULO_DA_BASE, minutos_totais

TAMANHO_DA_PREVIA = 300


class PlanoInexistenteError(LookupError):
    pass


class SemDataError(ValueError):
    """Plano sem aula/data: nao ha encontro na agenda pra gravar."""


class PlanoAtualExisteError(Exception):
    def __init__(self, previa):
        super().__init__("a aula já tem um plano escrito")
        self.previa = previa


def _secao(titulo, itens):
    corpo = "\n".join(f"- {i}" for i in itens) if itens else "—"
    return f"{titulo}\n{corpo}"


def texto_para_agenda(plano):
    """Plano em texto simples pra agenda. As notas vao junto: a agenda e' do professor."""
    c = plano["campos"]
    etapas = [
        f"{e['etapa']}{f' ({e['minutos']} min)' if e['minutos'] else ''}: {e['descricao']}".strip()
        for e in c["metodologia"]
    ]
    bncc = [f"{h['codigo']} — {h['descricao']}".rstrip(" —") for h in c["habilidades_bncc"]]
    notas = [f"{r['texto']} ({ROTULO_DA_BASE[r['base']]})" for r in c["recomendacoes"]]
    total = minutos_totais(c)
    partes = [
        f"Plano de aula — {plano['tema']}" + (f" ({total} min)" if total else ""),
        _secao("Objetivos", c["objetivos"]),
        _secao("Habilidades da BNCC (sugestão da IA, confira)", bncc),
        _secao("Conteúdos", c["conteudos"]),
        _secao("Metodologia", etapas),
        _secao("Recursos", c["recursos"]),
        f"Avaliação\n{c['avaliacao'] or '—'}",
    ]
    if notas:
        partes.append(_secao("Notas para você", notas))
    return "\n\n".join(partes)


def gravar_na_agenda(plano_id, substituir):
    plano = planos.buscar_plano(plano_id)
    if plano is None:
        raise PlanoInexistenteError(plano_id)
    if plano["aula_id"] is None or plano["data"] is None:
        raise SemDataError()
    atual = gestao_planos.buscar_plano(plano["aula_id"], data=plano["data"]).strip()
    if atual and not substituir:
        raise PlanoAtualExisteError(atual[:TAMANHO_DA_PREVIA])
    gestao_planos.definir_plano(plano["aula_id"], texto_para_agenda(plano), data=plano["data"])
