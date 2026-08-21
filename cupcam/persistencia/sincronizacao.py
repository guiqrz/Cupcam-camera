"""Sobe o banco local pro Turso, pra o site funcionar sem o notebook ligado.

## Por que existe

A camera grava no arquivo local de proposito: ela escreve engajamento
continuamente durante a aula, e escrever pela rede a cada frame perderia dado
toda vez que o Wi-Fi oscilasse. Mas o site na Vercel le do Turso. Sem alguem
movendo o dado de um lado pro outro, o professor abre o site e nao ve a aula
que acabou de dar.

Este modulo e' esse alguem.

## Por que reenvia TUDO em vez de so' o que mudou

Sincronizacao incremental (mandar so' as linhas novas) e' o desenho certo pra
banco grande, e e' bem mais complexo: exige rastrear o que ja' subiu, tratar
linha editada depois de sincronizada, e resolver conflito.

Medido em 19/08/2026, o banco real tem **4.073 linhas e 0,8 MB**. Reenviar tudo
cabe em ~2.400 aulas por mes na cota gratuita do Turso (10 milhoes de escritas),
contra as ~20 que ele da'. Nesse tamanho, a versao completa e' melhor em tudo o
que importa: nao tem estado pra dessincronizar, e uma sincronizacao que falha e'
consertada pela proxima sozinha, sem intervencao.

Quando o banco crescer a ponto de isso pesar, o que muda e' o miolo de
`sincronizar()` — o resto (quando roda, como falha) continua igual.

## ⚠️ O SENTIDO E' UNICO: local sobrescreve nuvem

Toda sincronizacao APAGA o conteudo das tabelas na nuvem e reescreve com o que
esta no arquivo local. Hoje isso e' seguro porque o site so' LE do Turso.

**Se algum dia o site passar a ESCREVER na nuvem** (uma edicao de turma pela
tela de Administracao, por exemplo), este desenho apaga essa escrita na proxima
sincronizacao. Nessa hora o sincronizador precisa mudar junto — nao e' um
detalhe de implementacao, e' uma decisao de arquitetura.
"""

import sqlite3

from cupcam.config import DB_PATH
from cupcam.persistencia.banco import (
    TURSO_TOKEN,
    TURSO_URL,
    inicializar_banco,
    ha_nuvem,
    usando_turso,
)

# Tabelas na ordem PAI -> FILHO, pra nenhuma linha chegar antes daquela a que ela
# se refere. Calculada a partir dos foreign keys reais do schema, nao escrita a
# mao: `pragma foreign_key_list` de cada tabela, ordenado topologicamente.
#
# Uma tabela nova no schema precisa entrar aqui, senao ela simplesmente nao sobe
# — e o site nao mostra o dado dela. `verificar_cobertura_das_tabelas()` existe
# pra isso virar um erro visivel em vez de um dado faltando em silencio.
ORDEM_DAS_TABELAS = (
    "conversas",
    "engajamento",
    "lembretes",
    "materias",
    "turmas",
    "alunos",
    "aulas",
    "continuidade_cache",
    "conversa_mensagens",
    "aula_anexos",
    "faces_cadastradas",
    "sessoes",
    "chamada",
    "conteudos_aula",
    "insights",
    "lousas",
    "sessao_modos",
    "transcricoes",
    "transcricao_trechos",
)

# Quantas linhas vao por viagem de rede.
#
# ⚠️ NAO use executemany() do cliente aqui. Ele parece um lote mas nao e': por
# dentro faz um laco e dispara UM REQUEST HTTP POR LINHA. Medido em 19/08/2026,
# subir as 4.073 linhas do banco real assim passava de 10 MINUTOS e nao tinha
# terminado — 4.073 viagens de rede, uma por linha.
#
# O caminho certo e' o endpoint /v3/cursor, que aceita varios "steps" na mesma
# viagem. Com 200 linhas por lote, o mesmo banco sobe em ~20 requests.
#
# 200 e' um meio termo deliberado: lote grande demais faz um corpo HTTP enorme
# (as lousas guardam o frame da aula em BLOB) e um timeout perde o lote inteiro.
LINHAS_POR_LOTE = 200


class ErroDeSincronizacao(Exception):
    """Falha ao subir o banco. Quem chama decide se e' fatal (nunca e', na camera)."""


def _tabelas_do_banco_local(conn):
    nomes = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {linha[0] for linha in nomes}


def verificar_cobertura_das_tabelas(conn):
    """Devolve as tabelas que existem no banco e ficaram fora de ORDEM_DAS_TABELAS.

    Uma tabela esquecida aqui nao da erro nenhum: ela so' nunca sobe, e o dado
    dela some do site sem aviso. Melhor descobrir isso num teste.
    """
    return sorted(_tabelas_do_banco_local(conn) - set(ORDEM_DAS_TABELAS))


def _ler_tabela(conn_local, tabela):
    """Colunas e linhas da tabela local. Lista vazia quando a tabela esta vazia."""
    cursor = conn_local.execute('SELECT * FROM "{}"'.format(tabela))
    colunas = [descricao[0] for descricao in cursor.description]
    return colunas, cursor.fetchall()


def _limpar_tabelas(conn_nuvem, tabelas):
    """Esvazia as tabelas na ordem FILHO -> PAI.

    A ordem invertida nao e' detalhe: apagar `turmas` enquanto `alunos` e
    `sessoes` ainda apontam pra ela viola a chave estrangeira e derruba a
    sincronizacao inteira. Filho primeiro, ninguem fica orfao no caminho.

    Limpar TUDO antes de inserir QUALQUER COISA tambem e' proposital. Fazer
    delete-insert tabela a tabela quebraria pelo mesmo motivo: o insert de
    `alunos` chegaria antes do delete de `turmas`.
    """
    for tabela in reversed(tabelas):
        conn_nuvem.execute('DELETE FROM "{}"'.format(tabela))


def _inserir_em_lote(conn_nuvem, sql, lote):
    """Manda o lote inteiro numa viagem de rede so'.

    O executemany do cliente do Turso faz um request HTTP POR LINHA — subir
    4.073 linhas assim levava mais de 10 minutos. O endpoint /v3/cursor aceita
    varios statements no mesmo batch, que e' o que esta funcao usa.

    Os valores continuam indo como ARGUMENTOS LIGADOS, nunca concatenados no
    SQL: o cliente nao expoe funcao de escape, e montar a query com o valor
    dentro seria injecao de SQL na certa (basta um nome de turma com aspas).

    Contra uma conexao sqlite3 comum (os testes) o atalho nao existe, entao cai
    no executemany normal — que la' e' local e rapido de verdade.
    """
    sessao = getattr(conn_nuvem, "_session", None)
    if sessao is None:
        conn_nuvem.executemany(sql, lote)
        return

    from turso_serverless.protocol import build_batch_step

    passos = [
        build_batch_step(sql, args=list(linha), want_rows=False) for linha in lote
    ]
    # "batch" e' o tipo de request do Hrana v3 que carrega varios steps de uma
    # vez; e' o mesmo que o cliente usa por baixo do execute_stmt, so' que aqui
    # com o lote inteiro em vez de um statement.
    resultados = sessao.execute_pipeline([{"type": "batch", "batch": {"steps": passos}}])

    # O protocolo devolve o erro DENTRO do resultado em vez de levantar. Sem
    # esta checagem, uma falha de insercao viraria sincronizacao "bem-sucedida"
    # com dado faltando na nuvem — o pior tipo de falha, a silenciosa.
    for resultado in resultados:
        if resultado.get("type") == "error":
            raise ErroDeSincronizacao(str(resultado.get("error")))
        resposta = resultado.get("response") or {}
        resultado_do_batch = resposta.get("result") or {}
        for passo in resultado_do_batch.get("step_errors") or []:
            if passo:
                raise ErroDeSincronizacao(str(passo))


def _escrever_tabela(conn_nuvem, tabela, colunas, linhas):
    """Insere as linhas da tabela na nuvem. A limpeza ja' aconteceu antes."""
    if not linhas:
        return 0

    marcadores = ", ".join("?" for _ in colunas)
    nomes = ", ".join('"{}"'.format(coluna) for coluna in colunas)
    sql = 'INSERT INTO "{}" ({}) VALUES ({})'.format(tabela, nomes, marcadores)

    for inicio in range(0, len(linhas), LINHAS_POR_LOTE):
        lote = [tuple(linha) for linha in linhas[inicio : inicio + LINHAS_POR_LOTE]]
        _inserir_em_lote(conn_nuvem, sql, lote)
    return len(linhas)


def sincronizar(conn_local=None, conn_nuvem=None):
    """Copia o banco local inteiro pro Turso. Devolve {tabela: linhas enviadas}.

    As conexoes sao injetaveis pro teste rodar contra dois SQLite em memoria,
    sem rede e sem conta no Turso. Em producao ficam None e o modulo abre as de
    verdade.

    Levanta ErroDeSincronizacao quando a nuvem nao esta configurada — subir sem
    destino seria um sucesso silencioso, que e' pior que o erro.
    """
    # ha_nuvem, e nao usando_turso: sincronizar e' justamente o que se faz QUANDO
    # as leituras correntes sao locais (a camera com a trava ligada). Perguntar
    # usando_turso aqui recusaria sincronizar no unico caso que importa.
    if conn_nuvem is None and not ha_nuvem():
        raise ErroDeSincronizacao(
            "CUPCAM_TURSO_URL nao esta definida — nao ha' pra onde sincronizar."
        )

    fechar_local = conn_local is None
    fechar_nuvem = conn_nuvem is None
    if fechar_local:
        # Somente leitura: esta funcao nunca deve modificar o banco da camera.
        conn_local = sqlite3.connect("file:{}?mode=ro".format(DB_PATH), uri=True)
    if fechar_nuvem:
        import turso_serverless

        conn_nuvem = turso_serverless.connect(TURSO_URL, auth_token=TURSO_TOKEN or None)

    enviadas = {}
    try:
        # Banco antigo pode nao ter passado pela migracao de alguma tabela.
        presentes = [
            tabela
            for tabela in ORDEM_DAS_TABELAS
            if tabela in _tabelas_do_banco_local(conn_local)
        ]

        _limpar_tabelas(conn_nuvem, presentes)
        for tabela in presentes:
            colunas, linhas = _ler_tabela(conn_local, tabela)
            enviadas[tabela] = _escrever_tabela(conn_nuvem, tabela, colunas, linhas)
        conn_nuvem.commit()
    except Exception as erro:
        try:
            conn_nuvem.rollback()
        except Exception:
            # Rollback que falha nao pode esconder o erro original, que e' o
            # que diz o que aconteceu de verdade.
            pass
        raise ErroDeSincronizacao(str(erro)) from erro
    finally:
        if fechar_local:
            conn_local.close()
        if fechar_nuvem:
            conn_nuvem.close()

    return enviadas


def sincronizar_sem_falhar():
    """sincronizar() que nunca levanta. Devolve o resultado, ou None se falhou.

    E' esta que a camera chama. Uma queda de Wi-Fi no fim da aula nao pode
    derrubar o encerramento da sessao nem travar o processo — e nao precisa: a
    sincronizacao e' completa, entao a proxima sobe tudo o que esta faltando,
    incluindo a aula que nao subiu agora.
    """
    if not ha_nuvem():
        # Sem nuvem configurada nao ha' o que sincronizar. Nao e' erro: e' o
        # modo padrao de quem roda so' local. (ha_nuvem, e nao usando_turso: a
        # camera chama isto COM a trava do banco local ligada.)
        return None
    try:
        return sincronizar()
    except Exception as erro:
        print("Sincronizacao com o Turso falhou (a proxima tenta de novo): {}".format(erro))
        return None


def preparar_banco_na_nuvem():
    """Cria o schema no Turso. Roda uma vez, antes da primeira sincronizacao.

    Reusa inicializar_banco() de proposito: ele passa por get_connection(), que
    ja' aponta pra nuvem quando CUPCAM_TURSO_URL esta definida. Manter um schema
    separado aqui seria uma segunda fonte da verdade pra divergir da primeira.
    """
    # AQUI e' usando_turso de proposito, ao contrario dos dois acima: esta funcao
    # ESCREVE via get_connection(), entao o que importa e' pra onde as escritas
    # correntes vao. Com a trava do banco local ligada, o schema nasceria no
    # arquivo — que e' exatamente o que a mensagem abaixo alerta.
    if not usando_turso():
        raise ErroDeSincronizacao(
            "CUPCAM_TURSO_URL nao esta definida (ou o banco local esta forcado) — "
            "inicializar_banco() criaria o schema no arquivo LOCAL, nao na nuvem."
        )
    # forcar=True: o destino na nuvem e' recem-criado e nunca foi migrado, mas a
    # marca de inicializar_banco e' por PROCESSO — se algo ja' migrou o banco
    # local nesta execucao, a chamada sairia sem fazer nada e o schema nunca
    # nasceria la'.
    inicializar_banco(forcar=True)
