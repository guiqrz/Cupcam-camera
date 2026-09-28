"""Testes de guard do tools/validar_sync_turso.py -- sem rede, sem Turso real.

Cobre os tres guards que impedem apagar producao (ver docstring do modulo):
userinfo na URL de teste ("@"), host de teste == host de producao (mesmo por
baixo de esquema/porta/barra/capitalizacao diferentes, e fail CLOSED quando o
host de producao nao da' pra identificar) e host de teste sem a substring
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
    """Guard independente do de producao: host de teste precisa se anunciar como tal.

    CUPCAM_TURSO_URL precisa estar valida e DIFERENTE do host de teste aqui —
    do contrario (fix round 3, fail CLOSED) quem dispara primeiro e' o guard
    de producao ausente/invalida, e este teste deixaria de exercitar o guard
    2, que e' o que ele quer provar.
    """
    monkeypatch.setenv("CUPCAM_TURSO_URL", "libsql://cupcam-prod.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_URL", "libsql://cupcamdb.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_TOKEN", "token-qualquer")

    assert validar.main() == 2
    saida = capsys.readouterr().out
    assert "RECUSADO" in saida
    assert "'teste' no nome" in saida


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


def test_producao_ausente_recusa_por_fail_closed(monkeypatch, capsys):
    """Guard 1 fail CLOSED: sem host de producao valido, o script recusa de vez.

    URL de teste aqui e' impecavel (esquema valido, contem "teste", sem "@")
    de proposito -- se o guard de producao fosse fail-OPEN (versao do fix
    round 2), este cenario passaria direto pros guards seguintes e chegaria
    em preparar_banco_na_nuvem. Nao da' pra provar teste != producao sem
    saber qual e' a producao.
    """
    monkeypatch.delenv("CUPCAM_TURSO_URL", raising=False)
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_URL", "libsql://cupcam-teste-x.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_TOKEN", "token-qualquer")

    assert validar.main() == 2
    saida = capsys.readouterr().out
    assert "RECUSADO" in saida
    assert "host de producao" in saida


def test_producao_schemeless_nao_desliga_o_guard_1(monkeypatch, capsys):
    """O bypass reproduzido no fix round 3.

    CUPCAM_TURSO_URL sem esquema -> `_host(producao)` devolve "". No codigo do
    fix round 2, a condicao era `if url_producao and host_teste == _host(...)`,
    e como a STRING url_producao nao era vazia mas `_host(url_producao)` sim,
    a comparacao `host_teste == ""` dava falso e o guard 1 NUNCA disparava —
    mesmo com o host de teste identico ao de producao. Pra piorar, o host
    escolhido contem "teste" (guard 2 tambem deixava passar). O script ia
    direto pra preparar_banco_na_nuvem.
    """
    monkeypatch.setenv("CUPCAM_TURSO_URL", "cupcam-prod-teste.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_URL", "libsql://cupcam-prod-teste.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_TOKEN", "token-qualquer")

    assert validar.main() == 2
    saida = capsys.readouterr().out
    assert "RECUSADO" in saida
    assert "host de producao" in saida


def test_host_descarta_o_ponto_final_de_fqdn():
    """Revisao final F7: "HOST." (FQDN com ponto final) e' o MESMO host."""
    assert validar._host("libsql://cupcam-teste-x.turso.io.") == "cupcam-teste-x.turso.io"


def test_ponto_final_nao_disfarca_o_host_de_producao(monkeypatch, capsys):
    """Host de producao contem "teste" de proposito: se o ponto final
    enganasse o guard 1, o guard 2 deixaria passar e o script iria pra rede."""
    monkeypatch.setenv("CUPCAM_TURSO_URL", "libsql://cupcam-prod-teste.turso.io")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_URL", "libsql://cupcam-prod-teste.turso.io.")
    monkeypatch.setenv("CUPCAM_TURSO_TESTE_TOKEN", "token-qualquer")

    assert validar.main() == 2
    assert "mesmo de producao" in capsys.readouterr().out


# --- roteiros novos (revisao final F7), rodados contra SQLite em memoria ---
# Os mesmos passos que o script roda no Turso de teste, aqui sem rede: prova
# que o roteiro em si esta' certo antes de alguem aponta-lo pro banco de teste.


def _local_e_nuvem():
    from apoio_sincronizacao import NuvemQueContaViagens, banco_completo, popular_cadastro
    from cupcam.persistencia.sincronizacao.descida import descer

    interno = banco_completo()
    popular_cadastro(interno)
    nuvem = NuvemQueContaViagens(interno)
    local = banco_completo()
    descer(local, nuvem)
    return local, nuvem


def test_cenario_do_inicio_da_camera_passa_com_a_sync_atual(capsys):
    local, nuvem = _local_e_nuvem()

    assert validar._cenario_inicio_da_camera(local, nuvem) is True
    assert "FALHOU" not in capsys.readouterr().out


def test_medicao_de_volume_semeia_pelo_local_e_sobe_tudo(capsys):
    local, nuvem = _local_e_nuvem()

    tempos = validar._medir_volume(local, nuvem, sessoes=5, alunos=3)

    assert len(tempos) == 3
    assert nuvem.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 5
    assert nuvem.execute("SELECT COUNT(*) FROM chamada").fetchone()[0] == 15
    assert "5 sessoes x 3 chamada" in capsys.readouterr().out
