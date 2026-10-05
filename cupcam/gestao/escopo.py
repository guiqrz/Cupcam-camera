"""Quem ve o que (subprojetos B+C, 03/10/2026).

UM lugar decide a regra; rotas (cupcam/web/permissoes.py), consultas e o Cup AI
perguntam aqui, em vez de cada um reinventar o "e' dele?".

As regras, decididas com o usuario em 03/10/2026:

  - admin ve tudo, inclusive transcricao/audio de qualquer aula (decisao do
    usuario em 03/10/2026, respondendo a condicao de parada do CLAUDE.md), com
    UMA excecao: conversas do Cup AI de outras contas (sempre individuais);
  - professor ve o que e' dele -- aula pelo professor_id, sessao pelo dono
    efetivo (ver SQL_DONO_DA_SESSAO) -- e as turmas/alunos onde da' aula;
  - coordenacao nao ve sessao nem conteudo de aula de ninguem: so' a grade e os
    cadastros (turma, aluno, materia, ficha);
  - dono NULL = "da administracao": dados de antes da migracao 28 e sessoes do
    modo automatico. Entram pro admin, nunca pro professor.
"""

import contextlib
import contextvars
from dataclasses import dataclass

from cupcam.persistencia.banco import get_connection

# Dono efetivo de uma sessao: quem ligou a camera; sem isso, o dono da aula
# vinculada. 58 das 68 sessoes do banco real (03/10/2026) nao tinham aula, por
# isso a sessao guarda o proprio dono em vez de depender so' da aula.
# Exige o FROM `sessoes s LEFT JOIN aulas a ON a.id = s.aula_id`.
SQL_DONO_DA_SESSAO = "COALESCE(s.professor_id, a.professor_id)"


@dataclass(frozen=True)
class Escopo:
    """Quem esta' pedindo: id da conta e papel (admin, coordenacao, professor)."""

    usuario_id: int
    papel: str

    @property
    def e_admin(self):
        return self.papel == "admin"

    @property
    def e_coordenacao(self):
        return self.papel == "coordenacao"

    @property
    def e_professor(self):
        return self.papel == "professor"

    @property
    def professor_filtrado(self):
        """Id pra filtrar consultas de aula/sessao; None = sem filtro.

        So' o professor e' filtrado. O admin ve tudo; a coordenacao nem chega
        nas rotas de aula/sessao (barrada pelo papel antes da consulta).
        """
        return self.usuario_id if self.e_professor else None


_ATUAL = contextvars.ContextVar("escopo_atual", default=None)


def escopo_atual():
    """Escopo da requisicao em curso (posto por `usando`), ou None.

    Existe pro Cup AI: as ferramentas recebem so' os argumentos do modelo, e
    passar o escopo por parametro em 19 ferramentas espalharia a regra. None =
    sem contexto (testes antigos, scripts) = comportamento de antes dos papeis.
    """
    return _ATUAL.get()


@contextlib.contextmanager
def usando(escopo):
    """Deixa `escopo` visivel pra quem roda dentro do bloco."""
    token = _ATUAL.set(escopo)
    try:
        yield escopo
    finally:
        _ATUAL.reset(token)


def filtro_do_criador(escopo, coluna="professor_id"):
    """(clausula WHERE, parametros) das tabelas de dono-criador.

    Lembretes, eventos da agenda, conversas, listas e planos: cada conta ve so'
    o que criou, qualquer papel. O admin tambem ve as linhas sem dono -- as de
    antes da migracao 28 sao dele.
    """
    if escopo.e_admin:
        return f"({coluna} = ? OR {coluna} IS NULL)", (escopo.usuario_id,)
    return f"{coluna} = ?", (escopo.usuario_id,)


def _dono_da_sessao(sessao_id):
    """(existe, dono) da sessao. dono None = sem dono."""
    with get_connection() as conn:
        linha = conn.execute(
            f"SELECT {SQL_DONO_DA_SESSAO} AS dono FROM sessoes s "
            "LEFT JOIN aulas a ON a.id = s.aula_id WHERE s.id = ?",
            (sessao_id,),
        ).fetchone()
    if linha is None:
        return False, None
    return True, linha["dono"]


def pode_ver_sessao(escopo, sessao_id):
    """Relatorio, chamada, tempo, lousa, conteudo e diario da sessao."""
    existe, dono = _dono_da_sessao(sessao_id)
    if not existe or escopo.e_coordenacao:
        return False
    return escopo.e_admin or dono == escopo.usuario_id


def pode_ver_transcricao(escopo, sessao_id):
    """Transcricao e audio: o professor dono e o admin; a coordenacao nunca.

    Mesma regra de pode_ver_sessao, mantida como funcao propria de proposito: e'
    o dado mais sensivel do sistema (a fala crua do professor), e uma mudanca de
    regra aqui precisa ser deliberada e testada a parte. O admin ve desde a
    decisao do usuario de 03/10/2026; a coordenacao segue barrada (CLAUDE.md:
    nenhuma tela de coordenacao mostra transcricao).
    """
    return pode_ver_sessao(escopo, sessao_id)


def _dono_da_aula(aula_id):
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT professor_id FROM aulas WHERE id = ?", (aula_id,)
        ).fetchone()
    if linha is None:
        return False, None
    return True, linha["professor_id"]


def pode_ver_aula(escopo, aula_id):
    """Professor: so' a aula dele. Coordenacao e admin: qualquer aula da grade."""
    existe, dono = _dono_da_aula(aula_id)
    if not existe:
        return False
    return not escopo.e_professor or dono == escopo.usuario_id


def pode_editar_aula(escopo, aula_id):
    """Mesma regra de ver. Trocar o DONO e' outra regra (so' coordenacao/admin)."""
    return pode_ver_aula(escopo, aula_id)


def turmas_do_professor(professor_id):
    """Ids das turmas onde o professor tem ao menos uma aula, em ordem."""
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT DISTINCT turma_id FROM aulas WHERE professor_id = ? ORDER BY turma_id",
            (professor_id,),
        ).fetchall()
    return [linha["turma_id"] for linha in linhas]


def pode_ver_turma(escopo, turma_id):
    if escopo.e_professor:
        return turma_id in turmas_do_professor(escopo.usuario_id)
    with get_connection() as conn:
        return (
            conn.execute("SELECT 1 FROM turmas WHERE id = ?", (turma_id,)).fetchone()
            is not None
        )


def pode_ver_aluno(escopo, ra):
    """Professor: aluno das turmas onde da' aula. Coordenacao e admin: qualquer um."""
    with get_connection() as conn:
        linha = conn.execute("SELECT turma_id FROM alunos WHERE ra = ?", (ra,)).fetchone()
    if linha is None:
        return False
    if not escopo.e_professor:
        return True
    return linha["turma_id"] in turmas_do_professor(escopo.usuario_id)


# Tabelas de dono-criador: cada conta ve so' o que criou (ver filtro_do_criador).
# Lista fechada porque o nome entra no SQL por f-string: nada de fora passa.
TABELAS_DO_CRIADOR = frozenset(
    {"lembretes", "agenda_eventos", "conversas", "listas_exercicios", "planos_de_aula"}
)


def pode_ver_do_criador(escopo, tabela, linha_id):
    """A linha `linha_id` de `tabela` existe e e' de quem pede?"""
    if tabela not in TABELAS_DO_CRIADOR:
        raise ValueError(f"tabela sem dono-criador: {tabela}")
    clausula, parametros = filtro_do_criador(escopo)
    with get_connection() as conn:
        linha = conn.execute(
            f"SELECT 1 FROM {tabela} WHERE id = ? AND {clausula}",
            (linha_id, *parametros),
        ).fetchone()
    return linha is not None


def professor_filtrado_atual():
    """professor_filtrado do escopo em curso; None sem escopo ou fora do professor."""
    escopo = escopo_atual()
    return escopo.professor_filtrado if escopo is not None else None


def dono_para_gravar():
    """Quem grava, pro professor_id do que se cria; None sem escopo (antes dos papeis)."""
    escopo = escopo_atual()
    return escopo.usuario_id if escopo is not None else None
