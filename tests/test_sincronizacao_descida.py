import pytest

import cupcam.persistencia.sincronizacao.descida as descida
from apoio_sincronizacao import (
    NuvemQueContaViagens,
    banco_completo,
    popular_cadastro,
    popular_sessao,
)
from cupcam.persistencia.sincronizacao.descida import descer


@pytest.fixture
def local():
    conn = banco_completo()
    yield conn
    conn.close()


@pytest.fixture
def nuvem():
    conn = banco_completo()
    yield conn
    conn.close()


def _contar(conn, tabela, onde="1=1", args=()):
    return conn.execute('SELECT COUNT(*) FROM "{}" WHERE {}'.format(tabela, onde), args).fetchone()[0]


def test_aluno_cadastrado_no_site_chega_no_notebook(local, nuvem):
    """O bug escondido: sem descer, a camera nunca reconhecia aluno cadastrado pelo site."""
    popular_cadastro(nuvem)

    descer(local, nuvem)

    assert local.execute("SELECT embedding FROM faces_cadastradas WHERE aluno_ra='RA1'").fetchone()[0] == b"\x01"
    assert _contar(local, "aulas") == 1


def test_o_que_o_site_apagou_some_do_notebook(local, nuvem):
    popular_cadastro(local)
    local.execute("INSERT INTO lembretes (texto, data, feito, criado_em) VALUES ('velho', '2026-09-01', 0, 'x')")
    local.commit()
    popular_cadastro(nuvem)

    descer(local, nuvem)

    assert _contar(local, "lembretes") == 0


def test_sessao_que_ainda_nao_subiu_fica_intocada(local, nuvem):
    """Aula de terca sem Wi-Fi: a descida de quarta nao pode apaga-la."""
    popular_cadastro(local)
    popular_sessao(local, 5)
    local.execute(
        "INSERT INTO conteudos_aula (sessao_id, fonte, gerado_em) VALUES (5, 'nenhuma', 'x')"
    )
    local.commit()
    popular_cadastro(nuvem)

    descer(local, nuvem)

    assert _contar(local, "sessoes", "id = 5") == 1
    assert _contar(local, "chamada", "sessao_id = 5") == 1
    assert _contar(local, "conteudos_aula", "sessao_id = 5") == 1


def test_sessao_conhecida_recebe_a_confirmacao_do_professor(local, nuvem):
    popular_cadastro(local)
    popular_sessao(local, 1)
    popular_cadastro(nuvem)
    popular_sessao(nuvem, 1)
    nuvem.execute("UPDATE chamada SET presente = 0, confirmado_professor = 1 WHERE sessao_id = 1")
    nuvem.execute("UPDATE sessoes SET aula_id = NULL WHERE id = 1")
    nuvem.commit()

    descer(local, nuvem)

    presente, confirmado = local.execute(
        "SELECT presente, confirmado_professor FROM chamada WHERE sessao_id = 1"
    ).fetchone()
    assert (presente, confirmado) == (0, 1)
    assert local.execute("SELECT aula_id FROM sessoes WHERE id = 1").fetchone()[0] is None


def test_ids_de_chamada_colidindo_nao_quebram(local, nuvem):
    """Chamada nasce dos dois lados com autoincremento: os ids podem bater."""
    popular_cadastro(local)
    popular_sessao(local, 2)  # pendente, chamada local id 1
    popular_cadastro(nuvem)
    popular_sessao(nuvem, 1)  # conhecida, chamada da nuvem id 1
    local.commit()

    descer(local, nuvem)

    assert _contar(local, "chamada") == 2


def test_anexo_so_baixa_o_arquivo_uma_vez(local):
    interno = banco_completo()
    popular_cadastro(interno)
    interno.execute(
        "INSERT INTO aula_anexos (id, aula_id, data, nome, tipo, tamanho, conteudo, enviado_em)"
        " VALUES (7, 1, '2026-09-28', 'plano.pdf', 'application/pdf', 3, X'AABBCC', 'x')"
    )
    interno.commit()
    nuvem = NuvemQueContaViagens(interno)

    descer(local, nuvem)
    assert nuvem.viagens == 2  # tudo + o arquivo novo
    assert local.execute("SELECT conteudo FROM aula_anexos WHERE id = 7").fetchone()[0] == b"\xaa\xbb\xcc"

    descer(local, nuvem)
    assert nuvem.viagens == 3  # so' a viagem de sempre: nada novo pra baixar


def test_anexo_apagado_no_site_some_do_notebook(local, nuvem):
    popular_cadastro(local)
    local.execute(
        "INSERT INTO aula_anexos (id, aula_id, data, nome, tipo, tamanho, conteudo, enviado_em)"
        " VALUES (7, 1, '2026-09-28', 'velho.pdf', 'application/pdf', 1, X'00', 'x')"
    )
    local.commit()
    popular_cadastro(nuvem)

    descer(local, nuvem)

    assert _contar(local, "aula_anexos") == 0


def test_sem_anexo_novo_e_uma_viagem_so(local):
    interno = banco_completo()
    popular_cadastro(interno)
    nuvem = NuvemQueContaViagens(interno)

    descer(local, nuvem)

    assert nuvem.viagens == 1


def test_descida_nunca_escreve_na_nuvem(local, nuvem):
    popular_cadastro(nuvem)
    antes = nuvem.total_changes

    descer(local, nuvem)

    assert nuvem.total_changes == antes


def test_coluna_que_so_existe_na_nuvem_nao_quebra(local, nuvem):
    """Migracao que ja' rodou na nuvem e ainda nao no notebook."""
    popular_cadastro(nuvem)
    nuvem.execute("ALTER TABLE alunos ADD COLUMN apelido TEXT")
    nuvem.commit()

    descer(local, nuvem)

    assert _contar(local, "alunos") == 1


def test_falha_no_meio_deixa_o_notebook_como_estava(local, nuvem, monkeypatch):
    popular_cadastro(local)
    local.execute("INSERT INTO lembretes (texto, data, feito, criado_em) VALUES ('meu', '2026-09-01', 0, 'x')")
    local.commit()
    popular_cadastro(nuvem)

    montar_real = descida._montar_operacoes

    def montar_com_erro_no_fim(*args, **kwargs):
        operacoes, contagem = montar_real(*args, **kwargs)
        operacoes.append(("INSERT INTO tabela_que_nao_existe VALUES (1)", (), False))
        return operacoes, contagem

    monkeypatch.setattr(descida, "_montar_operacoes", montar_com_erro_no_fim)

    with pytest.raises(Exception):
        descer(local, nuvem)

    assert _contar(local, "lembretes") == 1
    assert local.execute("PRAGMA foreign_keys").fetchone()[0] == 1
