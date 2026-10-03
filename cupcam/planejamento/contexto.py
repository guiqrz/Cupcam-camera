"""O que o Cup AI le de cada turma antes de escrever o plano (29/09/2026).

Leitura pura: nao chama IA e nao grava nada. Tres regras de privacidade
(spec secao 3), todas aplicadas AQUI, na fonte:
- engajamento so' coletivo; `presenca_padrao` (unico insight com RA) nunca sai;
- transcricao sai cortada e marcada como uso interno — o modelo raciocina com
  ela, mas o plano gravado nao pode carrega-la (ver campos.py e o prompt);
- aula sem registro e' DECLARADA, nunca escondida.

Papeis (03/10/2026): com `escopo`, o professor so' le as proprias aulas e
sessoes, e a transcricao sai so' das sessoes do dono -- inclusive pro admin,
que nao le fala de outro professor (CLAUDE.md: transcricao e' so' do professor).
"""

from datetime import date, timedelta

from cupcam.gestao.escopo import SQL_DONO_DA_SESSAO
from cupcam.persistencia import banco, consultas
from cupcam.persistencia.banco import get_connection

AVISO_TRANSCRICAO = "uso interno: não copie trechos para o plano"
LIMITE_DA_TRANSCRICAO = 6000
AULAS_DE_CONTEUDO = 3
AULAS_DE_ENGAJAMENTO = 5
AULAS_DE_TRANSCRICAO = 2


def _aulas_da_turma(conn, turma_id, professor_id=None):
    filtro, parametros = "", (turma_id,)
    if professor_id is not None:
        filtro, parametros = "AND a.professor_id = ? ", (turma_id, professor_id)
    return conn.execute(
        "SELECT a.id, a.dia_semana, a.hora_inicio, m.nome AS materia "
        "FROM aulas a LEFT JOIN materias m ON m.id = a.materia_id "
        "WHERE a.turma_id = ? " + filtro + "ORDER BY a.dia_semana, a.hora_inicio",
        parametros,
    ).fetchall()


def _proxima_aula(aulas, data, hoje):
    """Com `data`: a aula daquele dia da semana (ou None). Sem: a proxima a partir de hoje."""
    if not aulas:
        return None
    if data is not None:
        try:
            dia = date.fromisoformat(data)
        except ValueError:
            return None
        candidatas = [a for a in aulas if a["dia_semana"] == dia.isoweekday() % 7]
        if not candidatas:
            return None
        a = candidatas[0]
        return {"aula_id": a["id"], "data": dia.isoformat(), "hora_inicio": a["hora_inicio"]}
    for adiante in range(7):
        dia = hoje + timedelta(days=adiante)
        for a in aulas:
            if a["dia_semana"] == dia.isoweekday() % 7:
                return {"aula_id": a["id"], "data": dia.isoformat(), "hora_inicio": a["hora_inicio"]}
    return None


def _onde_parou(turma_id, professor_id=None):
    registradas, sem_registro = [], []
    for linha in banco.listar_sessoes_da_turma_com_conteudo(
        turma_id, limite=AULAS_DE_CONTEUDO, professor_id=professor_id
    ):
        dia = (linha["sessao_iniciada_em"] or "")[:10]
        if linha["id"] is None or linha["fonte"] == banco.FONTE_NENHUMA:
            sem_registro.append(dia)
            continue
        registradas.append({"data": dia, "topicos": linha["topicos"], "ate_onde": linha["ate_onde"]})
    return registradas, sem_registro


def _engajamento(conn, turma_id, professor_id=None):
    filtro, parametros = "", (turma_id, AULAS_DE_ENGAJAMENTO)
    if professor_id is not None:
        filtro = f"AND {SQL_DONO_DA_SESSAO} = ? "
        parametros = (turma_id, professor_id, AULAS_DE_ENGAJAMENTO)
    sessoes = conn.execute(
        "SELECT s.id, s.iniciada_em FROM sessoes s LEFT JOIN aulas a ON a.id = s.aula_id "
        "WHERE s.turma_id = ? AND s.encerrada_em IS NOT NULL "
        + filtro
        + "ORDER BY s.iniciada_em DESC LIMIT ?",
        parametros,
    ).fetchall()
    por_sessao = consultas.buscar_insights_de_varias_sessoes([s["id"] for s in sessoes])
    resultado = []
    for s in sessoes:
        insights = por_sessao.get(s["id"], {})
        if not insights:
            continue
        resultado.append({
            "data": (s["iniciada_em"] or "")[:10],
            "desatencao_media": (insights.get("resumo_sessao") or {}).get("desatencao_media"),
            "quedas_de_atencao": [
                {"minuto_inicio": j.get("minuto_inicio"), "minuto_fim": j.get("minuto_fim")}
                for j in (insights.get("queda_atencao") or {}).get("janelas", [])
            ],
            "recomendacoes": (insights.get("recomendacao") or {}).get("recomendacoes", []),
        })
    return resultado


def _transcricao(conn, turma_id, escopo=None):
    """Falas das ultimas aulas. Com escopo, so' das sessoes de que a conta e' dona.

    Admin entra pelo mesmo corte (dono = ele ou ninguem): ele ve o relatorio de
    qualquer aula, mas a fala de outro professor nao chega nem a ele.
    """
    filtro, parametros = "", (turma_id, banco.ESTADO_PRONTA, AULAS_DE_TRANSCRICAO)
    if escopo is not None:
        if escopo.e_admin:
            filtro = f"AND ({SQL_DONO_DA_SESSAO} = ? OR {SQL_DONO_DA_SESSAO} IS NULL) "
        else:
            filtro = f"AND {SQL_DONO_DA_SESSAO} = ? "
        parametros = (turma_id, banco.ESTADO_PRONTA, escopo.usuario_id, AULAS_DE_TRANSCRICAO)
    linhas = conn.execute(
        "SELECT s.iniciada_em, t.texto FROM transcricoes t JOIN sessoes s ON s.id = t.sessao_id "
        "LEFT JOIN aulas a ON a.id = s.aula_id "
        "WHERE s.turma_id = ? AND t.estado = ? "
        + filtro
        + "ORDER BY s.iniciada_em DESC LIMIT ?",
        parametros,
    ).fetchall()
    return [
        {"data": (l["iniciada_em"] or "")[:10], "trecho": (l["texto"] or "")[:LIMITE_DA_TRANSCRICAO]}
        for l in linhas
    ]


def montar_contexto(turma_id, data=None, hoje=None, escopo=None):
    """Tudo o que o plano da turma pode usar. None se a turma nao existe.

    `escopo` None = tudo, como antes dos papeis (testes, scripts).
    """
    hoje = hoje or date.today()
    professor_id = escopo.professor_filtrado if escopo is not None else None
    with banco.conexao_compartilhada():
        with get_connection() as conn:
            turma = conn.execute("SELECT id, nome FROM turmas WHERE id = ?", (turma_id,)).fetchone()
            if turma is None:
                return None
            aulas = _aulas_da_turma(conn, turma_id, professor_id)
            engajamento = _engajamento(conn, turma_id, professor_id)
            transcricao = _transcricao(conn, turma_id, escopo)
        onde_parou, sem_registro = _onde_parou(turma_id, professor_id)
    return {
        "turma_id": turma_id,
        "turma": turma["nome"],
        "materias": sorted({a["materia"] for a in aulas if a["materia"]}),
        "proxima_aula": _proxima_aula(aulas, data, hoje),
        "onde_parou": onde_parou,
        "aulas_sem_registro": sem_registro,
        "engajamento": engajamento,
        "transcricao": transcricao,
        "aviso_transcricao": AVISO_TRANSCRICAO,
    }
