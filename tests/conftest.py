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


@pytest.fixture(autouse=True)
def migracao_do_zero():
    """Cada teste comeca sem a marca de "ja' migrei nesta execucao".

    inicializar_banco() memoiza pra nao repetir 11 migracoes por requisicao
    contra o Turso (ver o docstring dela). Nos testes isso seria veneno: o
    segundo teste apontaria pra um banco novo e vazio, veria a marca do
    primeiro e pularia a criacao do schema, quebrando com "no such table".

    autouse: vale pra TODO teste, inclusive os que criam banco sem passar pela
    fixture banco_temporario (:memory:, tmp_path proprio). Depender de cada um
    lembrar de resetar seria uma armadilha esperando o proximo teste novo.
    """
    banco.esquecer_migracao_aplicada()
    yield
    banco.esquecer_migracao_aplicada()


@pytest.fixture
def banco_temporario(monkeypatch, tmp_path):
    """Aponta o banco pra um arquivo temporario isolado (limpo automaticamente pelo pytest)."""
    caminho = tmp_path / "teste_cupcam.db"
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))
    banco.inicializar_banco()
    return caminho
