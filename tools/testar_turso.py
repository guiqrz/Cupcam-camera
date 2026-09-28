"""Confere que a conexao com o Turso funciona, ANTES de subir o banco inteiro.

    py -m tools.testar_turso

Roda quatro checagens rapidas numa tabela descartavel: conecta, le coluna por
nome, insere um lote pelo caminho rapido e mede quanto tempo levou. Se algo
estiver errado, aparece aqui em segundos — em vez de depois de dez minutos
travado no meio de uma carga.

A tabela de teste e' criada e apagada pelo proprio script; nada do banco real e'
tocado.
"""

import time

from cupcam.persistencia.banco import TURSO_TOKEN, TURSO_URL, usando_turso
from cupcam.persistencia.sincronizacao.acumulador import Acumulador

TABELA = "_cupcam_teste_de_conexao"
LINHAS_DE_TESTE = 200


def main():
    if not usando_turso():
        print()
        print("CUPCAM_TURSO_URL nao esta definida no ambiente.")
        print()
        print("No PowerShell:")
        print('  $env:CUPCAM_TURSO_URL   = "libsql://SEU-BANCO.turso.io"')
        print('  $env:CUPCAM_TURSO_TOKEN = "SEU-TOKEN"')
        return 2

    import turso_serverless

    print()
    print("1/4  Conectando em {}...".format(TURSO_URL))
    inicio = time.time()
    conn = turso_serverless.connect(TURSO_URL, auth_token=TURSO_TOKEN or None)
    conn.row_factory = turso_serverless.Row
    print("     ok ({:.1f}s)".format(time.time() - inicio))

    try:
        conn.execute('DROP TABLE IF EXISTS "{}"'.format(TABELA))
        conn.execute(
            'CREATE TABLE "{}" (id INTEGER PRIMARY KEY, nome TEXT)'.format(TABELA)
        )

        print()
        print("2/4  Lendo coluna por NOME (row_factory)...")
        conn.execute('INSERT INTO "{}" (id, nome) VALUES (1, ?)'.format(TABELA), ("ana",))
        linha = conn.execute('SELECT id, nome FROM "{}"'.format(TABELA)).fetchone()
        try:
            valor = linha["nome"]
        except TypeError:
            print("     FALHOU: a conexao devolve tupla, nao Row.")
            print("     O acesso por nome quebra o projeto inteiro na nuvem.")
            return 1
        print("     ok (leu nome = {!r})".format(valor))

        print()
        print("3/4  Inserindo {} linhas em UMA viagem de rede...".format(LINHAS_DE_TESTE))
        lote = [(i, "linha {}".format(i)) for i in range(2, LINHAS_DE_TESTE + 2)]
        inicio = time.time()
        acumulador = Acumulador(conn)
        for linha in lote:
            acumulador.adicionar(
                'INSERT INTO "{}" (id, nome) VALUES (?, ?)'.format(TABELA), linha
            )
        acumulador.enviar()
        conn.commit()
        demorou = time.time() - inicio
        total = conn.execute('SELECT COUNT(*) FROM "{}"'.format(TABELA)).fetchone()[0]
        print("     ok: {} linhas em {:.1f}s".format(total, demorou))

        print()
        print("4/4  Estimando a carga completa (4.073 linhas)...")
        # Regra de tres sobre o que acabou de ser medido, nao chute.
        estimativa = demorou * (4073 / LINHAS_DE_TESTE)
        print("     ~{:.0f} segundos".format(estimativa))
        print()
        if estimativa > 120:
            print("     LENTO. Se passar de 2 minutos, o lote nao esta indo junto —")
            print("     me avise antes de rodar a carga completa.")
        else:
            print("     Tudo certo. Pode rodar:")
            print("       py -m tools.sincronizar_turso --criar")
    finally:
        try:
            conn.execute('DROP TABLE IF EXISTS "{}"'.format(TABELA))
            conn.commit()
        except Exception:
            pass
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
