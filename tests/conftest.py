import time

import pytest

import cupcam.persistencia.banco as banco


@pytest.fixture
def relogio(monkeypatch):
    """Substitui time.monotonic() por um relogio controlavel manualmente no teste."""
    estado = {"agora": 0.0}
    monkeypatch.setattr(time, "monotonic", lambda: estado["agora"])
    return estado


@pytest.fixture(autouse=True)
def log_isolado(monkeypatch, tmp_path):
    """Isola qualquer teste que chame cupcam.main() do cupcam.log real do projeto."""
    import cupcam.main as m

    monkeypatch.setattr(m, "LOG_PATH", str(tmp_path / "teste_cupcam.log"))


@pytest.fixture
def banco_temporario(monkeypatch, tmp_path):
    """Aponta o banco pra um arquivo temporario isolado (limpo automaticamente pelo pytest)."""
    caminho = tmp_path / "teste_cupcam.db"
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))
    banco.inicializar_banco()
    return caminho
