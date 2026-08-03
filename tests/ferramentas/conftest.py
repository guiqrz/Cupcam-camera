"""Fixtures compartilhadas pelos testes de tests/ferramentas/.

`banco` e' o mesmo padrao de tests/conftest.py (banco_temporario): aponta
banco.DB_PATH pra um arquivo isolado em tmp_path e inicializa o schema. Fica
com nome mais curto aqui porque estes testes usam a fixture em quase toda
funcao — reproduz o padrao existente, nao inventa um novo.

O modulo de persistencia e' importado como `_banco` (nao `banco`) porque a
fixture abaixo se chama `banco`: no mesmo nome, a fixture sobrescreveria o
modulo no namespace do arquivo.
"""

import pytest

import cupcam.persistencia.banco as _banco


@pytest.fixture
def banco(monkeypatch, tmp_path):
    caminho = tmp_path / "teste_cupcam.db"
    monkeypatch.setattr(_banco, "DB_PATH", str(caminho))
    _banco.inicializar_banco()
    return caminho
