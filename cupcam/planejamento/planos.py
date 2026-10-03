"""Planos de aula gerados pelo Cup AI (29/09/2026). Unica porta pra `planos_de_aula`.

Cada chamada de `salvar_planos_de_aula` cria planos NOVOS — ajuste e' plano
novo, o anterior fica na conversa (mesmo desenho das listas de exercicios).

A data so' e' gravada quando e' ocorrencia REAL da aula da turma: um plano
gravado na data errada iria pra agenda num dia sem aula. Data duvidosa vira
plano sem data e aviso — o plano continua util pra baixar.
"""

import json
from datetime import date, datetime

from cupcam.persistencia.banco import get_connection, inicializar_banco
from cupcam.planejamento.campos import validar_campos

_TEMA_PADRAO = "Plano de aula"
_TAMANHO_MAXIMO_DO_TEMA = 120


class TurmaInexistenteError(ValueError):
    """A turma pedida nao existe no banco."""


def _agora():
    return datetime.now().isoformat(timespec="seconds")


def _tema_valido(bruto):
    texto = bruto.strip() if isinstance(bruto, str) else ""
    return (texto or _TEMA_PADRAO)[:_TAMANHO_MAXIMO_DO_TEMA]


def _aula_e_data_validas(conn, turma_id, aula_id, data):
    """(aula_id, data, aviso). Qualquer incoerencia zera os dois e explica.

    So' a data, sem aula: a aula sai da grade, a primeira da turma naquele dia
    da semana — o mesmo criterio de contexto._proxima_aula, que e' de onde o
    modelo tirou a data. Medido no Gemini real em 01/10/2026: 2 de 2 vezes ele
    mandou a data sugerida e esqueceu o aula_id.
    """
    if aula_id is None and data is None:
        return None, None, None
    if data is None:
        return None, None, "plano salvo sem data: faltou a data da aula."
    try:
        dia = date.fromisoformat(str(data).strip())
    except ValueError:
        return None, None, f"plano salvo sem data: '{data}' não é uma data (use AAAA-MM-DD)."
    dia_semana = dia.isoweekday() % 7
    sem_aula_no_dia = f"plano salvo sem data: {dia.isoformat()} não é dia de aula desta turma."
    if aula_id is None:
        linha = conn.execute(
            "SELECT id FROM aulas WHERE turma_id = ? AND dia_semana = ? "
            "ORDER BY hora_inicio, id LIMIT 1",
            (turma_id, dia_semana),
        ).fetchone()
        if linha is None:
            return None, None, sem_aula_no_dia
        return linha["id"], dia.isoformat(), None
    linha = conn.execute(
        "SELECT dia_semana FROM aulas WHERE id = ? AND turma_id = ?", (aula_id, turma_id)
    ).fetchone()
    if linha is None:
        return None, None, "plano salvo sem data: essa aula não é desta turma."
    if dia_semana != linha["dia_semana"]:
        return None, None, sem_aula_no_dia
    return aula_id, dia.isoformat(), None


def criar_plano(turma_id, tema, campos_brutos, aula_id=None, data=None, professor_id=None):
    """Valida e grava um plano NOVO. Levanta TurmaInexistenteError / CamposInvalidosError."""
    campos, descartadas = validar_campos(campos_brutos)
    inicializar_banco()
    with get_connection() as conn:
        if conn.execute("SELECT 1 FROM turmas WHERE id = ?", (turma_id,)).fetchone() is None:
            raise TurmaInexistenteError(f"turma {turma_id} não existe.")
        aula_final, data_final, aviso = _aula_e_data_validas(conn, turma_id, aula_id, data)
        agora = _agora()
        tema_final = _tema_valido(tema)
        cursor = conn.execute(
            "INSERT INTO planos_de_aula (conversa_id, turma_id, aula_id, data, tema, "
            "campos_json, criado_em, atualizado_em, professor_id) "
            "VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?)",
            (turma_id, aula_final, data_final, tema_final,
             json.dumps(campos, ensure_ascii=False), agora, agora, professor_id),
        )
        plano_id = cursor.lastrowid
    avisos = [aviso] if aviso else []
    if descartadas:
        avisos.append(f"{descartadas} código(s) da BNCC fora do formato oficial foram descartados.")
    return {
        "id": plano_id, "turma_id": turma_id, "aula_id": aula_final, "data": data_final,
        "tema": tema_final, "avisos": avisos, "bncc_descartadas": descartadas,
    }


def buscar_plano(plano_id):
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT p.*, t.nome AS turma, m.nome AS materia, r.gerado_em AS roteiro_gerado_em "
            "FROM planos_de_aula p "
            "JOIN turmas t ON t.id = p.turma_id "
            "LEFT JOIN aulas a ON a.id = p.aula_id "
            "LEFT JOIN materias m ON m.id = a.materia_id "
            "LEFT JOIN roteiros_de_aula r ON r.plano_id = p.id "
            "WHERE p.id = ?",
            (plano_id,),
        ).fetchone()
    if linha is None:
        return None
    resultado = dict(linha)
    resultado["campos"] = json.loads(resultado.pop("campos_json"))
    return resultado


def vincular_a_conversa(plano_ids, conversa_id):
    """Quem cria nao sabe a conversa — a rota do chat liga depois (igual as listas)."""
    if not plano_ids:
        return
    inicializar_banco()
    with get_connection() as conn:
        conn.executemany(
            "UPDATE planos_de_aula SET conversa_id = ? WHERE id = ?",
            [(conversa_id, i) for i in plano_ids],
        )
