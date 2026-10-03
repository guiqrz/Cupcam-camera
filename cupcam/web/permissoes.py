"""Papel e dono nas rotas da API (subprojetos B+C, 03/10/2026).

A REGRA mora em cupcam/gestao/escopo.py; aqui ela vira dependencia do FastAPI.

Contrato com o app-cupcam (mesmo das rotas /conta/* do subprojeto A): o
servidor do app chama com a X-API-Key E a sessao da pessoa em X-Sessao.

  - sem sessao / sessao vencida -> 401 "sessao invalida ou expirada." (o app
    le esse detail pra decidir se desloga a pessoa; o 401 da chave e' outro);
  - rota fora do papel -> 403 "sem permissao.";
  - recurso de outro dono -> 404 com o mesmo texto de "nao encontrado" da rota.
    Nunca 403 aqui: 403 confirmaria que aquele id existe.

O admin passa em todo `lado_*`: ele ve os dois lados do app.
"""

from fastapi import Depends, Header, HTTPException

from cupcam.gestao import equipe as gestao_equipe
from cupcam.gestao import escopo as esc
from cupcam.gestao import usuarios as gestao_usuarios

DETALHE_SESSAO_INVALIDA = "sessao invalida ou expirada."
DETALHE_SEM_PERMISSAO = "sem permissao."

PAPEIS_DO_APP = ("admin", "coordenacao", "professor")


def usuario_da_requisicao(x_sessao: str = Header(default="")) -> dict:
    """Dono da sessao do header X-Sessao, ou 401."""
    usuario = gestao_usuarios.usuario_da_sessao(x_sessao)
    if usuario is None:
        raise HTTPException(status_code=401, detail=DETALHE_SESSAO_INVALIDA)
    return usuario


def escopo_da_requisicao(usuario: dict = Depends(usuario_da_requisicao)) -> esc.Escopo:
    """Escopo de quem chama. Conta `aluno` nao usa o app: 403."""
    if usuario["papel"] not in PAPEIS_DO_APP:
        raise HTTPException(status_code=403, detail=DETALHE_SEM_PERMISSAO)
    return esc.Escopo(usuario_id=usuario["id"], papel=usuario["papel"])


def _exigir_papel(escopo, *papeis):
    if not escopo.e_admin and escopo.papel not in papeis:
        raise HTTPException(status_code=403, detail=DETALHE_SEM_PERMISSAO)
    return escopo


def lado_professor(escopo: esc.Escopo = Depends(escopo_da_requisicao)) -> esc.Escopo:
    """Telas de professor (Inicio, Minhas aulas, Chamada, Relatorios): professor ou admin."""
    return _exigir_papel(escopo, "professor")


def lado_coordenacao(escopo: esc.Escopo = Depends(escopo_da_requisicao)) -> esc.Escopo:
    """Tela Coordenacao: coordenacao ou admin."""
    return _exigir_papel(escopo, "coordenacao")


def qualquer_papel(escopo: esc.Escopo = Depends(escopo_da_requisicao)) -> esc.Escopo:
    """Rotas dos dois lados; o filtro de dono, quando ha', fica dentro da rota."""
    return escopo


def so_admin(escopo: esc.Escopo = Depends(escopo_da_requisicao)) -> esc.Escopo:
    return _exigir_papel(escopo)


def membro_da_equipe(usuario: dict = Depends(usuario_da_requisicao)) -> dict:
    """Admin ou coordenacao, ou 403 (aba Equipe, subprojeto A)."""
    if not gestao_equipe.pode_ver_equipe(usuario["papel"]):
        raise HTTPException(status_code=403, detail=DETALHE_SEM_PERMISSAO)
    return usuario


def _negar_se(nao_pode, detalhe):
    if nao_pode:
        raise HTTPException(status_code=404, detail=detalhe)


def exigir_sessao_visivel(escopo, sessao_id):
    _negar_se(not esc.pode_ver_sessao(escopo, sessao_id), f"sessao {sessao_id} nao encontrada")


def exigir_transcricao_visivel(escopo, sessao_id):
    _negar_se(
        not esc.pode_ver_transcricao(escopo, sessao_id), f"sessao {sessao_id} nao encontrada"
    )


def exigir_aula_visivel(escopo, aula_id):
    _negar_se(not esc.pode_ver_aula(escopo, aula_id), f"aula {aula_id} nao encontrada")


def exigir_aula_editavel(escopo, aula_id):
    _negar_se(not esc.pode_editar_aula(escopo, aula_id), f"aula {aula_id} nao encontrada")


def exigir_turma_visivel(escopo, turma_id):
    _negar_se(not esc.pode_ver_turma(escopo, turma_id), f"turma {turma_id} nao encontrada")


def exigir_aluno_visivel(escopo, ra):
    _negar_se(not esc.pode_ver_aluno(escopo, ra), f"aluno {ra} nao encontrado")


# Rotas que NAO passam por escopo_da_requisicao, cada uma por um motivo:
#   /conta/* daqui: login, links e logout -- quem chama ainda nao tem sessao
#     (ou e' justamente o que ela encerra);
#   /camera/*: rodam no NOTEBOOK, que nao tem as sessoes de login (tabela so'
#     da nuvem). Quem decide o papel e' a ponte da Vercel, e a chave da camera
#     so' existe no servidor dela;
#   /resumo-aluno/formatos: lista fixa de formatos, sem dado nenhum.
# tests/test_permissoes_rotas.py falha se aparecer rota fora daqui sem papel.
ROTAS_SEM_PAPEL = frozenset(
    {
        ("GET", "/conta/sessao"),
        ("POST", "/conta/entrar"),
        ("POST", "/conta/link"),
        ("POST", "/conta/aceitar-convite"),
        ("POST", "/conta/definir-nova-senha"),
        ("POST", "/conta/sair"),
        ("GET", "/camera/modos"),
        ("POST", "/camera/rosto"),
        ("POST", "/camera/ligar"),
        ("POST", "/camera/modo"),
        ("GET", "/camera/audio"),
        ("POST", "/camera/audio"),
        ("POST", "/camera/lousa/capturar"),
        ("POST", "/camera/desligar"),
        ("GET", "/camera/estado"),
        ("GET", "/resumo-aluno/formatos"),
    }
)


def exigir_do_criador(escopo, tabela, linha_id, detalhe):
    """Lembrete, evento, conversa, lista ou plano de outra conta = 404 `detalhe`."""
    _negar_se(not esc.pode_ver_do_criador(escopo, tabela, linha_id), detalhe)
