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
    TABELAS_INCREMENTAIS,
    TABELAS_SO_DA_NUVEM,
    ErroDeSincronizacao,
    _Acumulador,
    _escrever_tabela,
    _limpar_tabelas,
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


def test_cobertura_ainda_acusa_tabela_esquecida(local):
    """Aceitar as do login como "fora de proposito" nao pode desligar o alarme."""
    local.execute("CREATE TABLE tabela_nova_esquecida (id INTEGER PRIMARY KEY)")
    assert verificar_cobertura_das_tabelas(local) == ["tabela_nova_esquecida"]


def _popular_login(conn, email, senha_hash):
    """Uma conta com sessao, token e tentativa — as 4 tabelas do login."""
    cursor = conn.execute(
        "INSERT INTO usuarios (email, senha_hash, papel, ativo, criado_em)"
        " VALUES (?, ?, 'professor', 1, '2026-09-26T10:00:00')",
        (email, senha_hash),
    )
    usuario_id = cursor.lastrowid
    conn.execute(
        "INSERT INTO tokens_login (token, usuario_id, criado_em, usado)"
        " VALUES (?, ?, '2026-09-26T10:00:00', 0)",
        ("token-" + email, usuario_id),
    )
    conn.execute(
        "INSERT INTO sessoes_login (token, usuario_id, criado_em)"
        " VALUES (?, ?, '2026-09-26T10:00:00')",
        ("sessao-" + email, usuario_id),
    )
    conn.execute(
        "INSERT INTO tentativas_login_falhas (ip, email, ocorrido_em)"
        " VALUES ('10.0.0.1', ?, '2026-09-26T10:00:00')",
        (email,),
    )
    conn.commit()


def _linhas_do_login(conn):
    return {
        tabela: sorted(
            tuple(linha) for linha in conn.execute('SELECT * FROM "{}"'.format(tabela))
        )
        for tabela in TABELAS_SO_DA_NUVEM
    }


def test_as_tabelas_do_login_ficam_fora_da_sincronizacao():
    """Nenhuma das 4 pode estar nas duas listas ao mesmo tempo."""
    assert TABELAS_SO_DA_NUVEM == frozenset(
        {"usuarios", "tokens_login", "sessoes_login", "tentativas_login_falhas"}
    )
    assert not TABELAS_SO_DA_NUVEM & set(ORDEM_DAS_TABELAS)
    assert not TABELAS_SO_DA_NUVEM & TABELAS_INCREMENTAIS


def test_sincronizar_nao_apaga_contas_criadas_na_nuvem(local, nuvem):
    """Regressao critica: o login roda no Render e ESCREVE direto no Turso. A
    sincronizacao do fim da aula apagava as tabelas "completas" na nuvem — e
    com elas as contas e sessoes que so' existem la'."""
    _popular_aula_completa(local)
    _popular_login(nuvem, "prof@escola.com", "hash-da-nuvem")
    antes = _linhas_do_login(nuvem)

    sincronizar(conn_local=local, conn_nuvem=nuvem)
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert _linhas_do_login(nuvem) == antes
    # E o resto continua sincronizando normalmente.
    assert nuvem.execute("SELECT COUNT(*) FROM turmas").fetchone()[0] == 1


def test_sincronizar_nao_sobe_contas_do_banco_local(local, nuvem):
    """O sentido inverso tambem e' proibido: senha_hash e sessao de um banco de
    desenvolvimento nao podem aparecer na nuvem de producao."""
    _popular_login(local, "dev@local.com", "hash-local")

    enviadas = sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert all(_linhas_do_login(nuvem)[tabela] == [] for tabela in TABELAS_SO_DA_NUVEM)
    assert not TABELAS_SO_DA_NUVEM & set(enviadas)


def test_limpeza_e_escrita_recusam_tabela_so_da_nuvem(nuvem):
    """Trava de ultima linha: mesmo que alguem recoloque uma tabela do login em
    ORDEM_DAS_TABELAS, o sincronizador recusa em vez de apagar contas."""
    acumulador = _Acumulador(nuvem)
    with pytest.raises(ErroDeSincronizacao):
        _limpar_tabelas(acumulador, ["turmas", "usuarios"])
    with pytest.raises(ErroDeSincronizacao):
        _escrever_tabela(acumulador, "sessoes_login", ["token"], [("x",)])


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
    import cupcam.persistencia.sincronizacao._legado as modulo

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

    import cupcam.persistencia.sincronizacao._legado as modulo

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


def test_sincronizar_sem_falhar_avisa_quando_nao_ha_destino(monkeypatch, caplog):
    """Sem CUPCAM_TURSO_URL a aula nao sobe — e isso PRECISA deixar rastro.

    Regressao de 21/08/2026: a API subiu sem a variavel, a camera herdou o
    ambiente furado e `ha_nuvem()` deu falso. A sessao 59 encerrou, transcreveu
    e nunca chegou ao site — sem uma linha de log em nenhum dos dois pontos de
    sincronizacao. O professor viu "aula sumiu"; o log nao tinha o que explicar.

    Devolver None continua certo (rodar so' local e' um modo legitimo). O que
    faltava era o aviso: quem chama isto acabou de encerrar uma aula.
    """
    import logging

    import cupcam.persistencia.sincronizacao._legado as modulo

    monkeypatch.setattr(modulo, "ha_nuvem", lambda: False)

    with caplog.at_level(logging.WARNING):
        assert modulo.sincronizar_sem_falhar() is None

    assert "CUPCAM_TURSO_URL" in caplog.text


def _transcricao_da_sessao(conn, estado, texto):
    """Cria (ou atualiza) a transcricao da sessao 1 do _popular_aula_completa."""
    conn.execute(
        "INSERT INTO transcricoes (id, sessao_id, texto, modelo, gerada_em,"
        " expira_em, estado) VALUES (1, 1, ?, 'parakeet', '2026-08-19T15:00:00',"
        " '2026-10-19T15:00:00', ?)"
        " ON CONFLICT(id) DO UPDATE SET texto = excluded.texto,"
        " estado = excluded.estado",
        (texto, estado),
    )
    conn.commit()


def test_tabela_incremental_sobe_so_as_linhas_novas(local, nuvem):
    """engajamento tinha 4.911 linhas: reenviar todas custava 36,4s por ciclo."""
    _popular_aula_completa(local)
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    local.execute(
        "INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame,"
        " percentuais_json) VALUES ('sala_32A', '2026-08-21T23:00:00', 3.0, '{}')"
    )
    local.commit()

    enviadas = sincronizar(conn_local=local, conn_nuvem=nuvem)

    # A linha nova subiu...
    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 2
    # ...e SO' ela: a que ja' estava la' nao foi reenviada.
    assert enviadas["engajamento"] == 1


def test_linha_editada_em_tabela_completa_chega_na_nuvem(local, nuvem):
    """Regressao 21/08/2026: a sessao 60 ficou presa em 'transcrevendo' na nuvem.

    A transcricao muda de estado DEPOIS de ja' ter subido, mantendo o mesmo id.
    Marca d'agua sozinha nunca a reenviaria — e o site mostrou "processo
    interrompido" pra uma transcricao que estava pronta no banco local, com 752
    caracteres. Por isso `transcricoes` fica FORA das incrementais.
    """
    _popular_aula_completa(local)
    _transcricao_da_sessao(local, estado="transcrevendo", texto="")
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    _transcricao_da_sessao(local, estado="pronta", texto="a aula toda")
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    estado, texto = nuvem.execute(
        "SELECT estado, texto FROM transcricoes WHERE id = 1"
    ).fetchone()
    assert estado == "pronta"
    assert texto == "a aula toda"


def test_nuvem_zerada_reenvia_tudo(local, nuvem):
    """A marca d'agua vive NA NUVEM: se ela some, a proxima sincronizacao repoe tudo.

    E' o que impede a marca de mentir quando o banco da nuvem e' apagado ou
    trocado de instancia — sem isso, as linhas antigas nunca mais subiriam.
    """
    _popular_aula_completa(local)
    sincronizar(conn_local=local, conn_nuvem=nuvem)
    esperado = nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0]

    for tabela in reversed(ORDEM_DAS_TABELAS):
        nuvem.execute('DELETE FROM "{}"'.format(tabela))
    nuvem.execute("DROP TABLE IF EXISTS sincronizacao_marcas")
    nuvem.commit()

    sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == esperado


def test_toda_incremental_tem_id_e_nenhuma_chave_estrangeira(local):
    """A regra das incrementais, verificada no schema — nao so' no comentario.

    Tentar `chamada`, `transcricao_trechos` e `conversa_mensagens` como
    incrementais derrubou 6 testes com "FOREIGN KEY constraint failed": a
    tabela-pai delas e' COMPLETA, entao e' apagada e reinserida a cada ciclo,
    e a linha incremental que nao sobe de novo aponta pro nada nessa janela.

    Sem este teste, a proxima pessoa a mexer em TABELAS_INCREMENTAIS descobre
    isso do mesmo jeito que eu descobri: quebrando.
    """
    for tabela in TABELAS_INCREMENTAIS:
        colunas = local.execute("PRAGMA table_info({})".format(tabela)).fetchall()
        nomes = [coluna[1] for coluna in colunas]
        assert "id" in nomes, "{}: marca d'agua precisa de um id".format(tabela)

        pk = [coluna[1] for coluna in colunas if coluna[5]]
        assert pk == ["id"], "{}: a chave primaria tem que ser o id".format(tabela)

        fks = local.execute(
            "PRAGMA foreign_key_list({})".format(tabela)
        ).fetchall()
        assert not fks, (
            "{} tem chave estrangeira {} — a tabela-pai e' limpa a cada ciclo e "
            "a linha incremental ficaria orfa".format(tabela, [f[2] for f in fks])
        )


def test_linha_antiga_apagada_no_local_some_da_nuvem_e_volta_a_ser_incremental(local, nuvem):
    """Privacidade: o incremental nao pode deixar copia eterna na nuvem.

    Uma linha ABAIXO da marca d'agua nunca seria reenviada — e, sem espelhar o
    apagamento, a nuvem guardaria pra sempre o que o professor mandou apagar.
    A divergencia de contagem devolve a tabela ao modo completo por um ciclo.

    A segunda parte importa tanto quanto a primeira: depois de se recuperar, a
    tabela precisa VOLTAR a ser incremental. Ficar presa no modo completo
    desfaria o ganho inteiro, em silencio.
    """
    _popular_aula_completa(local)
    for momento in ("14:06", "14:07"):
        local.execute(
            "INSERT INTO engajamento (sala_id, registrado_em,"
            " media_pessoas_por_frame, percentuais_json)"
            " VALUES ('sala_32A', '2026-08-19T{}:00', 2.0, '{{}}')".format(momento)
        )
    local.commit()
    sincronizar(conn_local=local, conn_nuvem=nuvem)
    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 3

    # Apaga uma linha ANTIGA, abaixo da marca d'agua.
    local.execute("DELETE FROM engajamento WHERE id = 1")
    local.commit()
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 2
    assert nuvem.execute("SELECT COUNT(*) FROM engajamento WHERE id = 1").fetchone()[0] == 0

    # E o modo incremental volta a valer no ciclo seguinte.
    local.execute(
        "INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame,"
        " percentuais_json) VALUES ('sala_32A', '2026-08-19T14:08:00', 2.0, '{}')"
    )
    local.commit()
    enviadas = sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert enviadas["engajamento"] == 1, "deveria ter voltado ao modo incremental"
    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 3


def test_nuvem_povoada_sem_marca_nao_duplica(local, nuvem):
    """Regressao 21/08/2026: primeira execucao real quebrou com UNIQUE constraint.

    O cenario e' o da migracao: a nuvem ja' tem as linhas de uma sincronizacao
    COMPLETA anterior, mas a tabela de marcas ainda nao existe. Marca zero nao
    significa "espelho vazio" — significa "nao sei nada". Tratar como vazio
    fazia o incremental reinserir tudo por cima e bater em
    "UNIQUE constraint failed: engajamento.id".

    A suite nao pegava porque nela a nuvem sempre nasce vazia JUNTO com a marca.
    """
    _popular_aula_completa(local)
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    # A nuvem continua povoada, mas a marca some — como no primeiro deploy.
    nuvem.execute("DROP TABLE IF EXISTS sincronizacao_marcas")
    nuvem.commit()
    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 1

    sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 1


def test_sincronizacao_agrupa_as_viagens_de_rede(local):
    """~63 viagens a ~1,1s cada era o gargalo real (medido 21/08/2026).

    O custo NAO e' por volume: `alunos` com 7 linhas levou 1,2s contra o Turso
    real, praticamente o mesmo que um lote de 200. O que pesa e' cada ida ate
    la'. Este teste conta as idas, nao os bytes.

    O dubles imita `_session.execute_pipeline`, que e' o caminho usado contra o
    Turso de verdade — contra sqlite3 puro o atalho nem existe.
    """
    from turso_serverless.protocol import decode_value

    _popular_aula_completa(local)

    class NuvemQueContaViagens:
        """SQLite em memoria que se faz passar por conexao do Turso."""

        def __init__(self):
            self.viagens = 0
            self._interno = _banco_em_memoria()
            self._session = self

        def execute_pipeline(self, requisicoes):
            self.viagens += 1
            resultados = []
            for requisicao in requisicoes:
                for passo in requisicao["batch"]["steps"]:
                    comando = passo["stmt"]
                    # decode_value e' o da propria biblioteca: um decodificador
                    # escrito a mao aqui testaria a si mesmo, nao o protocolo.
                    argumentos = [
                        decode_value(argumento)
                        for argumento in comando.get("args", [])
                    ]
                    self._interno.execute(comando["sql"], argumentos)
                resultados.append({"type": "ok", "response": {"result": {}}})
            return resultados

        def execute(self, sql, parametros=()):
            return self._interno.execute(sql, parametros)

        def commit(self):
            self._interno.commit()

        def rollback(self):
            self._interno.rollback()

        def close(self):
            self._interno.close()

    nuvem = NuvemQueContaViagens()
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert nuvem.viagens <= 3, (
        "{} viagens; cada uma custa ~1,1s contra o Turso real".format(nuvem.viagens)
    )
    # E o dado chegou inteiro, nao so' rapido.
    assert nuvem.execute("SELECT COUNT(*) FROM turmas").fetchone()[0] == 1
    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 1
    assert nuvem.execute("SELECT COUNT(*) FROM chamada").fetchone()[0] == 1


def test_insert_carrega_varias_linhas_por_statement(local):
    """Medido 21/08/2026: 200 INSERTs separados = 4,9s; 1 INSERT com 200 VALUES = 1,5s.

    Agrupar as viagens (o teste acima) nao bastou: o Turso executa cada
    statement do batch um a um no servidor, entao 905 statements numa viagem
    ainda custaram 20,3s. O que resolve e' carregar varias linhas no MESMO
    INSERT — `VALUES (?,?),(?,?),...`.
    """
    from turso_serverless.protocol import decode_value

    _popular_aula_completa(local)
    for momento in range(2, 12):
        local.execute(
            "INSERT INTO engajamento (sala_id, registrado_em,"
            " media_pessoas_por_frame, percentuais_json)"
            " VALUES ('sala_32A', '2026-08-19T14:{:02d}:00', 2.0, '{{}}')".format(momento)
        )
    local.commit()

    class NuvemQueContaStatements:
        def __init__(self):
            self.statements = 0
            self._interno = _banco_em_memoria()
            self._session = self

        def execute_pipeline(self, requisicoes):
            resultados = []
            for requisicao in requisicoes:
                for passo in requisicao["batch"]["steps"]:
                    self.statements += 1
                    comando = passo["stmt"]
                    self._interno.execute(
                        comando["sql"],
                        [decode_value(a) for a in comando.get("args", [])],
                    )
                resultados.append({"type": "ok", "response": {"result": {}}})
            return resultados

        def execute(self, sql, parametros=()):
            return self._interno.execute(sql, parametros)

        def commit(self):
            self._interno.commit()

        def rollback(self):
            self._interno.rollback()

        def close(self):
            self._interno.close()

    nuvem = NuvemQueContaStatements()
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    # O que importa nao e' o numero absoluto — ha' um piso estrutural de um
    # DELETE e um INSERT por TABELA (~26 aqui) — e' que ele NAO cresce com o
    # numero de linhas. As 11 linhas de engajamento cabem num INSERT so'.
    com_11_linhas = nuvem.statements

    for momento in range(20, 60):
        local.execute(
            "INSERT INTO engajamento (sala_id, registrado_em,"
            " media_pessoas_por_frame, percentuais_json)"
            " VALUES ('sala_32A', '2026-08-19T14:{:02d}:00', 2.0, '{{}}')".format(momento)
        )
    local.commit()

    nuvem_maior = NuvemQueContaStatements()
    sincronizar(conn_local=local, conn_nuvem=nuvem_maior)

    assert nuvem_maior.statements == com_11_linhas, (
        "51 linhas geraram {} statements contra {} das 11 — o INSERT nao esta "
        "agrupando".format(nuvem_maior.statements, com_11_linhas)
    )
    assert nuvem_maior.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 51


def test_duas_sincronizacoes_concorrentes_nao_quebram(local, nuvem):
    """Regressao 21/08/2026, sessao 61: UNIQUE constraint failed: engajamento.id.

    Duas sincronizacoes rodam em PROCESSOS diferentes e se sobrepoem no fim da
    aula: `main.py` encerrando a sessao e `pos_sessao.py` publicando o estado
    'transcrevendo'. No log, 23:48:25 e 23:48:26 — um segundo de diferenca.

    A que le a marca ANTES e escreve DEPOIS reenvia linhas que a outra ja'
    subiu. No desenho antigo (reenviar tudo com DELETE na frente) isso era
    inofensivo: a segunda apagava e reescrevia. Com o incremental, colide.

    O INSERT precisa tolerar a linha que ja' esta la'. `INSERT OR REPLACE`
    resolve o empate mantendo a versao do LOCAL, que e' a fonte da verdade —
    o sentido da sincronizacao e' unico e nao pode se inverter aqui.
    """
    _popular_aula_completa(local)
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    for momento in range(10, 15):
        local.execute(
            "INSERT INTO engajamento (sala_id, registrado_em,"
            " media_pessoas_por_frame, percentuais_json)"
            " VALUES ('sala_32A', '2026-08-19T14:{:02d}:00', 2.0, '{{}}')".format(momento)
        )
    local.commit()

    # A marca que o processo LENTO leu, antes de o rapido subir as linhas novas.
    marca_velha = nuvem.execute(
        "SELECT ultimo_id FROM sincronizacao_marcas WHERE tabela = 'engajamento'"
    ).fetchone()[0]

    # O processo rapido termina primeiro: sobe tudo e avanca a marca.
    sincronizar(conn_local=local, conn_nuvem=nuvem)

    # Agora o lento acorda com a marca velha na mao e tenta subir de novo.
    nuvem.execute(
        "UPDATE sincronizacao_marcas SET ultimo_id = ? WHERE tabela = 'engajamento'",
        (marca_velha,),
    )
    nuvem.commit()

    sincronizar(conn_local=local, conn_nuvem=nuvem)

    assert nuvem.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0] == 6
