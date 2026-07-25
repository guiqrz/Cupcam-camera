import sqlite3

import pytest

import cupcam.persistencia.banco as banco


def _montar_schema_antigo(caminho):
    """Cria um banco no schema PRE-migracao: turmas carregam horario, sessoes
    nao tem aula_id, e nao existem as tabelas materias/aulas. E' o estado real
    do cupcam.db do usuario antes desta feature."""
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
        "VALUES (1, '32TB', 'sala_32A', 3, '09:00', '09:45')"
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

    conexoes_criadas = []
    get_connection_original = banco.get_connection

    class ConexaoQueFalhaNoDrop:
        """Proxy fino da conexao real que estoura no 'DROP TABLE turmas'.

        Precisa ser um proxy porque sqlite3.Connection.execute e' somente-leitura
        (nao da' pra monkeypatchar o metodo direto no objeto). Tudo que nao for
        'execute' cai no __getattr__ e vai pra conexao real; o 'with' tambem, pra
        o 'with get_connection()' de inicializar_banco continuar funcionando igual.
        """

        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *args, **kwargs):
            if sql.strip().startswith("DROP TABLE turmas"):
                raise sqlite3.OperationalError("falha injetada no meio da migracao")
            return self._conn.execute(sql, *args, **kwargs)

        def __getattr__(self, nome):
            return getattr(self._conn, nome)

        def __enter__(self):
            self._conn.__enter__()
            return self

        def __exit__(self, *excecao):
            return self._conn.__exit__(*excecao)

    def get_connection_que_falha():
        conn = ConexaoQueFalhaNoDrop(get_connection_original())
        conexoes_criadas.append(conn)
        return conn

    monkeypatch.setattr(banco, "get_connection", get_connection_que_falha)
    with pytest.raises(sqlite3.OperationalError, match="falha injetada"):
        banco.inicializar_banco()

    # (1) FK religada na conexao da tentativa que falhou
    conn_que_falhou = conexoes_criadas[0]
    assert conn_que_falhou.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn_que_falhou.close()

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
