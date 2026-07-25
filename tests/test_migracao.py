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


def test_banco_novo_ja_nasce_no_schema_novo(banco_temporario):
    with banco.get_connection() as conn:
        colunas_turmas = {r["name"] for r in conn.execute("PRAGMA table_info(turmas)")}
        assert colunas_turmas == {"id", "nome", "sala_id"}
        tabelas = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"materias", "aulas"} <= tabelas
        colunas_sessoes = {r["name"] for r in conn.execute("PRAGMA table_info(sessoes)")}
        assert "aula_id" in colunas_sessoes
