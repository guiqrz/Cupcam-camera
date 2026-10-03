"""Trava de regressao dos papeis (subprojetos B+C, 03/10/2026).

Toda rota da API precisa exigir a sessao de quem chama (direto ou pelas
dependencias de papel). Rota nova sem sessao = este teste vermelho, em vez de
uma rota que devolve dado de todo mundo pra qualquer conta.
"""

import pytest
from fastapi.routing import APIRoute

import cupcam.web.api as api
from cupcam.web import permissoes


def _depende_de(rota, alvo):
    pilha = list(rota.dependant.dependencies)
    while pilha:
        dependencia = pilha.pop()
        if dependencia.call is alvo:
            return True
        pilha.extend(dependencia.dependencies)
    return False


def _rotas_sem_sessao():
    faltando = []
    for rota in api.app.routes:
        if not isinstance(rota, APIRoute):
            continue
        for metodo in sorted(rota.methods):
            chave = (metodo, rota.path)
            if chave in permissoes.ROTAS_SEM_PAPEL:
                continue
            if not _depende_de(rota, permissoes.usuario_da_requisicao):
                faltando.append(chave)
    return faltando


@pytest.mark.xfail(strict=True, reason="rotas ganham papel nas tasks 4-8 do plano")
def test_toda_rota_de_dados_exige_sessao():
    faltando = _rotas_sem_sessao()
    assert faltando == [], f"rotas sem sessao: {faltando}"


def test_excecoes_existem_de_verdade():
    """Uma excecao que nao casa com rota nenhuma e' lixo que esconde erro de digitacao."""
    existentes = {
        (metodo, rota.path)
        for rota in api.app.routes
        if isinstance(rota, APIRoute)
        for metodo in rota.methods
    }
    assert permissoes.ROTAS_SEM_PAPEL <= existentes
