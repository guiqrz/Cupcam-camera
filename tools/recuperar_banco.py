"""
Reconstroi cupcam.db preservando as tabelas sas do banco atual e trazendo a
tabela `insights` (a unica corrompida) de um backup integro.

Nao escreve em cupcam.db: monta um arquivo novo ao lado. A troca e' um passo
manual depois, com o resultado ja verificado.

Uso (de qualquer diretorio, com a API DESLIGADA):

    py tools/recuperar_banco.py

Origem alternativa via ambiente, quando o banco vivo ja estiver perdido:

    CUPCAM_ORIGEM=cupcam.db.corrompido-AAAAMMDD-HHMMSS py tools/recuperar_banco.py

Usado pra valer em 27/07/2026: cupcam.db estava malformado na tabela `insights`
e perdia turmas entre leituras, com a camera e a API escrevendo no mesmo arquivo.
"""

import os
import sqlite3
import sys

# Os bancos ficam na raiz do projeto, um nivel acima de tools/. Resolver o
# caminho a partir deste arquivo deixa o script rodar de qualquer diretorio.
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def caminho(nome):
    """Caminho absoluto de um arquivo na raiz do projeto."""
    return os.path.join(RAIZ, nome)


# A copia congelada, nao o cupcam.db vivo: o arquivo em uso esta perdendo dados
# enquanto a API roda (a turma 11 desapareceu entre duas leituras), entao a
# fonte precisa ser um retrato que nao muda no meio da operacao.
ATUAL = caminho(os.environ.get("CUPCAM_ORIGEM", "cupcam.db"))
BACKUP = caminho("cupcam.db.bak-cor")
SAIDA = caminho("cupcam.db.recuperado")

# Tudo menos `insights`, que vem do backup. `sqlite_sequence` e' gerenciada pelo
# proprio SQLite (AUTOINCREMENT) e nao pode ser criada na mao.
TABELAS_DO_ATUAL = [
    "turmas",
    "materias",
    "alunos",
    "aulas",
    "sessoes",
    "chamada",
    "engajamento",
    "faces_cadastradas",
]


def schema_de(conn, tabela):
    """DDL de uma tabela, ou None se ela nao existir."""
    linha = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (tabela,)
    ).fetchone()
    return linha[0] if linha else None


def copiar_tabela(origem, destino, tabela):
    """Recria `tabela` em `destino` e copia as linhas. Devolve quantas foram."""
    ddl = schema_de(origem, tabela)
    if ddl is None:
        print(f"  {tabela:20s} ausente na origem — pulada")
        return 0

    destino.execute(ddl)

    colunas = [c[1] for c in origem.execute(f"PRAGMA table_info({tabela})")]
    lista = ", ".join(f'"{c}"' for c in colunas)
    marcadores = ", ".join("?" for _ in colunas)

    linhas = origem.execute(f"SELECT {lista} FROM {tabela}").fetchall()
    if linhas:
        destino.executemany(
            f"INSERT INTO {tabela} ({lista}) VALUES ({marcadores})", linhas
        )

    print(f"  {tabela:20s} {len(linhas):5d} linhas")
    return len(linhas)


def main():
    for arquivo in (ATUAL, BACKUP):
        if not os.path.exists(arquivo):
            sys.exit(f"ERRO: {arquivo} nao encontrado.")

    if os.path.exists(SAIDA):
        os.remove(SAIDA)

    # Somente leitura nas duas origens: nada pode piorar o banco corrompido.
    atual = sqlite3.connect(f"file:{ATUAL}?mode=ro", uri=True)
    backup = sqlite3.connect(f"file:{BACKUP}?mode=ro", uri=True)
    novo = sqlite3.connect(SAIDA)

    try:
        print(f"Tabelas vindas de {ATUAL} (dados de hoje):")
        total = 0
        for tabela in TABELAS_DO_ATUAL:
            total += copiar_tabela(atual, novo, tabela)

        print(f"\nTabela insights, vinda de {BACKUP} (a corrompida no atual):")
        total += copiar_tabela(backup, novo, "insights")

        # Indices, triggers e views declarados no banco atual.
        extras = 0
        for (ddl,) in atual.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type IN ('index','trigger','view') AND sql IS NOT NULL"
        ):
            try:
                novo.execute(ddl)
                extras += 1
            except sqlite3.Error as causa:
                # Indice de tabela pulada, ou auto-indice ja criado pelo DDL.
                print(f"  (indice/trigger ignorado: {causa})")

        novo.commit()
        print(f"\n{extras} indices/triggers recriados. {total} linhas no total.")

        integridade = [r[0] for r in novo.execute("PRAGMA integrity_check")]
        chaves = novo.execute("PRAGMA foreign_key_check").fetchall()

        print(f"\nintegrity_check: {integridade}")
        print(f"foreign_key_check: {'ok' if not chaves else chaves[:5]}")

        if integridade != ["ok"]:
            sys.exit("\nFALHOU: o arquivo novo nao passou no integrity_check.")

        print(f"\nPronto: {SAIDA} esta integro. cupcam.db nao foi tocado.")
    finally:
        atual.close()
        backup.close()
        novo.close()


if __name__ == "__main__":
    main()
