"""Conversa com o Turso em lote: escritas numa fila so', leituras numa viagem so'.

POR QUE (medido contra o Turso real): cada ida custa ~1,1s, independente do
volume (21/08/2026). Vale pra leitura tambem: 15 SELECTs um a um = ~16s; os
mesmos 15 num batch = 1,3-2,0s (27/09/2026).

Contra sqlite3 comum (os testes que injetam conexao) nao ha' o que agrupar:
tudo roda direto, que la' e' local e instantaneo.
"""

from cupcam.persistencia.sincronizacao.erros import ErroDeSincronizacao
from cupcam.persistencia.sincronizacao.tabelas import recusar_tabela_so_da_nuvem

# Linhas por statement (`VALUES (?,?),(?,?),...`). Medido 21/08/2026: 200
# INSERTs separados = 4,9s; 1 INSERT com as mesmas 200 linhas = 1,5s. 200 e' o
# meio termo entre ganho e corpo HTTP gigante (lousas guardam frame em BLOB).
LINHAS_POR_LOTE = 200

# Teto de comandos por viagem: um ciclo comum cabe numa so', e um lote de
# lousas nao vira request de dezenas de MB que estoura timeout.
PASSOS_POR_VIAGEM = 1000


def conferir_resultados(resultados):
    """Levanta se algum passo do batch falhou.

    O protocolo devolve o erro DENTRO do resultado em vez de levantar. Sem esta
    checagem, uma falha de insercao viraria sincronizacao "bem-sucedida" com
    dado faltando na nuvem — o pior tipo de falha, a silenciosa.
    """
    for resultado in resultados:
        if resultado.get("type") == "error":
            raise ErroDeSincronizacao(str(resultado.get("error")))
        resposta = resultado.get("response") or {}
        resultado_do_batch = resposta.get("result") or {}
        for passo in resultado_do_batch.get("step_errors") or []:
            if passo:
                raise ErroDeSincronizacao(str(passo))


class Acumulador:
    """Junta os comandos de uma sincronizacao e os manda numa viagem de rede so'.

    POR QUE (medido em 21/08/2026 contra o Turso real): cada ida ao Turso custa
    ~1,1s, independente do que carrega — `alunos`, com 7 linhas, levou 1,2s, o
    mesmo que um lote de 200. Com ~63 viagens, o ciclo levava 94,7s. O custo
    e' por VIAGEM, nao por volume, entao o que adianta e' agrupar.

    O acumulador atravessa a sincronizacao inteira: DELETEs da limpeza, INSERTs
    de todas as tabelas e a gravacao das marcas entram na mesma fila, na ordem
    em que foram pedidos — e a ordem importa, porque as chaves estrangeiras
    exigem PAI antes de FILHO, e a limpeza inteira antes de qualquer insert.

    Contra sqlite3 comum (os testes que injetam conexao) nao ha' o que agrupar:
    o comando roda direto, que la' e' local e instantaneo.
    """

    def __init__(self, conn_nuvem):
        self._conn = conn_nuvem
        self._sessao = getattr(conn_nuvem, "_session", None)
        self._passos = []

    @property
    def agrupa(self):
        """Da' pra agrupar? Falso contra sqlite3 puro (os testes)."""
        return self._sessao is not None

    def adicionar(self, sql, argumentos=()):
        """Enfileira um comando (ou executa direto, se nao da' pra agrupar)."""
        if not self.agrupa:
            self._conn.execute(sql, argumentos)
            return

        from turso_serverless.protocol import build_batch_step

        # Os valores vao como ARGUMENTOS LIGADOS, nunca concatenados no SQL: o
        # cliente nao expoe funcao de escape, e montar a query com o valor
        # dentro seria injecao de SQL na certa (basta um nome de turma com
        # aspas).
        self._passos.append(
            build_batch_step(sql, args=list(argumentos), want_rows=False)
        )
        # Teto por viagem: `lousas` guarda o frame da aula em BLOB, e um corpo
        # HTTP gigante estoura timeout — perdendo a viagem INTEIRA, que agora
        # carrega bem mais que antes. O teto mantem o ganho (o caso comum cabe
        # numa viagem so') sem apostar tudo num request unico e enorme.
        if len(self._passos) >= PASSOS_POR_VIAGEM:
            self.enviar()

    def enviar(self):
        """Manda tudo o que esta na fila. Idempotente: fila vazia nao viaja."""
        if not self._passos:
            return

        passos, self._passos = self._passos, []
        # "batch" e' o tipo de request do Hrana v3 que carrega varios steps de
        # uma vez; e' o mesmo que o cliente usa por baixo do execute_stmt, so'
        # que aqui com a sincronizacao inteira em vez de um statement.
        resultados = self._sessao.execute_pipeline(
            [{"type": "batch", "batch": {"steps": passos}}]
        )
        conferir_resultados(resultados)


def ler_em_lote(conn, consultas):
    """Roda varios SELECT e devolve [(colunas, linhas)], na ordem pedida.

    `consultas` e' uma lista de (sql, argumentos). Contra o Turso vai tudo numa
    viagem so' (batch do Hrana v3, o mesmo que o Acumulador usa pra escrever).
    Contra sqlite3 roda uma a uma.
    """
    sessao = getattr(conn, "_session", None)
    if sessao is None:
        saida = []
        for sql, argumentos in consultas:
            cursor = conn.execute(sql, tuple(argumentos))
            colunas = [descricao[0] for descricao in cursor.description]
            saida.append((colunas, [tuple(linha) for linha in cursor.fetchall()]))
        return saida

    from turso_serverless.protocol import build_batch_step, decode_value

    passos = [
        build_batch_step(sql, args=list(argumentos), want_rows=True)
        for sql, argumentos in consultas
    ]
    respostas = sessao.execute_pipeline([{"type": "batch", "batch": {"steps": passos}}])
    conferir_resultados(respostas)
    saida = []
    for resultado in respostas[0]["response"]["result"]["step_results"]:
        colunas = [coluna["name"] for coluna in resultado["cols"]]
        linhas = [tuple(decode_value(valor) for valor in linha) for linha in resultado["rows"]]
        saida.append((colunas, linhas))
    return saida


def enfileirar_upsert(
    acumulador, tabela, colunas, linhas, chave, atualizar=None, so_se=None, expressoes=None
):
    """Enfileira `INSERT ... ON CONFLICT(chave) DO UPDATE`, varias linhas por statement.

    Upsert, e nao INSERT OR REPLACE: REPLACE apaga a linha antes de reinserir,
    o que zera colunas que o site mudou e que o notebook nao conhece.

    `atualizar`: colunas trocadas no conflito (padrao: todas menos a chave).
    Vazio = DO NOTHING. `so_se`: condicao do DO UPDATE, ex.
    "conteudos_aula.editado_em IS NULL". `expressoes`: {coluna: SQL} que
    troca o `excluded."coluna"` padrao daquela coluna, ex. COALESCE pra um NULL
    que chega nao apagar o valor que ja' esta la'. Devolve quantas linhas enfileirou.
    """
    recusar_tabela_so_da_nuvem(tabela)
    if not linhas:
        return 0

    atualizadas = [c for c in (colunas if atualizar is None else atualizar) if c not in chave]
    nomes = ", ".join('"{}"'.format(c) for c in colunas)
    marcadores = "({})".format(", ".join("?" for _ in colunas))
    conflito = ", ".join('"{}"'.format(c) for c in chave)
    expressoes = expressoes or {}
    if atualizadas:
        acao = "DO UPDATE SET " + ", ".join(
            '"{}" = {}'.format(c, expressoes.get(c, 'excluded."{}"'.format(c)))
            for c in atualizadas
        )
        if so_se:
            acao += " WHERE " + so_se
    else:
        acao = "DO NOTHING"

    for inicio in range(0, len(linhas), LINHAS_POR_LOTE):
        lote = linhas[inicio : inicio + LINHAS_POR_LOTE]
        sql = 'INSERT INTO "{}" ({}) VALUES {} ON CONFLICT({}) {}'.format(
            tabela, nomes, ", ".join(marcadores for _ in lote), conflito, acao
        )
        acumulador.adicionar(sql, [valor for linha in lote for valor in tuple(linha)])
    return len(linhas)
