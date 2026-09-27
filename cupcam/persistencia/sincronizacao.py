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

### A excecao: as tabelas do login (`TABELAS_SO_DA_NUVEM`, 26/09/2026)

Esse dia chegou com o login. Contas, tokens, sessoes e tentativas sao ESCRITOS
pela API do Render direto no Turso — o notebook nem participa. Enquanto elas
estavam em `ORDEM_DAS_TABELAS`, a sincronizacao do fim de cada aula apagava na
nuvem as contas e sessoes criadas la' e subia no lugar o `senha_hash` e as
sessoes do banco local de desenvolvimento.

Por isso essas 4 tabelas NAO sincronizam em sentido nenhum: nem DELETE, nem
INSERT, nem pra la', nem pra ca'. A nuvem e' a unica dona delas. O resto do
banco continua no sentido unico de sempre.
"""

import logging
import sqlite3

from cupcam.config import DB_PATH
from cupcam.persistencia.banco import (
    TURSO_TOKEN,
    TURSO_URL,
    inicializar_banco,
    ha_nuvem,
    usando_turso,
)

logger = logging.getLogger(__name__)

# Tabelas na ordem PAI -> FILHO, pra nenhuma linha chegar antes daquela a que ela
# se refere. Calculada a partir dos foreign keys reais do schema, nao escrita a
# mao: `pragma foreign_key_list` de cada tabela, ordenado topologicamente.
#
# Uma tabela nova no schema precisa entrar aqui (ou em TABELAS_SO_DA_NUVEM,
# logo abaixo, se quem escreve nela e' a API na nuvem), senao ela simplesmente
# nao sobe — e o site nao mostra o dado dela. `verificar_cobertura_das_tabelas()` existe
# pra isso virar um erro visivel em vez de um dado faltando em silencio.
ORDEM_DAS_TABELAS = (
    "conversas",
    "engajamento",
    "lembretes",
    "materias",
    "turmas",
    "alunos",
    "aulas",
    "agenda_eventos",
    "agenda_anexos",
    "continuidade_cache",
    "conversa_mensagens",
    "aula_anexos",
    # Depois de "aulas", que e' quem ela referencia.
    "aula_conteudos",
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

# Tabelas que existem no schema mas NUNCA sincronizam — a nuvem e' a dona
# delas. Ver "A excecao" no topo do modulo.
#
# Ficam numa lista EXPLICITA, e nao simplesmente de fora de ORDEM_DAS_TABELAS,
# por dois motivos:
#
#   1. `verificar_cobertura_das_tabelas()` precisa distinguir "fora de
#      proposito" de "esquecida". Sem esta lista, o alarme de tabela esquecida
#      teria que ser desligado pra elas — e desligaria pra proxima tambem.
#   2. `_limpar_tabelas` e `_escrever_tabela` recusam qualquer uma delas. Se
#      alguem um dia recolocar `usuarios` em ORDEM_DAS_TABELAS achando que foi
#      esquecida (foi exatamente o que aconteceu em e7fa5e1), a sincronizacao
#      falha com erro em vez de apagar as contas da escola em silencio.
TABELAS_SO_DA_NUVEM = frozenset(
    {
        "usuarios",
        "tokens_login",
        "sessoes_login",
        "tentativas_login_falhas",
    }
)

# Quantas linhas cabem num MESMO statement (`VALUES (?,?),(?,?),...`).
#
# ⚠️ NAO use executemany() do cliente aqui. Ele parece um lote mas nao e': por
# dentro faz um laco e dispara UM REQUEST HTTP POR LINHA. Medido em 19/08/2026,
# subir as 4.073 linhas do banco real assim passava de 10 MINUTOS e nao tinha
# terminado — 4.073 viagens de rede, uma por linha.
#
# ⚠️ E agrupar as VIAGENS tambem nao basta, o que so' a medicao de 21/08/2026
# mostrou: o servidor executa cada statement do batch individualmente. Os 905
# statements de um ciclo, mesmo numa viagem so', custaram 20,3s. Os MESMOS
# dados agrupados em statements multi-linha: 200 separados = 4,9s contra 1,5s
# num unico — 3,3x.
#
# Sao dois agrupamentos diferentes e complementares, entao: linhas por
# statement (esta constante) e statements por viagem (PASSOS_POR_VIAGEM).
#
# 200 e' um meio termo deliberado: statement grande demais faz um corpo HTTP
# enorme (as lousas guardam o frame da aula em BLOB) e um timeout perde o lote
# inteiro. O limite de variaveis do SQLite (999 por statement em builds
# antigas, 32.766 nas atuais) tambem pesa: 200 linhas x 10 colunas = 2.000
# marcadores, confortavel no limite moderno.
LINHAS_POR_LOTE = 200

# Teto de comandos por viagem de rede. Medido em 21/08/2026: cada ida ao Turso
# custa ~1,1s independente do tamanho, entao o certo e' mandar o maximo de uma
# vez — mas nao infinito. `lousas` guarda o frame inteiro da aula em BLOB, e um
# corpo HTTP gigante estoura timeout, perdendo a viagem toda.
#
# 1.000 e' folgado o bastante pra um ciclo comum caber numa viagem so' (~890
# comandos no banco real de 21/08) e apertado o bastante pra um lote de lousas
# nao virar um request de dezenas de MB.
PASSOS_POR_VIAGEM = 1000

# Tabelas que so' GANHAM linhas — nunca editam as que ja' existem. Delas sobe
# apenas o que passou da ultima marca d'agua; as demais vao inteiras a cada
# ciclo, como antes.
#
# POR QUE (medido em 21/08/2026 contra o Turso real): a sincronizacao levava
# 94,7s. `engajamento` sozinha tem 4.911 das 5.798 linhas do banco, e uma aula
# de 2 minutos acrescenta ~93 — 98% do que subia era retrabalho, piorando a
# cada aula gravada.
#
# ⚠️ TABELA NOVA ENTRA NAS COMPLETAS POR PADRAO. Sao TRES exigencias pra ser
# incremental, e todas precisam valer:
#
#   1. `id` INTEGER autoincremento — e' o que a marca d'agua compara;
#   2. append-only de verdade: a linha nunca e' editada depois de gravada;
#   3. NENHUMA chave estrangeira — nem para tabela completa.
#
# A exigencia 3 nao e' teorica: `chamada` (-> sessoes, alunos),
# `transcricao_trechos` (-> transcricoes) e `conversa_mensagens` (->
# conversas) foram tentadas como incrementais e derrubaram 6 testes com
# "FOREIGN KEY constraint failed". A tabela-pai e' COMPLETA, entao ela e'
# apagada e reinserida a cada ciclo; a linha incremental que nao sobe de novo
# fica apontando pro nada durante a janela da limpeza.
#
# Hoje so' `engajamento` cumpre as tres — e e' justamente ela que importa:
# 4.911 das 5.798 linhas do banco (85%), com ~93 linhas novas por aula de 2
# minutos. Medido em 21/08/2026: escrever essa tabela sozinha custava 36,4s
# dos 94,7s totais.
#
# Errar pro lado de completa custa segundos; errar pro lado de incremental
# PERDE DADO — uma linha editada depois de subir nunca mais chegaria la'.
# `transcricoes` seria o pior caso: ela nasce 'transcrevendo' e vira 'pronta'
# com o MESMO id. Em 21/08/2026 a sessao 60 ficou presa em 'transcrevendo' na
# nuvem, e o site mostrou "processo interrompido" pra uma transcricao que
# estava pronta no banco local, com 752 caracteres.
TABELAS_INCREMENTAIS = frozenset({"engajamento"})

# A marca d'agua mora NA NUVEM porque descreve o estado DELA. Guardada num
# arquivo local, ela passaria a mentir assim que o banco da nuvem fosse apagado
# ou trocado de instancia: as linhas antigas nunca mais subiriam, e ninguem
# ficaria sabendo. Na nuvem, ela some junto com o dado que descreve.
SQL_TABELA_DE_MARCAS = """
CREATE TABLE IF NOT EXISTS sincronizacao_marcas (
    tabela TEXT PRIMARY KEY,
    ultimo_id INTEGER NOT NULL
)
"""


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

    As de TABELAS_SO_DA_NUVEM nao contam como esquecidas: ficar de fora e' a
    decisao, nao o descuido.
    """
    cobertas = set(ORDEM_DAS_TABELAS) | TABELAS_SO_DA_NUVEM
    return sorted(_tabelas_do_banco_local(conn) - cobertas)


def _recusar_tabela_so_da_nuvem(tabela):
    """Ultima trava antes de um DELETE/INSERT: ver TABELAS_SO_DA_NUVEM."""
    if tabela in TABELAS_SO_DA_NUVEM:
        raise ErroDeSincronizacao(
            "a tabela {} e' so' da nuvem (login) e nunca sincroniza — ela nao "
            "pode estar em ORDEM_DAS_TABELAS".format(tabela)
        )


def _ler_tabela(conn_local, tabela):
    """Colunas e linhas da tabela local. Lista vazia quando a tabela esta vazia."""
    cursor = conn_local.execute('SELECT * FROM "{}"'.format(tabela))
    colunas = [descricao[0] for descricao in cursor.description]
    return colunas, cursor.fetchall()


def _ler_tabela_desde(conn_local, tabela, desde_id):
    """Como _ler_tabela, mas so' as linhas com id acima da marca d'agua."""
    cursor = conn_local.execute(
        'SELECT * FROM "{}" WHERE id > ? ORDER BY id'.format(tabela), (desde_id,)
    )
    colunas = [descricao[0] for descricao in cursor.description]
    return colunas, cursor.fetchall()


def _criar_tabela_de_marcas(conn_nuvem):
    """Cria a tabela de marcas d'agua na nuvem, se ainda nao existir."""
    conn_nuvem.execute(SQL_TABELA_DE_MARCAS)


def _contar(conn, tabela, ate_id=None):
    """Quantas linhas a tabela tem (opcionalmente, so' ate um id)."""
    if ate_id is None:
        sql = 'SELECT COUNT(*) FROM "{}"'.format(tabela)
        parametros = ()
    else:
        sql = 'SELECT COUNT(*) FROM "{}" WHERE id <= ?'.format(tabela)
        parametros = (ate_id,)
    return conn.execute(sql, parametros).fetchone()[0]


def _incremental_confere(conn_local, conn_nuvem, tabela, marca):
    """A nuvem ainda espelha o local ate a marca d'agua?

    O modo incremental so' e' seguro enquanto a tabela cresce. Se uma linha
    ANTIGA sumiu do local — expurgo de privacidade, retencao, correcao manual —
    o incremental deixaria a copia na nuvem pra sempre, porque ela esta abaixo
    da marca e nunca mais e' reenviada. Uma nuvem que guarda o que o professor
    mandou apagar contraria o principio de privacidade do projeto.

    Comparar as contagens ate a marca detecta isso: divergiu, refaz a tabela
    inteira uma vez e o espelho volta a bater. Custa uma consulta por ciclo.

    ⚠️ MARCA ZERO NAO E' "ESPELHO VAZIO", E' "NAO SEI NADA". Sem esta guarda o
    incremental partia do zero contra uma nuvem que ja' tinha as 4.911 linhas
    de uma sincronizacao completa anterior, e o INSERT batia em
    "UNIQUE constraint failed: engajamento.id". Foi o que aconteceu na primeira
    execucao real, em 21/08/2026 — a suite de 1388 testes nao pegou, porque
    nela a nuvem sempre nasce vazia junto com a marca.
    """
    if not marca:
        # Primeira vez, ou marca perdida: so' e' seguro seguir incremental se a
        # nuvem tambem estiver vazia. Caso contrario, reenviar tudo (com a
        # limpeza antes) e' o unico caminho que nao duplica nem deixa lixo.
        try:
            return _contar(conn_nuvem, tabela) == 0
        except Exception:
            return False
    try:
        return _contar(conn_local, tabela, marca) == _contar(conn_nuvem, tabela, marca)
    except Exception:
        # Tabela ainda nao existe na nuvem, ou nao da' pra contar: reenviar tudo
        # e' sempre a resposta segura.
        return False


def _ler_marcas(conn_nuvem):
    """{tabela: ultimo id enviado}. Vazio na primeira vez — ai' sobe tudo.

    O except cobre a nuvem recriada do zero: sem a tabela de marcas, a resposta
    certa e' "nao sei o que subiu", que leva a reenviar tudo. Devolver marcas
    inventadas aqui deixaria buracos permanentes no historico.
    """
    try:
        linhas = conn_nuvem.execute(
            "SELECT tabela, ultimo_id FROM sincronizacao_marcas"
        ).fetchall()
    except Exception:
        return {}
    return {linha[0]: linha[1] for linha in linhas}


def _gravar_marcas(acumulador, marcas):
    """Guarda ate onde cada tabela incremental ja' subiu."""
    for tabela, ultimo_id in marcas.items():
        acumulador.adicionar(
            "INSERT INTO sincronizacao_marcas (tabela, ultimo_id) VALUES (?, ?)"
            " ON CONFLICT(tabela) DO UPDATE SET ultimo_id = excluded.ultimo_id",
            (tabela, ultimo_id),
        )


def _limpar_tabelas(acumulador, tabelas):
    """Esvazia as tabelas na ordem FILHO -> PAI.

    A ordem invertida nao e' detalhe: apagar `turmas` enquanto `alunos` e
    `sessoes` ainda apontam pra ela viola a chave estrangeira e derruba a
    sincronizacao inteira. Filho primeiro, ninguem fica orfao no caminho.

    Limpar TUDO antes de inserir QUALQUER COISA tambem e' proposital. Fazer
    delete-insert tabela a tabela quebraria pelo mesmo motivo: o insert de
    `alunos` chegaria antes do delete de `turmas`.
    """
    # Confere TODAS antes de enfileirar a primeira: recusar no meio deixaria
    # metade dos DELETEs ja' na fila (ou ja' executados, contra sqlite3 puro).
    for tabela in tabelas:
        _recusar_tabela_so_da_nuvem(tabela)
    for tabela in reversed(tabelas):
        acumulador.adicionar('DELETE FROM "{}"'.format(tabela))


class _Acumulador:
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
        _conferir_resultados(resultados)


def _conferir_resultados(resultados):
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


def _escrever_tabela(acumulador, tabela, colunas, linhas):
    """Enfileira os inserts da tabela. A limpeza ja' aconteceu antes.

    Varias linhas por statement (`VALUES (?,?),(?,?),...`), e nao um INSERT por
    linha. Medido em 21/08/2026 contra o Turso real: 200 statements separados
    numa mesma viagem levaram 4,9s; um unico statement com as mesmas 200 linhas
    levou 1,5s — 3,3x. Agrupar as VIAGENS nao bastou porque o servidor executa
    cada statement do batch individualmente.
    """
    _recusar_tabela_so_da_nuvem(tabela)
    if not linhas:
        return 0

    nomes = ", ".join('"{}"'.format(coluna) for coluna in colunas)
    marcadores = "({})".format(", ".join("?" for _ in colunas))

    for inicio in range(0, len(linhas), LINHAS_POR_LOTE):
        lote = linhas[inicio : inicio + LINHAS_POR_LOTE]
        # INSERT OR REPLACE, e nao INSERT puro: duas sincronizacoes podem se
        # sobrepor. Elas rodam em PROCESSOS diferentes — `main.py` encerrando a
        # sessao e `pos_sessao.py` publicando o estado 'transcrevendo' — e no
        # fim da aula sao disparadas com segundos de diferenca. A que le a marca
        # d'agua antes e escreve depois reenvia linhas que a outra ja' subiu.
        #
        # Aconteceu com a sessao 61 em 21/08/2026 (23:48:25 e 23:48:26):
        # "UNIQUE constraint failed: engajamento.id". No desenho antigo, que
        # reenviava tudo com DELETE na frente, a colisao era inofensiva — a
        # segunda apagava e reescrevia. Com o incremental, ela quebra.
        #
        # REPLACE resolve o empate mantendo a versao do LOCAL, que e' a fonte da
        # verdade: o sentido da sincronizacao e' unico e nao pode se inverter
        # aqui. As duas concorrentes leem o MESMO banco local, entao a linha que
        # uma sobrescreve da outra e' identica.
        sql = 'INSERT OR REPLACE INTO "{}" ({}) VALUES {}'.format(
            tabela, nomes, ", ".join(marcadores for _ in lote)
        )
        argumentos = [valor for linha in lote for valor in tuple(linha)]
        acumulador.adicionar(sql, argumentos)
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

        # A tabela de marcas e as contagens do espelho ficam FORA do
        # acumulador: sao leituras, e o que vem delas decide o que sera'
        # enfileirado depois.
        _criar_tabela_de_marcas(conn_nuvem)
        marcas = _ler_marcas(conn_nuvem)

        acumulador = _Acumulador(conn_nuvem)

        # So' as COMPLETAS sao limpas. Limpar uma incremental jogaria fora
        # justamente as linhas que a marca d'agua diz que nao precisam subir de
        # novo — e elas nunca voltariam, porque a marca continuaria alta.
        # Uma incremental cujo espelho divergiu volta pro modo completo NESTE
        # ciclo: ela e' limpa junto com as outras e reenviada inteira, o que
        # tambem zera a marca (a nova sai do proprio conteudo reenviado).
        incrementais = {
            tabela: marcas.get(tabela, 0)
            for tabela in presentes
            if tabela in TABELAS_INCREMENTAIS
            and _incremental_confere(conn_local, conn_nuvem, tabela, marcas.get(tabela, 0))
        }

        completas = [t for t in presentes if t not in incrementais]
        _limpar_tabelas(acumulador, completas)

        marcas_novas = {}
        for tabela in presentes:
            if tabela in incrementais:
                colunas, linhas = _ler_tabela_desde(
                    conn_local, tabela, incrementais[tabela]
                )
                if linhas:
                    # A marca so' avanca depois de as linhas serem escritas com
                    # sucesso: o commit e' unico e o rollback desfaz os dois
                    # juntos, entao marca e dado nunca divergem.
                    indice_id = colunas.index("id")
                    marcas_novas[tabela] = max(linha[indice_id] for linha in linhas)
            else:
                colunas, linhas = _ler_tabela(conn_local, tabela)
                if tabela in TABELAS_INCREMENTAIS:
                    # Incremental que voltou pro modo completo (espelho divergiu,
                    # ou primeira vez). A marca precisa ser regravada a partir do
                    # que acabou de subir, senao o proximo ciclo reenviaria tudo
                    # de novo — e o ganho de performance nunca apareceria.
                    indice_id = colunas.index("id")
                    marcas_novas[tabela] = (
                        max(linha[indice_id] for linha in linhas) if linhas else 0
                    )
            enviadas[tabela] = _escrever_tabela(acumulador, tabela, colunas, linhas)

        if marcas_novas:
            _gravar_marcas(acumulador, marcas_novas)
        # Tudo o que sobrou na fila viaja aqui, antes do commit: uma falha de
        # rede neste ponto ainda cai no except e desfaz o ciclo inteiro.
        acumulador.enviar()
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
        # Sem nuvem configurada nao ha' o que sincronizar. Nao e' erro — rodar
        # so' local e' um modo legitimo — mas TEM que deixar rastro, porque quem
        # chama isto acabou de encerrar (ou transcrever) uma aula.
        #
        # Em 21/08/2026 esta linha era um `return None` mudo: a API subiu sem
        # CUPCAM_TURSO_URL, a camera herdou o ambiente furado, e a sessao 59
        # encerrou + transcreveu sem chegar ao site. Os dois pontos de
        # sincronizacao passaram por aqui e nao escreveram nada; o log so' tinha
        # a AUSENCIA da linha "[turso] banco sincronizado" pra denunciar, o que
        # exige saber de antemao que ela deveria estar la'.
        #
        # (ha_nuvem, e nao usando_turso: a camera chama isto COM a trava do
        # banco local ligada.)
        logger.warning(
            "[turso] CUPCAM_TURSO_URL nao esta definida neste processo: o banco "
            "ficou SO' NO ARQUIVO LOCAL e a aula nao vai aparecer no site. "
            "Defina a variavel e rode a sincronizacao de novo pra recuperar."
        )
        return None
    try:
        return sincronizar()
    except Exception as erro:
        logger.warning(
            "[turso] sincronizacao falhou (a proxima tenta de novo): {}".format(erro)
        )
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
    # forcar=True porque AS DUAS travas de inicializar_banco erram aqui, e cada
    # uma por seu motivo:
    #
    #   - a de PROCESSO: se algo ja' migrou o banco LOCAL nesta execucao, a
    #     chamada sairia sem fazer nada e o schema nunca nasceria na nuvem;
    #   - a de BANCO (`schema_versao`): sozinha ela ate' acertaria — o destino
    #     recem-criado le' versao 0 e migraria. Mas ela so' e' CONSULTADA depois
    #     da de processo, que ja' teria devolvido antes.
    #
    # forcar=True pula as duas e vai direto criar o schema, que e' o servico
    # desta funcao.
    inicializar_banco(forcar=True)
