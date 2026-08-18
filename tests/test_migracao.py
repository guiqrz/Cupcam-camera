import contextlib
import sqlite3

import pytest

import cupcam.persistencia.banco as banco


def _montar_schema_antigo(caminho, hora_inicio="09:00", hora_fim="09:45"):
    """Cria um banco no schema PRE-migracao: turmas carregam horario, sessoes
    nao tem aula_id, e nao existem as tabelas materias/aulas. E' o estado real
    do cupcam.db do usuario antes desta feature.

    hora_inicio/hora_fim sao parametros pra dar pra testar horario gravado sem
    zero a' esquerda ('9:00'), que existe em banco anterior a 11/07/2026."""
    conn = sqlite3.connect(caminho)
    conn.executescript(
        """
        CREATE TABLE turmas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            sala_id TEXT NOT NULL,
            dia_semana INTEGER NOT NULL,
            hora_inicio TEXT NOT NULL,
            hora_fim TEXT NOT NULL
        );
        CREATE TABLE alunos (
            ra TEXT PRIMARY KEY,
            nome TEXT NOT NULL,
            turma_id INTEGER NOT NULL REFERENCES turmas(id)
        );
        CREATE TABLE sessoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            turma_id INTEGER NOT NULL REFERENCES turmas(id),
            iniciada_em TEXT NOT NULL,
            encerrada_em TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO turmas (id, nome, sala_id, dia_semana, hora_inicio, hora_fim) "
        "VALUES (1, '32TB', 'sala_32A', 3, ?, ?)",
        (hora_inicio, hora_fim),
    )
    conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES ('12AB-01', 'Ana', 1)")
    conn.execute(
        "INSERT INTO sessoes (id, turma_id, iniciada_em, encerrada_em) "
        "VALUES (7, 1, '2026-07-20 09:00:00', '2026-07-20 09:45:00')"
    )
    conn.commit()
    conn.close()


def test_migracao_converte_turma_antiga_em_turma_mais_aula(monkeypatch, tmp_path):
    caminho = tmp_path / "antigo.db"
    _montar_schema_antigo(caminho)
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))

    banco.inicializar_banco()

    with banco.get_connection() as conn:
        # turmas perdeu as colunas de horario
        colunas_turmas = {r["name"] for r in conn.execute("PRAGMA table_info(turmas)")}
        assert colunas_turmas == {"id", "nome", "sala_id"}
        # a turma antiga virou 1 turma + 1 aula com o horario que tinha
        turma = conn.execute("SELECT * FROM turmas WHERE id = 1").fetchone()
        assert turma["nome"] == "32TB"
        assert turma["sala_id"] == "sala_32A"
        aula = conn.execute("SELECT * FROM aulas WHERE turma_id = 1").fetchone()
        assert aula["dia_semana"] == 3
        assert aula["hora_inicio"] == "09:00"
        assert aula["hora_fim"] == "09:45"
        assert aula["materia_id"] is None
        # aluno e sessao intactos (mesmo turma_id)
        assert conn.execute("SELECT nome FROM alunos WHERE ra = '12AB-01'").fetchone()["nome"] == "Ana"
        assert conn.execute("SELECT turma_id FROM sessoes WHERE id = 7").fetchone()["turma_id"] == 1
        # sessoes ganhou aula_id (NULL na sessao antiga)
        colunas_sessoes = {r["name"] for r in conn.execute("PRAGMA table_info(sessoes)")}
        assert "aula_id" in colunas_sessoes


def test_migracao_normaliza_horario_sem_zero_a_esquerda(monkeypatch, tmp_path):
    """Horario gravado como '9:00' num banco antigo tem que virar '09:00' na aula.

    Horario e' TEXT comparado como STRING no SQL: '9:00' <= '09:05' e' False, entao
    uma aula com '9:00' fica INVISIVEL pra buscar_aula_atual e a chamada automatica
    nunca liga naquela turma — em silencio, sem erro nenhum. E' o mesmo bug que a
    Fase 8 corrigiu no cadastro de turma (11/07/2026); a migracao copiava o texto
    cru com SQL puro, entao reabria o vetor por outra porta.
    """
    caminho = tmp_path / "antigo.db"
    _montar_schema_antigo(caminho, hora_inicio="9:00", hora_fim="10:30")
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))

    banco.inicializar_banco()

    with banco.get_connection() as conn:
        aula = conn.execute("SELECT * FROM aulas WHERE turma_id = 1").fetchone()
    assert aula["hora_inicio"] == "09:00"
    assert aula["hora_fim"] == "10:30"

    # Prova a CONSEQUENCIA, nao so' a forma da string: a mesma comparacao que
    # buscar_aula_atual faz (banco.py:258-259, hora_inicio <= agora < hora_fim,
    # comparadas como TEXT) tem que achar a aula as 09:05. Reproduzida aqui com
    # horario fixo porque buscar_aula_atual le a hora do strftime('now') do
    # proprio SQLite — chamar a funcao de verdade so' passaria entre 09:00 e
    # 10:30 de uma quarta-feira.
    with banco.get_connection() as conn:
        encontrada = conn.execute(
            "SELECT turma_id FROM aulas WHERE hora_inicio <= ? AND hora_fim > ?",
            ("09:05", "09:05"),
        ).fetchone()
    assert encontrada is not None, "aula invisivel pra busca por horario (o bug do '9:00')"
    assert encontrada["turma_id"] == 1


def test_migracao_e_idempotente(monkeypatch, tmp_path):
    caminho = tmp_path / "antigo.db"
    _montar_schema_antigo(caminho)
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))

    banco.inicializar_banco()
    banco.inicializar_banco()  # segunda vez nao pode duplicar aula nem estourar

    with banco.get_connection() as conn:
        total_aulas = conn.execute("SELECT COUNT(*) AS n FROM aulas").fetchone()["n"]
        assert total_aulas == 1


def test_migracao_ignora_residuo_de_turmas_nova_de_tentativa_anterior(monkeypatch, tmp_path):
    """Uma migracao interrompida podia deixar a tabela auxiliar turmas_nova gravada
    em disco. Sem o 'DROP TABLE IF EXISTS turmas_nova', o CREATE estouraria
    'table turmas_nova already exists' em TODA inicializacao seguinte — e como
    inicializar_banco() roda no main.py e em toda funcao de gestao, o sistema
    inteiro pararia de iniciar. Aqui o residuo e' plantado de proposito."""
    caminho = tmp_path / "antigo.db"
    _montar_schema_antigo(caminho)
    residuo = sqlite3.connect(caminho)
    residuo.execute(
        """
        CREATE TABLE turmas_nova (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            nome    TEXT NOT NULL,
            sala_id TEXT NOT NULL
        )
        """
    )
    residuo.execute("INSERT INTO turmas_nova (id, nome, sala_id) VALUES (1, 'lixo', 'sala_lixo')")
    residuo.commit()
    residuo.close()
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))

    banco.inicializar_banco()

    with banco.get_connection() as conn:
        colunas_turmas = {r["name"] for r in conn.execute("PRAGMA table_info(turmas)")}
        assert colunas_turmas == {"id", "nome", "sala_id"}
        # o residuo foi descartado: a turma valeu e' a do banco antigo, nao 'lixo'
        turma = conn.execute("SELECT * FROM turmas WHERE id = 1").fetchone()
        assert turma["nome"] == "32TB"
        # exatamente 1 aula por turma (nenhuma duplicata vinda do residuo)
        aulas_por_turma = conn.execute(
            "SELECT turma_id, COUNT(*) AS n FROM aulas GROUP BY turma_id"
        ).fetchall()
        assert [(r["turma_id"], r["n"]) for r in aulas_por_turma] == [(1, 1)]


def test_migracao_interrompida_no_meio_religa_fk_e_nao_duplica_aula(monkeypatch, tmp_path):
    """A parte de maior risco da feature: falha no MEIO da migracao.

    Injeta um erro logo depois do DROP TABLE turmas (o ponto que antes deixava o
    banco travado) e cobre as duas garantias: (1) a conexao volta com
    PRAGMA foreign_keys = 1 mesmo no caminho de excecao, senao ela passaria a
    aceitar linha orfa em silencio; (2) o ROLLBACK desfaz o INSERT em aulas junto
    com o DDL, entao a segunda tentativa completa a migracao com 1 aula por turma
    em vez de duplicar.
    """
    caminho = tmp_path / "antigo.db"
    _montar_schema_antigo(caminho)
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))

    fk_ao_sair = []
    get_connection_original = banco.get_connection

    class ConexaoQueFalhaNoDrop:
        """Proxy fino da conexao real que estoura no 'DROP TABLE turmas'.

        Precisa ser um proxy porque sqlite3.Connection.execute e' somente-leitura
        (nao da' pra monkeypatchar o metodo direto no objeto). Tudo que nao for
        'execute' cai no __getattr__ e vai pra conexao real.

        get_connection() e' um context manager (fecha a conexao no fim do bloco),
        entao o proxy embrulha a conexao ja aberta por ele e o gerenciamento de
        transacao/fechamento fica com o original — aqui so' interceptamos o SQL.
        """

        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *args, **kwargs):
            if sql.strip().startswith("DROP TABLE turmas"):
                raise sqlite3.OperationalError("falha injetada no meio da migracao")
            return self._conn.execute(sql, *args, **kwargs)

        def __getattr__(self, nome):
            return getattr(self._conn, nome)

    @contextlib.contextmanager
    def get_connection_que_falha():
        with get_connection_original() as conn_real:
            proxy = ConexaoQueFalhaNoDrop(conn_real)
            try:
                yield proxy
            finally:
                # A conexao fecha ao sair deste bloco, entao o estado da FK e'
                # lido agora — depois nao daria mais pra consultar o PRAGMA.
                fk_ao_sair.append(conn_real.execute("PRAGMA foreign_keys").fetchone()[0])

    monkeypatch.setattr(banco, "get_connection", get_connection_que_falha)
    with pytest.raises(sqlite3.OperationalError, match="falha injetada"):
        banco.inicializar_banco()

    # (1) FK religada na conexao da tentativa que falhou, lida antes de ela fechar
    assert fk_ao_sair[0] == 1

    # (2) segunda tentativa (agora sem a falha injetada) completa sem duplicar
    monkeypatch.setattr(banco, "get_connection", get_connection_original)
    banco.inicializar_banco()

    with banco.get_connection() as conn:
        colunas_turmas = {r["name"] for r in conn.execute("PRAGMA table_info(turmas)")}
        assert colunas_turmas == {"id", "nome", "sala_id"}
        aulas_por_turma = conn.execute(
            "SELECT turma_id, COUNT(*) AS n FROM aulas GROUP BY turma_id"
        ).fetchall()
        assert [(r["turma_id"], r["n"]) for r in aulas_por_turma] == [(1, 1)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_banco_novo_ja_nasce_no_schema_novo(banco_temporario):
    with banco.get_connection() as conn:
        colunas_turmas = {r["name"] for r in conn.execute("PRAGMA table_info(turmas)")}
        assert colunas_turmas == {"id", "nome", "sala_id"}
        tabelas = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"materias", "aulas"} <= tabelas
        colunas_sessoes = {r["name"] for r in conn.execute("PRAGMA table_info(sessoes)")}
        assert "aula_id" in colunas_sessoes


# --- materias.cor -------------------------------------------------------------


def _montar_materias_sem_cor(caminho):
    """Cria um banco no schema ATUAL, porem com materias ainda sem a coluna
    `cor`. E' o estado do cupcam.db do usuario antes desta feature: turma ja
    separada de aula, materias existindo, mas sem cor nenhuma."""
    conn = sqlite3.connect(caminho)
    conn.executescript(
        """
        CREATE TABLE turmas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            sala_id TEXT NOT NULL
        );
        CREATE TABLE materias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL
        );
        CREATE TABLE aulas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            turma_id INTEGER NOT NULL REFERENCES turmas(id),
            dia_semana INTEGER NOT NULL,
            hora_inicio TEXT NOT NULL,
            hora_fim TEXT NOT NULL,
            materia_id INTEGER REFERENCES materias(id)
        );
        """
    )
    conn.execute("INSERT INTO materias (id, nome) VALUES (1, 'Biologia')")
    conn.commit()
    conn.close()


def test_migracao_adiciona_cor_em_materias_sem_a_coluna(monkeypatch, tmp_path):
    caminho = tmp_path / "sem_cor.db"
    _montar_materias_sem_cor(caminho)
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))

    banco.inicializar_banco()

    with banco.get_connection() as conn:
        colunas = {r["name"] for r in conn.execute("PRAGMA table_info(materias)")}
        assert "cor" in colunas
        # A materia que ja existia sobrevive, sem cor.
        linha = conn.execute("SELECT nome, cor FROM materias WHERE id = 1").fetchone()
        assert linha["nome"] == "Biologia"
        assert linha["cor"] is None


def test_migracao_de_cor_e_idempotente(monkeypatch, tmp_path):
    caminho = tmp_path / "sem_cor.db"
    _montar_materias_sem_cor(caminho)
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))

    banco.inicializar_banco()
    with banco.get_connection() as conn:
        conn.execute("UPDATE materias SET cor = 'azul' WHERE id = 1")

    # Segunda chamada nao pode reexecutar o ALTER (erro) nem zerar a cor gravada.
    banco.inicializar_banco()

    with banco.get_connection() as conn:
        assert conn.execute("SELECT cor FROM materias WHERE id = 1").fetchone()["cor"] == "azul"


# --- UNIQUE em turmas.nome ---------------------------------------------------
#
# `turmas.nome` nunca teve UNIQUE, e o banco real acumulou duas turmas chamadas
# 'Turma 8A'. Isso trancou o professor num beco em 07/08/2026 (ver
# resolver_turma_por_nome): o sistema perguntava qual das duas era, e ele nao
# tinha como responder. O desempate por sala destravou o uso; o UNIQUE impede
# que a situacao se repita. Decisao do usuario em 07/08/2026: nome de turma e'
# unico na ESCOLA, nao por sala — duas turmas de mesmo nome em salas diferentes
# nao existem no modelo dele.


def _montar_turmas_sem_unique(caminho, nomes):
    """Banco no schema atual, mas com turmas SEM o indice UNIQUE — e' o estado
    real do cupcam.db antes desta migracao. `nomes` e' uma lista de (id, nome,
    sala_id) pra montar tanto o caso limpo quanto o duplicado."""
    conn = sqlite3.connect(caminho)
    conn.executescript(
        """
        CREATE TABLE turmas (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            nome    TEXT NOT NULL,
            sala_id TEXT NOT NULL
        );
        """
    )
    conn.executemany(
        "INSERT INTO turmas (id, nome, sala_id) VALUES (?, ?, ?)", nomes
    )
    conn.commit()
    conn.close()


def test_migracao_cria_o_unique_em_banco_sem_duplicata(monkeypatch, tmp_path):
    caminho = tmp_path / "sem_unique.db"
    _montar_turmas_sem_unique(
        caminho, [(1, "12A", "sala-1"), (2, "21TC", "sala-2")]
    )
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))

    banco.inicializar_banco()

    with banco.get_connection() as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('12A', 'sala-9')")


def test_unique_ignora_maiuscula_e_nao_deixa_passar_12a_minusculo(
    monkeypatch, tmp_path
):
    """'12a' e '12A' sao a MESMA turma pro professor.

    resolver_turma_por_nome ja compara sem diferenciar caixa, entao um UNIQUE
    sensivel a caixa deixaria entrar exatamente a duplicata que a busca depois
    trataria como ambigua — o beco de volta, pela porta dos lados.
    """
    caminho = tmp_path / "sem_unique.db"
    _montar_turmas_sem_unique(caminho, [(1, "12A", "sala-1")])
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))

    banco.inicializar_banco()

    with banco.get_connection() as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('12a', 'sala-9')")


def test_migracao_com_duplicata_NAO_apaga_turma_e_nao_estoura(monkeypatch, tmp_path):
    """O caso perigoso: banco que ja tem duas turmas de mesmo nome.

    A migracao NAO pode apagar nenhuma das duas — uma delas pode ter aula,
    sessao e chamada penduradas, e escolher qual sobrevive e' decisao do
    professor, nunca de uma migracao que roda sozinha no boot. Tambem nao pode
    estourar: inicializar_banco roda no main.py e em toda funcao de gestao, e
    uma excecao aqui trava o sistema inteiro de iniciar.

    O comportamento certo e' seguir sem criar o indice, deixando o banco
    exatamente como estava.
    """
    caminho = tmp_path / "com_duplicata.db"
    _montar_turmas_sem_unique(
        caminho,
        [(1, "Turma 8A", "sala_8A"), (2, "Turma 8A", "sala-1"), (3, "12A", "sala-3")],
    )
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))

    banco.inicializar_banco()

    with banco.get_connection() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM turmas ORDER BY id")]
        assert ids == [1, 2, 3], "a migracao apagou uma turma do professor"


def test_migracao_do_unique_e_idempotente(monkeypatch, tmp_path):
    """Segunda chamada nao pode estourar 'index already exists'."""
    caminho = tmp_path / "sem_unique.db"
    _montar_turmas_sem_unique(caminho, [(1, "12A", "sala-1")])
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))

    banco.inicializar_banco()
    banco.inicializar_banco()

    with banco.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM turmas").fetchone()["n"] == 1


def test_banco_novo_ja_nasce_com_o_unique(monkeypatch, tmp_path):
    """Banco criado do zero pelo SCHEMA, sem passar por migracao nenhuma."""
    monkeypatch.setattr(banco, "DB_PATH", str(tmp_path / "novo.db"))

    banco.inicializar_banco()

    with banco.get_connection() as conn:
        conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('8A', 'sala-1')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('8A', 'sala-2')")


# --- Banco antigo SEM inicializar_banco() previo -----------------------------
#
# Estes testes nao usam a fixture banco_temporario de proposito. A fixture chama
# inicializar_banco() ela mesma, e e' exatamente isso que escondeu o defeito
# abaixo: a suite inteira passava verde (1241 testes) enquanto a API real
# devolvia 500 no primeiro GET /lembretes, com "no such table: lembretes".
#
# Causa: a API NAO roda migracao ao subir. Quem migra sao as funcoes de gestao,
# que chamam inicializar_banco() antes de tocar o banco — turmas, aulas, alunos e
# materias sempre fizeram isso; lembretes.py e planos.py nasceram sem, em
# 13/08/2026. Testar contra um banco JA migrado nunca pegaria isso.


def _banco_sem_as_tabelas_novas(tmp_path, monkeypatch):
    """Banco com o schema de ANTES de plano/anexo/lembretes existirem.

    Nao chama inicializar_banco(): o ponto do teste e' que a propria funcao de
    gestao tem que migrar o banco quando for usada.
    """
    caminho = tmp_path / "cupcam_antigo.db"
    conn = sqlite3.connect(caminho)
    conn.executescript(
        """
        CREATE TABLE turmas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            sala_id TEXT NOT NULL
        );
        CREATE TABLE materias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            cor TEXT
        );
        CREATE TABLE aulas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            turma_id INTEGER NOT NULL REFERENCES turmas(id),
            dia_semana INTEGER NOT NULL,
            hora_inicio TEXT NOT NULL,
            hora_fim TEXT NOT NULL,
            materia_id INTEGER REFERENCES materias(id)
        );
        """
    )
    conn.execute("INSERT INTO turmas (id, nome, sala_id) VALUES (1, '32TB', 'sala_32A')")
    conn.execute(
        "INSERT INTO aulas (id, turma_id, dia_semana, hora_inicio, hora_fim) "
        "VALUES (1, 1, 3, '09:00', '09:45')"
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(banco, "DB_PATH", str(caminho))
    return caminho


def test_listar_lembretes_migra_banco_antigo(tmp_path, monkeypatch):
    """A leitura tambem precisa migrar — e' a PRIMEIRA coisa que a tela chama.

    Sem inicializar_banco() em listar(), este teste morre com
    sqlite3.OperationalError: no such table: lembretes — o 500 real de 13/08.
    """
    from cupcam.gestao import lembretes

    _banco_sem_as_tabelas_novas(tmp_path, monkeypatch)

    assert lembretes.listar() == []


def test_criar_lembrete_migra_banco_antigo(tmp_path, monkeypatch):
    from cupcam.gestao import lembretes

    _banco_sem_as_tabelas_novas(tmp_path, monkeypatch)

    lembrete_id = lembretes.criar("Levar as provas", data="2026-08-20")

    assert lembrete_id is not None
    assert lembretes.listar()[0]["texto"] == "Levar as provas"


def test_definir_plano_migra_banco_antigo(tmp_path, monkeypatch):
    """A coluna `plano` nao existe no banco antigo: sem migracao, o UPDATE
    quebraria com "no such column: plano"."""
    from cupcam.gestao import planos

    _banco_sem_as_tabelas_novas(tmp_path, monkeypatch)

    planos.definir_plano(1, "Comecar pelo experimento")

    with banco.get_connection() as conn:
        linha = conn.execute("SELECT plano FROM aulas WHERE id = 1").fetchone()
    assert linha["plano"] == "Comecar pelo experimento"


def test_salvar_anexo_migra_banco_antigo(tmp_path, monkeypatch):
    """A tabela aula_anexos inteira nao existe no banco antigo."""
    from cupcam.gestao import planos

    _banco_sem_as_tabelas_novas(tmp_path, monkeypatch)

    planos.salvar_anexo(1, "ciclo-agua.pdf", "application/pdf", b"conteudo do pdf")

    anexo = planos.buscar_anexo(1)
    assert anexo["nome"] == "ciclo-agua.pdf"
    assert anexo["tamanho"] == len(b"conteudo do pdf")


def test_buscar_anexo_em_banco_antigo_devolve_none(tmp_path, monkeypatch):
    """Leitura em banco sem a tabela nao pode explodir: e' "nao ha anexo", nao erro."""
    from cupcam.gestao import planos

    _banco_sem_as_tabelas_novas(tmp_path, monkeypatch)

    assert planos.buscar_anexo(1) is None
