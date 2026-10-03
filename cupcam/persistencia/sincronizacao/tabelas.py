"""Quem e' dono de cada tabela — e, por isso, pra que lado ela anda.

Spec 2026-09-27-sync-sem-apagar-a-nuvem, secao 4. Ate' 27/09/2026 o sync
reenviava tudo apagando a nuvem antes, e cada aula apagava o que o site tinha
gravado (conversas do Cup AI, agenda, aulas). Separar por dono e' o que acaba
com essa classe inteira de bug: tabela do site nunca sobe, entao nunca e'
sobrescrita pelo notebook.

Tabela nova no schema precisa entrar num dos grupos abaixo. Esquecer nao da'
erro nenhum em producao — o dado so' deixa de andar. Por isso
`verificar_cobertura_das_tabelas` existe e tem teste.
"""

from cupcam.persistencia.sincronizacao.erros import ErroDeSincronizacao

# Escritas pelo site (Render -> Turso). DESCEM inteiras, NUNCA sobem.
# Ordem PAI -> FILHO pelos foreign keys reais (teste confere).
TABELAS_DO_SITE = (
    "materias",
    "turmas",
    "alunos",
    "faces_cadastradas",
    "fichas_aluno",
    "aulas",
    "aula_conteudos",
    "aula_anexos",
    "agenda_eventos",
    "agenda_anexos",
    "lembretes",
    "conversas",
    "conversa_mensagens",
    "continuidade_cache",
)

# Do site, mas com arquivo em BLOB. Medido em 27/09/2026: `aula_anexos` sozinha
# levou 16,2s pra descer (9 arquivos, 4,4 MB). Anexo e' imutavel por id (trocar
# o arquivo apaga e cria outro, ver gestao/planos.py), entao so' o id novo
# precisa do conteudo.
TABELAS_COM_ARQUIVO = frozenset({"aula_anexos", "agenda_anexos"})

# Nascem na aula, mas o site mexe depois: professor confirma presenca
# (`chamada`), edita o conteudo (`conteudos_aula`), e apagar uma aula zera
# `sessoes.aula_id`. Descem E sobem, com regra propria (spec 6.1 e 6.2).
TABELAS_DE_DONO_DUPLO = ("sessoes", "chamada", "conteudos_aula")

# So' a captura escreve. Sobem; nao descem (o notebook ja' tem tudo).
TABELAS_DA_AULA = (
    "engajamento",
    "insights",
    "lousas",
    "sessao_modos",
    "transcricoes",
    "transcricao_trechos",
)

# Escritas pela API direto no Turso. NAO sincronizam em sentido nenhum. Ficam
# numa lista explicita (e nao so' ausentes das outras) pra
# `recusar_tabela_so_da_nuvem` travar quem um dia tentar incluir uma delas —
# foi o que aconteceu em e7fa5e1, e o sync apagava as contas da escola.
#
# Desde 28/09/2026 tambem o banco de questoes e as listas de exercicios,
# gravados pela API na nuvem (e o banco de questoes, pelo importador rodado
# contra o Turso). O banco de questoes tem ~460 MB: descer pro notebook seria
# inviavel.
#
# Desde 29/09/2026 tambem os planos de aula, gravados pelo Cup AI na nuvem.
# Desde 01/10/2026 tambem os roteiros de aula.
# Desde a migracao 27 tambem os convites e links de nova senha (subprojeto A).
TABELAS_SO_DA_NUVEM = frozenset(
    {
        "usuarios",
        "tokens_login",
        "sessoes_login",
        "tentativas_login_falhas",
        "questoes",
        "questao_assuntos",
        "questao_imagens",
        "listas_exercicios",
        "planos_de_aula",
        "roteiros_de_aula",
        "convites",
    }
)

# Metadado de cada banco sobre ele mesmo. Nunca viaja.
TABELAS_DE_CONTROLE = frozenset({"schema_versao", "sincronizacao_marcas"})

ORDEM_PAI_FILHO = TABELAS_DO_SITE + TABELAS_DE_DONO_DUPLO + TABELAS_DA_AULA


def tabelas_do_banco(conn):
    """Nomes das tabelas do banco (sem as internas do SQLite)."""
    linhas = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {linha[0] for linha in linhas}


def colunas_da_tabela(conn, tabela):
    """Colunas na ordem do schema. `PRAGMA table_info` e' permitido no Turso."""
    return [linha[1] for linha in conn.execute('PRAGMA table_info("{}")'.format(tabela))]


def verificar_cobertura_das_tabelas(conn):
    """Tabelas do banco que nao estao em grupo nenhum. Lista vazia = tudo coberto."""
    cobertas = set(ORDEM_PAI_FILHO) | TABELAS_SO_DA_NUVEM | TABELAS_DE_CONTROLE
    return sorted(tabelas_do_banco(conn) - cobertas)


def recusar_tabela_so_da_nuvem(tabela):
    """Ultima trava antes de qualquer escrita na nuvem."""
    if tabela in TABELAS_SO_DA_NUVEM:
        raise ErroDeSincronizacao(
            "a tabela {} e' so' da nuvem (login) e nunca sincroniza".format(tabela)
        )
