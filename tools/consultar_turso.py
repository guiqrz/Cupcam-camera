"""Roda uma consulta SQL no banco da NUVEM, sem passar pelo arquivo local.

    py -m tools.consultar_turso                      resumo do que ha' na nuvem
    py -m tools.consultar_turso "SELECT ..."         a consulta que voce quiser

Existe pra responder "o dado esta mesmo na internet?" sem depender do painel do
Turso, que muda de layout. Tudo que sai daqui veio pela rede — se aparece, esta
na nuvem.

⚠️ Somente leitura. Comando que modifica dado e' recusado: o unico caminho que
pode escrever na nuvem e' a sincronizacao, e uma escrita solta aqui seria
apagada por ela na proxima aula, o que confundiria mais do que ajudaria.
"""

import sys

from cupcam.persistencia.banco import TURSO_TOKEN, TURSO_URL, usando_turso

# Consulta padrao: uma visao geral que prova que o dado real esta la'.
RESUMO = [
    ("Turmas cadastradas", "SELECT COUNT(*) FROM turmas"),
    ("Alunos cadastrados", "SELECT COUNT(*) FROM alunos"),
    ("Aulas ja' gravadas", "SELECT COUNT(*) FROM sessoes"),
    ("Leituras de engajamento", "SELECT COUNT(*) FROM engajamento"),
    ("Presencas registradas", "SELECT COUNT(*) FROM chamada"),
    ("Transcricoes guardadas", "SELECT COUNT(*) FROM transcricoes"),
]

# Prefixos que so' aparecem em comando de escrita. Comparados no inicio da
# consulta ja' normalizada, entao "SELECT ... update ..." num texto nao dispara.
ESCRITA = ("insert", "update", "delete", "drop", "create", "alter", "replace")


def _e_leitura(consulta):
    primeira_palavra = consulta.strip().lstrip("(").split(None, 1)[0].lower()
    return primeira_palavra not in ESCRITA


def _conectar():
    import turso_serverless

    conn = turso_serverless.connect(TURSO_URL, auth_token=TURSO_TOKEN or None)
    conn.row_factory = turso_serverless.Row
    return conn


def _mostrar_resumo(conn):
    print()
    print("  O QUE ESTA NA NUVEM AGORA")
    print("  " + "-" * 42)
    for rotulo, consulta in RESUMO:
        try:
            valor = conn.execute(consulta).fetchone()[0]
        except Exception as erro:
            valor = "erro: {}".format(erro)
        print("  {:<26} {:>10}".format(rotulo, valor))
    print()
    print("  Tudo isso foi lido pela internet, do banco na nuvem.")
    print("  O arquivo do notebook nao foi aberto nenhuma vez.")


def _mostrar_consulta(conn, consulta):
    cursor = conn.execute(consulta)
    linhas = cursor.fetchall()
    if not linhas:
        print()
        print("  (nenhuma linha)")
        return

    colunas = [descricao[0] for descricao in cursor.description]
    larguras = [
        max(len(str(coluna)), *(len(str(linha[indice])) for linha in linhas))
        for indice, coluna in enumerate(colunas)
    ]

    print()
    print("  " + "  ".join(str(c).ljust(l) for c, l in zip(colunas, larguras)))
    print("  " + "  ".join("-" * l for l in larguras))
    for linha in linhas:
        print("  " + "  ".join(str(linha[i]).ljust(l) for i, l in enumerate(larguras)))
    print()
    print("  {} linha(s).".format(len(linhas)))


def main(argumentos):
    if not usando_turso():
        print()
        print("CUPCAM_TURSO_URL nao esta definida nesta janela do terminal.")
        print()
        print("No PowerShell:")
        print('  $env:CUPCAM_TURSO_URL   = "libsql://SEU-BANCO.turso.io"')
        print('  $env:CUPCAM_TURSO_TOKEN = "SEU-TOKEN"')
        return 2

    consulta = " ".join(argumentos).strip()
    if consulta and not _e_leitura(consulta):
        print()
        print("Recusado: esta ferramenta e' somente leitura.")
        print("Quem escreve na nuvem e' a sincronizacao — o que voce gravasse")
        print("aqui seria apagado por ela na proxima aula.")
        return 2

    conn = _conectar()
    try:
        if consulta:
            _mostrar_consulta(conn, consulta)
        else:
            _mostrar_resumo(conn)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
