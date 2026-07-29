"""Backup consistente com o banco EM USO.

O que motivou: copiar cupcam.db no braco (`copy`, arrastar no Explorer) enquanto
a aplicacao roda produz um arquivo quebrado, porque em modo WAL os dados
recem-commitados ainda vivem no cupcam.db-wal. Copiar so' o .db deixa esses dados
pra tras; copiar o -wal de outro instante mistura estados. Foi assim que o banco
de 27/07/2026 acabou malformado.

sqlite3.Connection.backup() nao tem esse problema: ele le pelo proprio SQLite,
com as travas certas, e entrega um arquivo integro mesmo com escrita acontecendo.
"""

import sqlite3

import pytest

import cupcam.persistencia.banco as banco
from tools.backup_banco import fazer_backup


def _contar_turmas(caminho):
    conn = sqlite3.connect(caminho)
    try:
        return conn.execute("SELECT COUNT(*) FROM turmas").fetchone()[0]
    finally:
        conn.close()


def test_backup_gera_arquivo_integro(banco_temporario, tmp_path):
    with banco.get_connection() as conn:
        conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('3B', 'sala_3B')")

    destino = tmp_path / "backup.db"
    fazer_backup(str(banco_temporario), str(destino))

    conn = sqlite3.connect(destino)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()


def test_backup_leva_dados_que_ainda_estao_no_wal(banco_temporario, tmp_path):
    """O caso que a copia manual erra: conexao ABERTA, commit feito, -wal ainda
    nao integrado ao .db. Uma copia do .db sozinho perderia estas turmas."""
    conn = sqlite3.connect(str(banco_temporario))
    conn.execute("PRAGMA journal_mode = WAL")
    for numero in range(20):
        conn.execute("INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", (f"T{numero}", "sala_X"))
    conn.commit()  # commitado, mas ainda no -wal

    destino = tmp_path / "backup.db"
    try:
        fazer_backup(str(banco_temporario), str(destino))
    finally:
        conn.close()

    assert _contar_turmas(destino) == 20


def test_backup_nao_sobrescreve_destino_existente(banco_temporario, tmp_path):
    """Backup que apaga backup anterior em silencio destroi o historico — e' o
    tipo de perda que so' se descobre quando ja precisava do arquivo."""
    destino = tmp_path / "backup.db"
    destino.write_text("conteudo anterior", encoding="utf-8")

    with pytest.raises(FileExistsError):
        fazer_backup(str(banco_temporario), str(destino))

    assert destino.read_text(encoding="utf-8") == "conteudo anterior"


def test_backup_recusa_origem_inexistente(tmp_path):
    with pytest.raises(FileNotFoundError):
        fazer_backup(str(tmp_path / "nao_existe.db"), str(tmp_path / "saida.db"))
