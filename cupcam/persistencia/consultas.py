"""Camada de leitura do banco pro site (outro repositorio) consumir.

O CUPCAM enche o SQLite (turmas, chamada, engajamento, insights); quem MOSTRA os
dados pro professor e' o site, de outro repositorio/time. Este modulo e' a ponte:
funcoes de LEITURA PURA (so' SELECT, nunca escreve) que devolvem dados ja em
dict/list — prontos pra serializar como JSON, sem o site precisar escrever SQL na
mao nem conhecer o schema por dentro.

Principio (igual ao resto do projeto): NAO recalcula nada. Os insights ja vem
prontos de cupcam/analytics/insights.py, gravados em insights.payload_json — aqui
so' lemos e desserializamos. O que muda de forma no banco, muda so' aqui.

Privacidade (inegociavel): nenhuma consulta COLETIVA devolve RA. RA de aluno so'
aparece em buscar_chamada_da_sessao (presenca — dado individual permitido) e dentro
do payload de "presenca_padrao" (que ja e' assim por design em insights.py). Metricas
de comportamento (atento/desatento/usando_celular) sao sempre coletivas e anonimas.
"""

import json

from cupcam.persistencia.banco import get_connection


def listar_turmas():
    """Todas as turmas cadastradas, ordenadas por nome.

    Devolve uma lista de dicts {id, nome, sala_id, dia_semana, hora_inicio,
    hora_fim}. Lista vazia se nao ha turma nenhuma (nao e' erro).
    """
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT id, nome, sala_id, dia_semana, hora_inicio, hora_fim FROM turmas ORDER BY nome"
        ).fetchall()
    return [dict(linha) for linha in linhas]


def listar_alunos_da_turma(turma_id):
    """Alunos de uma turma, ordenados por nome.

    Devolve lista de dicts {ra, nome}. So' presenca/frequencia justifica o RA aqui
    (o site monta a tabela de alunos da turma); nenhum dado de comportamento vem
    junto. Lista vazia se a turma nao tem aluno.
    """
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT ra, nome FROM alunos WHERE turma_id = ? ORDER BY nome",
            (turma_id,),
        ).fetchall()
    return [dict(linha) for linha in linhas]


def listar_sessoes_da_turma(turma_id):
    """Sessoes (aulas) de uma turma, da mais recente pra mais antiga.

    Devolve lista de dicts {id, iniciada_em, encerrada_em}. encerrada_em vem None
    numa sessao ainda em andamento (a aula acontecendo agora) — o site distingue
    "aula em curso" de "aula encerrada" por esse campo. Lista vazia se a turma
    nunca teve sessao.
    """
    with get_connection() as conn:
        linhas = conn.execute(
            """
            SELECT id, iniciada_em, encerrada_em
            FROM sessoes
            WHERE turma_id = ?
            ORDER BY iniciada_em DESC
            """,
            (turma_id,),
        ).fetchall()
    return [dict(linha) for linha in linhas]


def buscar_chamada_da_sessao(sessao_id):
    """Presenca por aluno numa sessao (unico ponto desta camada com RA).

    Junta chamada + alunos pra trazer o nome junto do RA. Devolve lista de dicts
    {ra, nome, presente, detectado_automaticamente, confirmado_professor},
    ordenada por nome. presente/detectado_automaticamente/confirmado_professor sao
    0/1 (o site interpreta: presente=1 veio da chamada automatica; confirmado=1 o
    professor validou pelo site). Lista vazia se a sessao nao tem chamada.
    """
    with get_connection() as conn:
        linhas = conn.execute(
            """
            SELECT a.ra AS ra,
                   a.nome AS nome,
                   c.presente AS presente,
                   c.detectado_automaticamente AS detectado_automaticamente,
                   c.confirmado_professor AS confirmado_professor
            FROM chamada c
            JOIN alunos a ON a.ra = c.aluno_ra
            WHERE c.sessao_id = ?
            ORDER BY a.nome
            """,
            (sessao_id,),
        ).fetchall()
    return [dict(linha) for linha in linhas]


def buscar_insights_da_sessao(sessao_id):
    """Todos os insights de uma sessao, ja desserializados.

    Devolve um dict {tipo: payload}, onde payload e' o payload_json ja convertido
    pra dict (o site nao precisa desserializar de novo). Tipos possiveis:
    resumo_sessao, queda_atencao, recomendacao, presenca_padrao,
    comparativo_sessoes (ver cupcam/analytics/insights.py). Dict vazio se a sessao
    ainda nao tem insight gerado (sessao nao encerrada, por exemplo).
    """
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT tipo, payload_json FROM insights WHERE sessao_id = ?",
            (sessao_id,),
        ).fetchall()
    return {linha["tipo"]: json.loads(linha["payload_json"]) for linha in linhas}


def buscar_ultimo_insight(sala_id, tipo):
    """O insight mais recente de um tipo pra uma sala. None se nao existe.

    Util pro site mostrar, por exemplo, o ultimo "presenca_padrao" da sala sem
    precisar saber qual foi a ultima sessao. Ordena por gerado_em (o mesmo horario
    local usado em todas as escritas), e' o mais novo primeiro. Devolve o payload
    ja desserializado (dict), ou None se aquela sala nunca gerou esse tipo.
    """
    with get_connection() as conn:
        linha = conn.execute(
            """
            SELECT payload_json FROM insights
            WHERE sala_id = ? AND tipo = ?
            ORDER BY gerado_em DESC, id DESC
            LIMIT 1
            """,
            (sala_id, tipo),
        ).fetchone()
    return json.loads(linha["payload_json"]) if linha is not None else None
