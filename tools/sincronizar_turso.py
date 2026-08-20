"""Sobe o banco local pro Turso na mao. Use quando quiser forcar, ou na 1a vez.

    py -m tools.sincronizar_turso            sobe o banco
    py -m tools.sincronizar_turso --criar    cria o schema na nuvem antes (1a vez)
    py -m tools.sincronizar_turso --conferir so' mostra o que ha' dos dois lados

No dia a dia isto roda sozinho, ao fim de cada aula (cupcam/main.py) e ao fim
da transcricao (cupcam/audio/pos_sessao.py). Este script existe pra primeira
carga, pra depurar, e pra quando o notebook ficou offline e voce quer subir
agora em vez de esperar a proxima aula.

Precisa das duas variaveis no ambiente:

    CUPCAM_TURSO_URL     libsql://<seu-banco>.turso.io
    CUPCAM_TURSO_TOKEN   o token de autenticacao
"""

import sys

from cupcam.persistencia.banco import TURSO_URL, usando_turso
from cupcam.persistencia.sincronizacao import (
    ORDEM_DAS_TABELAS,
    ErroDeSincronizacao,
    preparar_banco_na_nuvem,
    sincronizar,
)


def _exigir_configuracao():
    if usando_turso():
        return
    print()
    print("CUPCAM_TURSO_URL nao esta definida no ambiente.")
    print()
    print("No PowerShell, antes de rodar:")
    print('  $env:CUPCAM_TURSO_URL   = "libsql://SEU-BANCO.turso.io"')
    print('  $env:CUPCAM_TURSO_TOKEN = "SEU-TOKEN"')
    print()
    raise SystemExit(2)


def _conferir():
    """Mostra as contagens dos dois lados, tabela a tabela.

    Serve pra responder "subiu mesmo?" sem abrir o painel do Turso — e pra
    flagrar divergencia depois de uma sincronizacao que falhou pela metade.
    """
    import sqlite3

    import turso_serverless

    from cupcam.config import DB_PATH
    from cupcam.persistencia.banco import TURSO_TOKEN

    local = sqlite3.connect("file:{}?mode=ro".format(DB_PATH), uri=True)
    nuvem = turso_serverless.connect(TURSO_URL, auth_token=TURSO_TOKEN or None)
    try:
        print()
        print("  {:<24} {:>8} {:>8}".format("tabela", "local", "nuvem"))
        print("  " + "-" * 42)
        divergentes = 0
        for tabela in ORDEM_DAS_TABELAS:
            try:
                aqui = local.execute('SELECT COUNT(*) FROM "{}"'.format(tabela)).fetchone()[0]
            except sqlite3.OperationalError:
                continue  # tabela ainda nao migrada neste banco
            try:
                la = nuvem.execute('SELECT COUNT(*) FROM "{}"'.format(tabela)).fetchone()[0]
            except Exception:
                la = "-"
            marca = "" if aqui == la else "   <- DIFERENTE"
            if marca:
                divergentes += 1
            print("  {:<24} {:>8} {:>8}{}".format(tabela, aqui, la, marca))
        print()
        if divergentes:
            print("  {} tabela(s) fora de sincronia. Rode sem --conferir pra subir.".format(divergentes))
        else:
            print("  Os dois lados batem.")
    finally:
        local.close()
        nuvem.close()


def main(argumentos):
    _exigir_configuracao()

    if "--conferir" in argumentos:
        _conferir()
        return 0

    if "--criar" in argumentos:
        print("Criando o schema no Turso...")
        preparar_banco_na_nuvem()
        print("Schema criado.")

    print("Subindo o banco local para {}...".format(TURSO_URL))
    try:
        enviadas = sincronizar()
    except ErroDeSincronizacao as erro:
        print()
        print("FALHOU: {}".format(erro))
        print()
        print("Se a mensagem fala em tabela inexistente, rode antes:")
        print("  py -m tools.sincronizar_turso --criar")
        return 1

    print()
    for tabela, quantidade in enviadas.items():
        if quantidade:
            print("  {:<24} {:>6} linhas".format(tabela, quantidade))
    print()
    print("Pronto: {} linhas no total.".format(sum(enviadas.values())))
    print("O site ja' pode ler isto com o notebook desligado.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
