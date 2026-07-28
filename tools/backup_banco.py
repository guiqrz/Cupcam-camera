"""Copia segura do cupcam.db, inclusive com a camera e a API rodando.

Por que existe: o banco roda em modo WAL, entao os dados recem-gravados ficam no
cupcam.db-wal ate um checkpoint integra-los ao .db. Copiar o cupcam.db no braco
(`copy`, Ctrl+C/Ctrl+V no Explorer) deixa esse -wal pra tras e produz um arquivo
sem os dados recentes — ou, se o -wal for copiado de outro instante, um arquivo
inconsistente. Foi assim que o banco de 27/07/2026 acabou malformado, com a
tabela `insights` ilegivel e turmas sumindo entre duas leituras.

sqlite3.Connection.backup() faz a copia pelo proprio SQLite, respeitando as
travas e incluindo o que ainda esta no -wal. O resultado sai integro mesmo com
escrita acontecendo no meio.

Uso (de qualquer diretorio):

    py tools/backup_banco.py                      # cupcam.db.backup-AAAAMMDD-HHMMSS
    py tools/backup_banco.py caminho/destino.db   # destino escolhido a mao

Nunca sobrescreve um arquivo existente: backup que apaga backup nao e' backup.
"""

import datetime
import os
import sqlite3
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORIGEM_PADRAO = os.path.join(RAIZ, "cupcam.db")


def fazer_backup(origem, destino):
    """Grava em `destino` uma copia integra de `origem`. Devolve o caminho.

    Levanta FileNotFoundError se a origem nao existe e FileExistsError se o
    destino ja existe — nos dois casos antes de tocar em qualquer arquivo.
    """
    if not os.path.exists(origem):
        raise FileNotFoundError(f"banco de origem nao encontrado: {origem}")
    if os.path.exists(destino):
        raise FileExistsError(f"destino ja existe, nao vou sobrescrever: {destino}")

    # Origem em somente-leitura: um backup jamais pode alterar o banco de producao.
    conexao_origem = sqlite3.connect(f"file:{origem}?mode=ro", uri=True)
    conexao_destino = sqlite3.connect(destino)
    try:
        conexao_origem.backup(conexao_destino)
        integridade = conexao_destino.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conexao_origem.close()
        conexao_destino.close()

    if integridade != "ok":
        # Copia ruim e' pior que copia nenhuma: some com ela pra ninguem confiar.
        os.remove(destino)
        raise sqlite3.DatabaseError(f"a copia nao passou no integrity_check: {integridade}")

    return destino


def _destino_com_data():
    marca = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    return os.path.join(RAIZ, f"cupcam.db.backup-{marca}")


def main():
    destino = sys.argv[1] if len(sys.argv) > 1 else _destino_com_data()
    try:
        caminho = fazer_backup(ORIGEM_PADRAO, destino)
    except (FileNotFoundError, FileExistsError, sqlite3.DatabaseError) as erro:
        sys.exit(f"ERRO: {erro}")

    tamanho = os.path.getsize(caminho)
    print(f"Backup integro: {caminho} ({tamanho:,} bytes)".replace(",", "."))


if __name__ == "__main__":
    main()
