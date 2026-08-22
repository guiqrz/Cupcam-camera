"""A subida da API recusa configuracoes que dariam sucesso silencioso.

Estes testes exercitam o `ciclo_de_vida` (lifespan) do FastAPI, que ate
21/08/2026 nao tinha nenhum: as guardas eram chamadas la' dentro e ninguem
verificava que continuavam ligadas. Uma guarda escrita e nao chamada nao
protege nada.
"""

import asyncio

import pytest

from cupcam import config
from cupcam.web import api


def _subir_api():
    """Roda o lifespan ate o `yield`, como o uvicorn faz na subida."""

    async def _rodar():
        async with api.ciclo_de_vida(api.app):
            pass

    asyncio.run(_rodar())


def test_subida_exposta_sem_destino_na_nuvem_falha(monkeypatch):
    """Regressao 21/08/2026: API exposta sem CUPCAM_TURSO_URL subia normal.

    A camera herda este ambiente, entao a aula gravada nunca chegava ao site.
    """
    monkeypatch.setattr(config, "EXPOSTA_NA_INTERNET", True)
    monkeypatch.setattr(config, "TURSO_URL_CONFIGURADA", False)
    monkeypatch.setattr(config, "API_KEY", "chave-secreta-de-mentira-pro-teste")

    with pytest.raises(RuntimeError, match="CUPCAM_TURSO_URL"):
        _subir_api()


def test_subida_exposta_com_chave_de_desenvolvimento_falha(monkeypatch):
    """A guarda antiga continua ligada — o teste novo nao pode ter desligado."""
    monkeypatch.setattr(config, "EXPOSTA_NA_INTERNET", True)
    monkeypatch.setattr(config, "TURSO_URL_CONFIGURADA", True)
    monkeypatch.setattr(config, "API_KEY", config.CHAVE_DE_DESENVOLVIMENTO)
    monkeypatch.delenv("CUPCAM_PERMITIR_CHAVE_PADRAO", raising=False)

    with pytest.raises(RuntimeError, match="CHAVE DE DESENVOLVIMENTO"):
        _subir_api()


def test_subida_local_sem_nuvem_passa(monkeypatch):
    """Sem tunel, rodar so' no arquivo local e' legitimo: a API sobe."""
    monkeypatch.setattr(config, "EXPOSTA_NA_INTERNET", False)
    monkeypatch.setattr(config, "TURSO_URL_CONFIGURADA", False)

    _subir_api()


def test_subida_exposta_configurada_direito_passa(monkeypatch):
    """O caminho normal: tunel aberto, chave secreta e nuvem configurada."""
    monkeypatch.setattr(config, "EXPOSTA_NA_INTERNET", True)
    monkeypatch.setattr(config, "TURSO_URL_CONFIGURADA", True)
    monkeypatch.setattr(config, "API_KEY", "chave-secreta-de-mentira-pro-teste")

    _subir_api()
