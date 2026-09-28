"""Testes de guard do tools/validar_sync_turso.py -- sem rede, sem Turso real.

So' cobre os dois guards que impedem apagar producao (ver docstring do
modulo): host de teste == host de producao (mesmo por baixo de
esquema/barra/capitalizacao diferentes) e host de teste sem a substring
"teste". Nenhum destes cenarios pode alcancar a rede -- por isso
preparar_banco_na_nuvem e' monkeypatchada pra falhar o teste se for chamada,
e nenhum teste importa turso_serverless.
"""

import pytest

import tools.validar_sync_turso as validar


@pytest.fixture(autouse=True)
def nunca_passa_dos_guards(monkeypatch):
    """Se algum destes testes chegasse a preparar_banco_na_nuvem, um guard falhou."""

    def _falha_se_chamada():
        pytest.fail("guard nao barrou antes de preparar_banco_na_nuvem (chegou na rede)")

    monkeypatch.setattr(validar, "preparar_banco_na_nuvem", _falha_se_chamada)


def test_sem_url_de_teste_recusa(monkeypatch, capsys):
    monkeypatch.delenv("CUPCAM_TURSO_TESTE_URL", raising=False)
    monkeypatch.delenv("CUPCAM_TURSO_TESTE_TOKEN", raising=False)

    assert validar.main() == 2
    assert "Defina" in capsys.readouterr().out


def test_mesmo_host_de_producao_recusa_apesar_do_esquema_diferente(monkeypatch, capsys):
    """O caso que o guard antigo (comparacao de string exata) deixava passar.

    Mesmo banco Turso, duas formas de escrever a URL: esquema diferente
    (libsql:// vs https://), barra final e capitalizacao diferentes. Sem
    comparar por HOST, a URL de teste != URL de producao como STRING, mas e'
    o MESMO banco -- e o script apagaria producao.
    """
    monkeypatch.setenv("CUPCAM_TURSO_URL", "libsql://Cupcam-Prod.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_URL", "https://cupcam-prod.turso.io/")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_TOKEN", "token-qualquer")

    assert validar.main() == 2
    assert "RECUSADO" in capsys.readouterr().out


def test_host_de_teste_sem_a_palavra_teste_recusa(monkeypatch, capsys):
    """Guard independente do de producao: host de teste precisa se anunciar como tal."""
    monkeypatch.delenv("CUPCAM_TURSO_URL", raising=False)
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_URL", "libsql://cupcamdb.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_TOKEN", "token-qualquer")

    assert validar.main() == 2
    assert "RECUSADO" in capsys.readouterr().out
