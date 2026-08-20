"""Testes da sincronizacao local -> Turso.

Rodam contra dois SQLite em memoria, sem rede e sem conta no Turso: o cliente do
Turso tem a mesma interface DB-API 2.0 do sqlite3, entao um banco em memoria e'
um dubles fiel pro que importa aqui (ordem de insercao, chaves estrangeiras,
espelhamento). O que ele NAO cobre e' a rede em si — isso so' o teste ponta a
ponta contra o Turso real pega.
"""

import sqlite3

import pytest

from cupcam.persistencia.banco import SCHEMA
from cupcam.persistencia.sincronizacao import (
    ORDEM_DAS_TABELAS,
    ErroDeSincronizacao,
    sincronizar,
    sincronizar_sem_falhar,
    verificar_cobertura_das_tabelas,
)


def _banco_em_memoria():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


@pytest.fixture
def local():
    conn = _banco_em_memoria()
    yield conn
    conn.close()


@pytest.fixture
def nuvem():
    conn = _banco_em_memoria()
    yield conn
    conn.close()


def _popular_aula_completa(conn):
    """Uma aula com o encadeamento inteiro: turma -> aula -> sessao -> filhos."""
    conn.execute("INSERT INTO turmas (id, nome, sala_id) VALUES (1, '8A', 'sala_32A')")
    conn.execute("INSERT INTO materias (id, nome) VALUES (1, 'Biologia')")
    conn.execute(
        "INSERT INTO aulas (id, turma_id, materia_id, dia_semana, hora_inicio,"
        " hora_fim, plano) VALUES (1, 1, 1, 1, '14:00', '15:00', '')"
    )
    conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES ('RA1', 'Ana', 1)")
    conn.execute(
        "INSERT INTO sessoes (id, turma_id, aula_id, iniciada_em)"
        " VALUES (1, 1, 1, '2026-08-19T14:00:00')"
    )
    conn.execute(
        "INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente,"
        " presente, confirmado_professor) VALUES (1, 'RA1', 1, 1, 0)"
    )
    conn.execute(
        "INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame,"
        " percentuais_json) VALUES ('sala_32A', '2026-08-19T14:05:00', 1.0, '{}')"
    )
    conn.commit()


def test_sobe_a_aula_inteira_preservando_o_encadeamento(local, nuvem):
    _popular_aula_completa(local)

    sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert nuvem.execute("SELECT nome FROM turmas WHERE id=1").fetchone()[0] == "8A"
    assert nuvem.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 1
    # A chamada so' pode existir na nuvem se aluno e sessao chegaram ANTES dela.
    assert nuvem.execute("SELECT COUNT(*) FROM chamada").fetchone()[0] == 1
    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 1


def test_devolve_a_contagem_do_que_subiu(local, nuvem):
    _popular_aula_completa(local)

    enviadas = sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert enviadas["turmas"] == 1
    assert enviadas["chamada"] == 1
    assert enviadas["engajamento"] == 1


def test_sincronizar_duas_vezes_nao_duplica(local, nuvem):
    """A operacao e' idempotente: rodar de novo espelha, nao acumula.

    E' o que sustenta o desenho "falhou? a proxima conserta" — sem isso, uma
    sincronizacao repetida quebraria a chave primaria ou dobraria o dado.
    """
    _popular_aula_completa(local)

    sincronizar(conn_local=local, conn_nuvem=nuvem)
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert nuvem.execute("SELECT COUNT(*) FROM turmas").fetchone()[0] == 1
    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 1


def test_a_limpeza_nao_viola_chave_estrangeira(local, nuvem):
    """Regressao: apagar `turmas` com `alunos` e `sessoes` apontando pra ela falha.

    A limpeza tem que ir na ordem FILHO -> PAI, e acontecer inteira antes de
    qualquer insert. Fazer delete-insert tabela a tabela (a versao ingenua)
    quebra aqui na SEGUNDA sincronizacao, quando a nuvem ja' tem dado.
    """
    _popular_aula_completa(local)
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    # A segunda passada e' a que exercita a limpeza com a nuvem povoada.
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert nuvem.execute("SELECT COUNT(*) FROM chamada").fetchone()[0] == 1
    assert nuvem.execute("SELECT COUNT(*) FROM alunos").fetchone()[0] == 1


def test_linha_apagada_no_local_some_da_nuvem(local, nuvem):
    """Espelhar, nao acumular: sem o DELETE a nuvem guardaria lixo pra sempre."""
    _popular_aula_completa(local)
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    local.execute("DELETE FROM engajamento")
    local.commit()
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 0


def test_dado_novo_na_segunda_aula_sobe(local, nuvem):
    _popular_aula_completa(local)
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    local.execute(
        "INSERT INTO sessoes (id, turma_id, aula_id, iniciada_em)"
        " VALUES (2, 1, 1, '2026-08-20T14:00:00')"
    )
    local.commit()
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert nuvem.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 2


def test_banco_vazio_nao_quebra(local, nuvem):
    enviadas = sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert all(quantidade == 0 for quantidade in enviadas.values())


def test_todas_as_tabelas_do_schema_estao_cobertas(local):
    """Tabela nova que ninguem poe em ORDEM_DAS_TABELAS nunca sobe, em silencio.

    Este teste e' o alarme: quando alguem criar uma tabela e esquecer de
    registrar aqui, ele quebra em vez de o dado sumir do site sem aviso.
    """
    esquecidas = verificar_cobertura_das_tabelas(local)

    assert esquecidas == [], (
        "estas tabelas existem no schema mas nao sobem pro Turso: {}".format(esquecidas)
    )


def test_a_ordem_respeita_as_chaves_estrangeiras(local):
    """Toda tabela aparece depois daquelas de que ela depende.

    Verificado contra os foreign keys REAIS do schema, nao contra uma lista
    escrita a mao — assim uma FK nova reordena o teste junto com o codigo.
    """
    posicao = {tabela: indice for indice, tabela in enumerate(ORDEM_DAS_TABELAS)}

    for tabela in ORDEM_DAS_TABELAS:
        referencias = local.execute(
            'PRAGMA foreign_key_list("{}")'.format(tabela)
        ).fetchall()
        for referencia in referencias:
            pai = referencia["table"]
            if pai == tabela or pai not in posicao:
                continue
            assert posicao[pai] < posicao[tabela], (
                "{} depende de {}, mas vem antes dela".format(tabela, pai)
            )


def test_a_conexao_da_nuvem_liga_o_acesso_por_nome_de_coluna():
    """Regressao: sem row_factory, o cliente do Turso devolve TUPLA crua.

    Este projeto le coluna por nome em dezenas de lugares — `linha["nome"]`, as
    migracoes com PRAGMA table_info, os dicts que as rotas montam. Contra tupla,
    tudo isso levanta `TypeError: tuple indices must be integers`, e foi
    exatamente o que derrubou a primeira tentativa de criar o schema na nuvem.

    A suite nao pegava porque os testes usam sqlite3, onde o acesso por nome ja'
    vem ligado. Por isso este teste olha o CODIGO da conexao, nao o
    comportamento de um dubles.
    """
    import inspect

    from cupcam.persistencia import banco

    codigo = inspect.getsource(banco._conexao_turso)

    assert "row_factory" in codigo, (
        "a conexao com o Turso precisa definir row_factory, senao o acesso por "
        "nome de coluna quebra em todo o projeto"
    )


def test_sincronizar_sem_nuvem_configurada_e_erro():
    """Subir sem destino tem que doer: sucesso silencioso esconde o problema."""
    with pytest.raises(ErroDeSincronizacao):
        sincronizar()


def test_sincronizar_sem_falhar_devolve_none_quando_nao_ha_nuvem():
    """O caminho da camera: sem Turso configurado, nao faz nada e nao reclama."""
    assert sincronizar_sem_falhar() is None


def test_sincronizar_sem_falhar_engole_erro_de_rede(monkeypatch):
    """Wi-Fi caindo no fim da aula nao pode derrubar o encerramento da sessao."""
    import cupcam.persistencia.sincronizacao as modulo

    monkeypatch.setattr(modulo, "usando_turso", lambda: True)

    def explodir(*args, **kwargs):
        raise OSError("conexao recusada")

    monkeypatch.setattr(modulo, "sincronizar", explodir)

    assert modulo.sincronizar_sem_falhar() is None


def test_falha_no_meio_nao_deixa_a_nuvem_pela_metade(local, nuvem, monkeypatch):
    """Uma tabela que falha desfaz o lote inteiro, em vez de gravar meio banco."""
    _popular_aula_completa(local)
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    local.execute(
        "INSERT INTO sessoes (id, turma_id, aula_id, iniciada_em)"
        " VALUES (2, 1, 1, '2026-08-20T14:00:00')"
    )
    local.commit()

    import cupcam.persistencia.sincronizacao as modulo

    original = modulo._escrever_tabela

    def falhar_na_chamada(conn_nuvem_, tabela, colunas, linhas):
        if tabela == "chamada":
            raise sqlite3.OperationalError("banco fora do ar")
        return original(conn_nuvem_, tabela, colunas, linhas)

    monkeypatch.setattr(modulo, "_escrever_tabela", falhar_na_chamada)

    with pytest.raises(ErroDeSincronizacao):
        sincronizar(conn_local=local, conn_nuvem=nuvem)

    # A sessao 2 nao pode ter entrado: o rollback desfez tudo do lote que falhou.
    assert nuvem.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 1


def test_lote_grande_sobe_inteiro(local, nuvem):
    """Mais linhas que LINHAS_POR_LOTE: o fatiamento nao pode perder ponta."""
    _popular_aula_completa(local)
    for indice in range(1200):
        local.execute(
            "INSERT INTO engajamento (sala_id, registrado_em,"
            " media_pessoas_por_frame, percentuais_json)"
            " VALUES ('sala_32A', ?, 1.0, '{}')",
            ("2026-08-19T15:{:02d}:{:02d}".format(indice // 60, indice % 60),),
        )
    local.commit()

    sincronizar(conn_local=local, conn_nuvem=nuvem)

    # 1200 novas + a 1 que _popular_aula_completa ja' tinha inserido.
    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 1201
