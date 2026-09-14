"""Testes de consultar_historico (Cup AI, fatia 1).

Leitura pura, entao nada aqui confirma. O que estes testes protegem e' a regra
de privacidade: comportamento e' coletivo e anonimo, presenca e' individual, e
as duas coisas nao se misturam no mesmo payload.
"""

import json

import pytest

import cupcam.gestao.turmas as gestao_turmas
import cupcam.persistencia.banco as _banco
from cupcam.ia import ferramentas


def historico(**argumentos):
    return ferramentas.executar("consultar_historico", argumentos)


def _criar_sessao(turma_id, iniciada_em, encerrada_em="2026-09-01 09:40:00"):
    with _banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) "
            "VALUES (?, ?, ?)",
            (turma_id, iniciada_em, encerrada_em),
        )
        return cursor.lastrowid


def _matricular(ra, nome, turma_id):
    with _banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)",
            (ra, nome, turma_id),
        )


def _marcar_chamada(sessao_id, ra, presente):
    with _banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO chamada (sessao_id, aluno_ra, presente, "
            "detectado_automaticamente) VALUES (?, ?, ?, 0)",
            (sessao_id, ra, 1 if presente else 0),
        )


def _gravar_insight(sessao_id, tipo, payload, sala_id="sala_9A"):
    # `sala_id` e' NOT NULL: o insight pertence a uma SALA (a camera fica fixa
    # nela), nao so' a uma sessao.
    with _banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO insights (sala_id, sessao_id, tipo, payload_json, "
            "gerado_em) VALUES (?, ?, ?, ?, '2026-09-01 10:00:00')",
            (sala_id, sessao_id, tipo, json.dumps(payload)),
        )


@pytest.fixture
def turma_com_aula(banco):
    turma_id = gestao_turmas.cadastrar_turma("9A", "sala_9A")
    sessao_id = _criar_sessao(turma_id, "2026-09-01 08:00:00")
    _matricular("111", "Ana", turma_id)
    _matricular("222", "Bruno", turma_id)
    _marcar_chamada(sessao_id, "111", presente=True)
    _marcar_chamada(sessao_id, "222", presente=False)
    return turma_id, sessao_id


# --- A trava de privacidade --------------------------------------------------


def test_insight_de_presenca_padrao_NAO_entra_no_tipo_insight(turma_com_aula):
    """O teste mais importante do arquivo.

    `presenca_padrao` e' o UNICO insight que carrega RA. Devolve-lo junto dos
    numeros coletivos poria, no mesmo payload, o dado individual ao lado do
    comportamento — que e' exatamente o cruzamento que o projeto proíbe.
    """
    _, sessao_id = turma_com_aula
    _gravar_insight(sessao_id, "resumo_sessao", {"media_atencao": 0.7})
    _gravar_insight(sessao_id, "presenca_padrao", {"ausentes_recorrentes": ["222"]})

    resultado = historico(tipo="insight", turma="9A")

    insights = resultado["sessoes"][0]["insights"]
    assert "resumo_sessao" in insights
    assert "presenca_padrao" not in insights
    assert "222" not in json.dumps(resultado)


def test_o_payload_de_insight_carrega_a_regra_coletiva(turma_com_aula):
    """A instrucao do prompt fica a milhares de tokens de distancia na hora de
    redigir. A regra vai junto do dado, onde o modelo esta olhando."""
    _, sessao_id = turma_com_aula
    _gravar_insight(sessao_id, "resumo_sessao", {"media_atencao": 0.7})

    resultado = historico(tipo="insight", turma="9A")

    assert "COLETIVOS" in resultado["regra"]
    assert "não pode atribuí-lo a ninguém" in resultado["regra"]


def test_o_payload_de_presenca_diz_que_nao_serve_pra_ranquear(turma_com_aula):
    resultado = historico(tipo="presenca", turma="9A")

    assert "ranquear" in resultado["regra"]


# --- Presenca ----------------------------------------------------------------


def test_presenca_traz_a_contagem_e_quem_faltou(turma_com_aula):
    """Presenca individual E' permitida — a tela de Chamada ja mostra, e o
    diario de classe leva os nomes de quem faltou."""
    resultado = historico(tipo="presenca", turma="9A")

    aula = resultado["sessoes"][0]
    assert aula["presentes"] == 1
    assert aula["total"] == 2
    assert aula["ausentes"] == ["Bruno"]


def test_o_ra_nao_vaza_na_lista_de_ausentes(turma_com_aula):
    """O professor conhece a turma pelo nome; o RA e' matricula.

    `alunos.nome` e' NOT NULL no schema, entao aluno sem nome nao existe e o
    fallback pro RA seria defesa contra um caso impossivel — verificado no
    banco, nao suposto.
    """
    resultado = historico(tipo="presenca", turma="9A")

    assert resultado["sessoes"][0]["ausentes"] == ["Bruno"]
    assert "222" not in json.dumps(resultado["sessoes"])


def test_sessao_em_andamento_nao_entra_no_historico(banco):
    """Aula que ainda nao encerrou nao tem chamada fechada — contar como
    historico mostraria falta de quem ainda vai chegar."""
    turma_id = gestao_turmas.cadastrar_turma("9A", "sala_9A")
    _criar_sessao(turma_id, "2026-09-06 08:00:00", encerrada_em=None)

    resultado = historico(tipo="presenca", turma="9A")

    assert resultado["sessoes"] == []


# --- Recusas e bordas --------------------------------------------------------


def test_turma_sem_aula_registrada_explica_em_vez_de_devolver_vazio(banco):
    """Lista vazia deixaria o modelo concluir que a turma nao existe."""
    gestao_turmas.cadastrar_turma("9A", "sala_9A")

    resultado = historico(tipo="presenca", turma="9A")

    assert resultado["ok"] is True
    assert "não tem nenhuma aula encerrada" in resultado["aviso"]


def test_tipo_conteudo_manda_pra_ferramenta_certa(turma_com_aula):
    """Conteudo tem ferramenta propria, com travas proprias (feature E)."""
    resultado = historico(tipo="conteudo", turma="9A")

    assert resultado["ok"] is False
    assert "buscar_conteudo_das_aulas" in resultado["erro"]


def test_sem_turma_recusa_sem_inventar(banco):
    resultado = historico(tipo="presenca")

    assert resultado["ok"] is False
    assert "Não invente" in resultado["erro"]


def test_turma_inexistente_e_recusada(banco):
    resultado = historico(tipo="presenca", turma="turma que nao existe")

    assert resultado["ok"] is False


def test_a_quantidade_tem_teto(turma_com_aula):
    """Pedir tudo enche a conversa e vira exportacao em massa de presenca."""
    resultado = historico(tipo="presenca", turma="9A", quantidade=999)

    assert resultado["ok"] is True
    assert len(resultado["sessoes"]) <= ferramentas.historico.QUANTIDADE_MAXIMA


def test_quantidade_invalida_nao_estoura(turma_com_aula):
    resultado = historico(tipo="presenca", turma="9A", quantidade="muitas")

    assert resultado["ok"] is False


def test_as_sessoes_vem_da_mais_recente_pra_tras(banco):
    """'as ultimas aulas' e' a pergunta — a mais velha primeiro responderia
    outra coisa."""
    turma_id = gestao_turmas.cadastrar_turma("9A", "sala_9A")
    _criar_sessao(turma_id, "2026-09-01 08:00:00")
    _criar_sessao(turma_id, "2026-09-03 08:00:00")

    resultado = historico(tipo="presenca", turma="9A")

    datas = [aula["data"] for aula in resultado["sessoes"]]
    assert datas == ["2026-09-03", "2026-09-01"]
