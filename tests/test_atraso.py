"""Testes do alerta de atraso do cronograma (feature F10).

Dois grupos importam mais:

1. Os que exigem HONESTIDADE na conta — aula sem registro nao pode ser tratada
   nem como "nao aconteceu" (faria o professor parecer mais atrasado) nem como
   conteudo dado (faria parecer mais adiantado).
2. O que garante que este alerta NUNCA vira ferramenta de vigilancia. E' a
   mesma razao pela qual a F5 foi cortada do lote.
"""

import datetime
import json

import pytest

import cupcam.persistencia.banco as banco
from cupcam.analytics import atraso
from cupcam.gestao import cronograma


def _turma_com_grade(dias_semana=(2,)):
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("32TB - Biologia", "sala_32A"),
        ).lastrowid
        for dia in dias_semana:
            conn.execute(
                "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) "
                "VALUES (?, ?, ?, ?)",
                (turma_id, dia, "08:00", "08:50"),
            )
    return turma_id


def _aula_dada(turma_id, data, com_conteudo=True):
    """Sessao encerrada, com ou sem conteudo registrado."""
    with banco.get_connection() as conn:
        sessao_id = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, f"{data} 08:00:00", f"{data} 08:50:00"),
        ).lastrowid
        if com_conteudo:
            conn.execute(
                """INSERT INTO conteudos_aula
                   (sessao_id, topicos_json, resumo, ate_onde, fonte, modelo, gerado_em)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (sessao_id, json.dumps(["tema"]), "deu a materia", "", "transcricao",
                 "m", f"{data} 09:00:00"),
            )
        else:
            # Linha existe mas vazia: e' o caso `fonte='nenhuma'`, dominante no
            # banco real (22 de 28 sessoes em 24/08/2026).
            conn.execute(
                """INSERT INTO conteudos_aula
                   (sessao_id, topicos_json, resumo, ate_onde, fonte, modelo, gerado_em)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (sessao_id, "[]", "", "", "nenhuma", "m", f"{data} 09:00:00"),
            )
    return sessao_id


# As tercas de agosto/2026: 04, 11, 18, 25.
INICIO, FIM = "2026-08-01", "2026-08-31"


def test_sem_cronograma_devolve_none(banco_temporario):
    """None e' "nao ha plano contra o que comparar", nao "em dia".

    A tela nao pode ler um None como elogio.
    """
    turma_id = _turma_com_grade()

    assert atraso.avaliar_atraso(turma_id) is None


def test_em_dia_quando_deu_o_que_estava_previsto(banco_temporario):
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B", "C", "D"])
    _aula_dada(turma_id, "2026-08-04")
    _aula_dada(turma_id, "2026-08-11")

    resultado = atraso.avaliar_atraso(turma_id, hoje=datetime.date(2026, 8, 12))

    assert resultado["atrasado"] is False
    assert resultado["dados"] == 2
    assert resultado["previstos_ate_hoje"] == 2


def test_atraso_de_duas_aulas_dispara(banco_temporario):
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B", "C", "D"])
    # Tres aulas previstas ate' 18/08, nenhuma dada.

    resultado = atraso.avaliar_atraso(turma_id, hoje=datetime.date(2026, 8, 19))

    assert resultado["atrasado"] is True
    assert resultado["aulas_de_diferenca"] == 3


def test_uma_aula_de_diferenca_nao_dispara(banco_temporario):
    """1 aula e' ruido: bastam um feriado nao cadastrado ou uma aula que rendeu
    menos. Alerta que dispara toda semana vira barulho que o professor aprende
    a ignorar."""
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B", "C", "D"])
    _aula_dada(turma_id, "2026-08-04")

    resultado = atraso.avaliar_atraso(turma_id, hoje=datetime.date(2026, 8, 12))

    assert resultado["aulas_de_diferenca"] == 1
    assert resultado["atrasado"] is False


# --- Honestidade da conta ----------------------------------------------------

def test_aula_sem_conteudo_registrado_nao_conta_como_dada(banco_temporario):
    """Ela ACONTECEU — so' nao sabemos o que foi dado nela.

    Contar como conteudo dado faria o professor parecer mais adiantado do que
    esta, e o alerta perderia o sentido.
    """
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B", "C", "D"])
    _aula_dada(turma_id, "2026-08-04", com_conteudo=False)
    _aula_dada(turma_id, "2026-08-11", com_conteudo=False)
    _aula_dada(turma_id, "2026-08-18", com_conteudo=False)

    resultado = atraso.avaliar_atraso(turma_id, hoje=datetime.date(2026, 8, 19))

    assert resultado["dados"] == 0
    assert resultado["aulas_que_aconteceram"] == 3, "elas aconteceram de verdade"


def test_aulas_que_aconteceram_entram_no_ritmo(banco_temporario):
    """O ritmo e' conteudo por aula REAL, nao por aula planejada."""
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B", "C", "D"])
    _aula_dada(turma_id, "2026-08-04", com_conteudo=True)
    _aula_dada(turma_id, "2026-08-11", com_conteudo=False)

    resultado = atraso.avaliar_atraso(turma_id, hoje=datetime.date(2026, 8, 12))

    assert resultado["ritmo_por_aula"] == 0.5  # 1 conteudo em 2 aulas


def test_sem_nenhuma_aula_nao_projeta_ritmo(banco_temporario):
    """Chutar 1,0 faria o alerta afirmar coisas sobre um bimestre que nem
    comecou."""
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B"])

    resultado = atraso.avaliar_atraso(turma_id, hoje=datetime.date(2026, 8, 2))

    assert resultado["ritmo_por_aula"] is None
    assert resultado["conteudos_que_devem_sobrar"] is None


def test_item_sem_data_nao_conta_como_atraso(banco_temporario):
    """Ele ja' esta contado como "nao cabe" pela F9 — somar aqui contaria o
    mesmo problema duas vezes."""
    turma_id = _turma_com_grade()
    # 4 aulas em agosto, 6 conteudos: dois ficam sem data.
    cronograma.salvar_cronograma(
        turma_id, INICIO, FIM, ["A", "B", "C", "D", "E", "F"]
    )
    for data in ("2026-08-04", "2026-08-11", "2026-08-18", "2026-08-25"):
        _aula_dada(turma_id, data)

    resultado = atraso.avaliar_atraso(turma_id, hoje=datetime.date(2026, 8, 26))

    assert resultado["previstos_ate_hoje"] == 4, "so' os 4 com data"
    assert resultado["atrasado"] is False


def test_projeta_o_que_deve_sobrar_no_ritmo_atual(banco_temporario):
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B", "C", "D"])
    # Duas aulas aconteceram, so' uma com conteudo: ritmo 0,5.
    _aula_dada(turma_id, "2026-08-04", com_conteudo=True)
    _aula_dada(turma_id, "2026-08-11", com_conteudo=False)

    resultado = atraso.avaliar_atraso(turma_id, hoje=datetime.date(2026, 8, 12))

    # Faltam 3 conteudos, restam 2 aulas a 0,5 = 1 conteudo. Devem sobrar 2.
    assert resultado["conteudos_que_devem_sobrar"] == 2


def test_professor_adiantado_nao_e_alertado(banco_temporario):
    """Deu mais do que estava previsto ate' hoje: nada de alerta.

    A mensagem cai no "em dia" — `diferenca` negativa nao vira "voce esta -1
    aula atras", que seria ininteligivel. Adiantar-se nao e' desvio a corrigir.
    """
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B", "C", "D"])
    _aula_dada(turma_id, "2026-08-04")
    _aula_dada(turma_id, "2026-08-11")

    # Em 05/08 so' UMA aula estava prevista, mas duas foram dadas.
    resultado = atraso.avaliar_atraso(turma_id, hoje=datetime.date(2026, 8, 5))

    assert resultado["atrasado"] is False
    assert resultado["aulas_de_diferenca"] == 0, "nunca negativo"
    assert "em dia" in resultado["mensagem"]


# --- A trava contra vigilancia -----------------------------------------------

def test_a_mensagem_informa_e_nao_cobra(banco_temporario):
    """Sem "voce deveria", sem "atencao", sem exclamacao.

    O app conhece o calendario; quem conhece a turma e' o professor.
    """
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B", "C", "D"])

    resultado = atraso.avaliar_atraso(turma_id, hoje=datetime.date(2026, 8, 19))

    mensagem = resultado["mensagem"].lower()
    for proibido in ("deveria", "atenção!", "urgente", "precisa correr", "!"):
        assert proibido not in mensagem, f"mensagem nao pode cobrar: {proibido!r}"


def test_nao_existe_funcao_de_comparacao_entre_turmas(banco_temporario):
    """Este alerta e' recado do app PARA O PROFESSOR.

    Nunca vai pra coordenacao, nunca vira ranking, nunca compara professores. O
    PRODUCT.md proibe usar dado individual pra pressionar professores, e um
    "professor atrasado" numa tela de coordenacao e' exatamente isso — foi por
    essa razao que a F5 foi cortada do lote.

    Teste de DESENHO: falha se alguem adicionar a funcao mais tarde.
    """
    suspeitos = [
        nome
        for nome in dir(atraso)
        if any(
            palavra in nome.lower()
            for palavra in ("coordenacao", "ranking", "comparar_turmas", "todas_turmas")
        )
    ]
    assert suspeitos == [], (
        f"atraso.py nao pode expor comparacao entre turmas/professores: {suspeitos}"
    )


def test_avaliar_recebe_UMA_turma_por_vez(banco_temporario):
    """A assinatura exige turma_id. Nao ha caminho pra "avalie todas".

    E' o que impede a feature de virar painel de produtividade docente.
    """
    import inspect

    parametros = list(inspect.signature(atraso.avaliar_atraso).parameters)
    assert parametros[0] == "turma_id"
