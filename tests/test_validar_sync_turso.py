"""Testes de guard do tools/validar_sync_turso.py -- sem rede, sem Turso real.

Cobre os tres guards que impedem apagar producao (ver docstring do modulo):
userinfo na URL de teste ("@"), host de teste == host de producao (mesmo por
baixo de esquema/porta/barra/capitalizacao diferentes) e host de teste sem a
substring "teste". Nenhum destes cenarios pode alcancar a rede -- por isso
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


def test_userinfo_na_url_de_teste_recusa(monkeypatch, capsys):
    """O bypass do fix round 2: "teste@HOST" passava os dois guards antigos.

    "teste@cupcam-prod.turso.io" contem a palavra "teste" (guard 2 deixaria
    passar) e e' uma STRING diferente da URL de producao (guard 1 por string,
    ou por `.netloc`, deixaria passar) -- mas e' o MESMO host de producao com
    userinfo grudado na frente. Guard 0 barra pela presenca de "@", antes de
    qualquer comparacao de host.
    """
    monkeypatch.setenv("CUPCAM_TURSO_URL", "libsql://cupcam-prod.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_URL", "libsql://teste@cupcam-prod.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_TOKEN", "token-qualquer")

    assert validar.main() == 2
    assert "RECUSADO" in capsys.readouterr().out


def test_porta_diferente_nao_engana_o_guard_de_host_igual_a_producao(monkeypatch, capsys):
    """Porta sozinha nao pode disfarcar o mesmo host de producao.

    Host de producao SEM a palavra "teste" de proposito: se o guard de porta
    falhasse, o script cairia direto no guard 2 (que aceitaria, ja' que nem
    checa "teste" aqui) e prosseguiria pra rede.
    """
    monkeypatch.setenv("CUPCAM_TURSO_URL", "libsql://cupcam-prod.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_URL", "libsql://cupcam-prod.turso.io:443")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_TOKEN", "token-qualquer")

    assert validar.main() == 2
    assert "RECUSADO" in capsys.readouterr().out


def test_url_sem_esquema_recusa_por_host_vazio(monkeypatch, capsys):
    """Sem "://", urlsplit nao acha host nenhum -- NAO ha fallback schemeless.

    Um fallback do tipo "pega o trecho antes da primeira barra" foi removido
    no fix round 2 porque tratava esse caso como host valido, e um host
    mal-formado "igual" ao proprio nunca deveria contar como igual de verdade.
    """
    monkeypatch.delenv("CUPCAM_TURSO_URL", raising=False)
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_URL", "cupcam-teste.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_TOKEN", "token-qualquer")

    assert validar.main() == 2
    assert "RECUSADO" in capsys.readouterr().out


def test_host_extrai_host_minusculo_sem_userinfo_nem_porta():
    """Checagem positiva de _host, direto, sem passar por main() nem rede."""
    assert validar._host("libsql://cupcam-teste-X.turso.io") == "cupcam-teste-x.turso.io"
