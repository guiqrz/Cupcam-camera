"""Testes do cronograma do bimestre (feature F9).

O teste mais importante do arquivo e' o do DIA DA SEMANA: este projeto usa a
convencao do SQLite (0 = domingo) e o Python usa 0 = segunda. Trocar as duas
desloca o bimestre inteiro em um dia, e o erro so' apareceria quando alguem
conferisse uma data na mao.

O segundo mais importante e' o que exige conteudo excedente ficar SEM DATA em
vez de ser empilhado: e' assim que o professor descobre em fevereiro que o
bimestre nao cabe, em vez de descobrir em novembro.
"""

import datetime

import pytest

import cupcam.persistencia.banco as banco
from cupcam.gestao import cronograma


def _turma_com_grade(dias_semana=(2,), hora="08:00"):
    """Turma com uma aula por dia da semana informado.

    dias_semana usa a convencao do PROJETO: 0 = domingo, 2 = terca.
    """
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("32TB - Biologia", "sala_32A"),
        ).lastrowid
        for dia in dias_semana:
            conn.execute(
                "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) "
                "VALUES (?, ?, ?, ?)",
                (turma_id, dia, hora, "08:50"),
            )
    return turma_id


# --- O calendario ------------------------------------------------------------

def test_conversao_de_dia_da_semana(banco_temporario):
    """O projeto usa 0 = DOMINGO (SQLite). O Python usa 0 = SEGUNDA.

    Se esta conversao inverter, todo cronograma sai deslocado em um dia.
    """
    # 23/08/2026 e' domingo, 24 e' segunda, 29 e' sabado.
    assert cronograma._dia_semana_do_projeto(datetime.date(2026, 8, 23)) == 0
    assert cronograma._dia_semana_do_projeto(datetime.date(2026, 8, 24)) == 1
    assert cronograma._dia_semana_do_projeto(datetime.date(2026, 8, 29)) == 6


def test_projeta_as_datas_da_grade_semanal(banco_temporario):
    """Turma com aula na terca: agosto/2026 tem 4 tercas."""
    turma_id = _turma_com_grade(dias_semana=(2,))

    datas = cronograma.datas_das_aulas(turma_id, "2026-08-01", "2026-08-31")

    assert len(datas) == 4
    for item in datas:
        dia = datetime.date.fromisoformat(item["data"])
        assert dia.weekday() == 1, "todas tem que cair numa terca"


def test_duas_aulas_por_semana_dobram_as_datas(banco_temporario):
    turma_id = _turma_com_grade(dias_semana=(2, 4))  # terca e quinta

    datas = cronograma.datas_das_aulas(turma_id, "2026-08-01", "2026-08-31")

    # agosto/2026: 4 tercas + 4 quintas
    assert len(datas) == 8


def test_excecao_tira_a_data_do_periodo(banco_temporario):
    """Feriado e semana de prova nao contam como aula."""
    turma_id = _turma_com_grade(dias_semana=(2,))

    todas = cronograma.datas_das_aulas(turma_id, "2026-08-01", "2026-08-31")
    com_feriado = cronograma.datas_das_aulas(
        turma_id, "2026-08-01", "2026-08-31", excecoes=["2026-08-04"]
    )

    assert len(com_feriado) == len(todas) - 1
    assert "2026-08-04" not in [item["data"] for item in com_feriado]


def test_turma_sem_grade_devolve_lista_vazia(banco_temporario):
    """Turma pode nascer sem grade — nao e' erro."""
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("Sem grade", "sala_99Z"),
        ).lastrowid

    assert cronograma.datas_das_aulas(turma_id, "2026-08-01", "2026-08-31") == []


def test_fim_antes_do_inicio_e_recusado(banco_temporario):
    turma_id = _turma_com_grade()

    with pytest.raises(cronograma.CronogramaInvalidoError):
        cronograma.datas_das_aulas(turma_id, "2026-08-31", "2026-08-01")


def test_data_malformada_e_recusada(banco_temporario):
    turma_id = _turma_com_grade()

    with pytest.raises(cronograma.CronogramaInvalidoError):
        cronograma.datas_das_aulas(turma_id, "01/08/2026", "2026-08-31")


# --- A distribuicao ----------------------------------------------------------

def test_um_conteudo_por_aula(banco_temporario):
    turma_id = _turma_com_grade(dias_semana=(2,))

    previa = cronograma.montar_cronograma(
        turma_id, "2026-08-01", "2026-08-31", ["A", "B", "C"]
    )

    assert previa["conteudos"] == 3
    assert previa["aulas_disponiveis"] == 4
    assert [item["titulo"] for item in previa["itens"]] == ["A", "B", "C"]
    assert all(item["data"] for item in previa["itens"])


def test_conteudo_excedente_fica_SEM_data(banco_temporario):
    """O segundo teste mais importante do arquivo.

    Empilhar dois conteudos na mesma aula esconderia o problema ate' novembro.
    Deixar sem data faz o professor ver em fevereiro que o bimestre nao cabe.
    """
    turma_id = _turma_com_grade(dias_semana=(2,))  # 4 aulas em agosto

    previa = cronograma.montar_cronograma(
        turma_id, "2026-08-01", "2026-08-31", ["A", "B", "C", "D", "E", "F"]
    )

    assert previa["cabe"] is False
    assert previa["conteudos_sem_data"] == 2
    sem_data = [item["titulo"] for item in previa["itens"] if item["data"] is None]
    assert sem_data == ["E", "F"]


def test_varios_tempos_no_mesmo_dia_contam_como_UM_encontro(banco_temporario):
    """Defeito real, visto contra o banco de producao em 24/08/2026.

    A turma 7 tem CINCO aulas na mesma segunda (07:00, 07:45, 08:30, 10:25,
    11:50) — sao os tempos do dia, nao dias diferentes. Distribuindo um
    conteudo por SLOT, os quatro conteudos de um bimestre caiam todos em 03/08,
    e a F11 respondia "nao ha proxima aula" porque tudo ja' tinha passado.

    O professor planeja por DIA de encontro ("na segunda dou genetica"), nao
    por horario.
    """
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("Turma com 3 tempos", "sala_32A"),
        ).lastrowid
        for hora in ("07:00", "07:45", "08:30"):
            conn.execute(
                "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) "
                "VALUES (?, ?, ?, ?)",
                (turma_id, 2, hora, "08:50"),
            )

    previa = cronograma.montar_cronograma(
        turma_id, "2026-08-01", "2026-08-31", ["A", "B", "C", "D"]
    )

    # 4 tercas em agosto = 4 encontros, mesmo com 3 tempos em cada.
    assert previa["aulas_disponiveis"] == 4
    datas = [item["data"] for item in previa["itens"]]
    assert len(set(datas)) == 4, "cada conteudo num dia diferente"


def test_aulas_sobrando_sao_contadas(banco_temporario):
    """Espaco livre tambem e' informacao: da' pra revisao, prova, recuperacao."""
    turma_id = _turma_com_grade(dias_semana=(2,))

    previa = cronograma.montar_cronograma(
        turma_id, "2026-08-01", "2026-08-31", ["A"]
    )

    assert previa["cabe"] is True
    assert previa["aulas_sobrando"] == 3


def test_feriado_reduz_o_que_cabe(banco_temporario):
    """O ponto da feature: o professor planeja 4 e descobre que so' cabem 2."""
    turma_id = _turma_com_grade(dias_semana=(2,))

    previa = cronograma.montar_cronograma(
        turma_id,
        "2026-08-01",
        "2026-08-31",
        ["A", "B", "C", "D"],
        excecoes=["2026-08-11", "2026-08-18"],
    )

    assert previa["aulas_disponiveis"] == 2
    assert previa["cabe"] is False
    assert previa["conteudos_sem_data"] == 2


def test_sem_conteudo_nenhum_e_recusado(banco_temporario):
    turma_id = _turma_com_grade()

    with pytest.raises(cronograma.CronogramaInvalidoError):
        cronograma.montar_cronograma(turma_id, "2026-08-01", "2026-08-31", [])


def test_conteudos_so_com_espaco_sao_recusados(banco_temporario):
    turma_id = _turma_com_grade()

    with pytest.raises(cronograma.CronogramaInvalidoError):
        cronograma.montar_cronograma(turma_id, "2026-08-01", "2026-08-31", ["  ", ""])


def test_lista_gigante_e_recusada(banco_temporario):
    """Colar um PDF inteiro por engano nao pode criar mil linhas."""
    turma_id = _turma_com_grade()
    itens = [f"item {i}" for i in range(cronograma.LIMITE_DE_ITENS + 1)]

    with pytest.raises(cronograma.CronogramaInvalidoError):
        cronograma.montar_cronograma(turma_id, "2026-08-01", "2026-08-31", itens)


def test_turma_inexistente_levanta(banco_temporario):
    with pytest.raises(cronograma.TurmaInexistenteError):
        cronograma.montar_cronograma(9999, "2026-08-01", "2026-08-31", ["A"])


def test_montar_nao_grava_nada(banco_temporario):
    """Previa e' previa: o professor ve antes de salvar."""
    turma_id = _turma_com_grade()
    cronograma.montar_cronograma(turma_id, "2026-08-01", "2026-08-31", ["A"])

    assert cronograma.buscar_cronograma(turma_id) is None


# --- Persistencia ------------------------------------------------------------

def test_salvar_e_buscar(banco_temporario):
    turma_id = _turma_com_grade(dias_semana=(2,))

    cronograma.salvar_cronograma(
        turma_id, "2026-08-01", "2026-08-31", ["A", "B"], periodo="3º bimestre"
    )
    salvo = cronograma.buscar_cronograma(turma_id)

    assert salvo["periodo"] == "3º bimestre"
    assert [item["titulo"] for item in salvo["itens"]] == ["A", "B"]
    assert salvo["cabe"] is True


def test_salvar_de_novo_substitui_o_mesmo_periodo(banco_temporario):
    """Dois cronogramas ativos fariam a F10 nao saber contra qual comparar."""
    turma_id = _turma_com_grade(dias_semana=(2,))
    cronograma.salvar_cronograma(turma_id, "2026-08-01", "2026-08-31", ["velho"])

    cronograma.salvar_cronograma(turma_id, "2026-08-01", "2026-08-31", ["novo"])

    salvo = cronograma.buscar_cronograma(turma_id)
    assert [item["titulo"] for item in salvo["itens"]] == ["novo"]


def test_periodos_diferentes_convivem(banco_temporario):
    turma_id = _turma_com_grade(dias_semana=(2,))
    cronograma.salvar_cronograma(turma_id, "2026-08-01", "2026-08-31", ["ago"])
    cronograma.salvar_cronograma(turma_id, "2026-09-01", "2026-09-30", ["set"])

    agosto = cronograma.buscar_cronograma(turma_id, "2026-08-01", "2026-08-31")
    setembro = cronograma.buscar_cronograma(turma_id, "2026-09-01", "2026-09-30")

    assert [i["titulo"] for i in agosto["itens"]] == ["ago"]
    assert [i["titulo"] for i in setembro["itens"]] == ["set"]


def test_buscar_sem_periodo_traz_o_mais_recente(banco_temporario):
    turma_id = _turma_com_grade(dias_semana=(2,))
    cronograma.salvar_cronograma(turma_id, "2026-08-01", "2026-08-31", ["ago"])
    cronograma.salvar_cronograma(turma_id, "2026-09-01", "2026-09-30", ["set"])

    assert [i["titulo"] for i in cronograma.buscar_cronograma(turma_id)["itens"]] == ["set"]


def test_turma_sem_cronograma_devolve_none(banco_temporario):
    """Caso normal antes do primeiro cronograma, nao erro."""
    turma_id = _turma_com_grade()

    assert cronograma.buscar_cronograma(turma_id) is None


def test_excecoes_ficam_guardadas(banco_temporario):
    turma_id = _turma_com_grade(dias_semana=(2,))

    cronograma.salvar_cronograma(
        turma_id, "2026-08-01", "2026-08-31", ["A"], excecoes=["2026-08-11"]
    )

    assert cronograma.buscar_cronograma(turma_id)["excecoes"] == ["2026-08-11"]


def test_remover_cronograma(banco_temporario):
    turma_id = _turma_com_grade(dias_semana=(2,))
    cronograma.salvar_cronograma(turma_id, "2026-08-01", "2026-08-31", ["A"])

    assert cronograma.remover_cronograma(turma_id, "2026-08-01", "2026-08-31") is True
    assert cronograma.remover_cronograma(turma_id, "2026-08-01", "2026-08-31") is False
    assert cronograma.buscar_cronograma(turma_id) is None


def test_apagar_a_turma_leva_o_cronograma(banco_temporario):
    turma_id = _turma_com_grade(dias_semana=(2,))
    cronograma.salvar_cronograma(turma_id, "2026-08-01", "2026-08-31", ["A"])

    with banco.get_connection() as conn:
        conn.execute("DELETE FROM aulas WHERE turma_id = ?", (turma_id,))
        conn.execute("DELETE FROM turmas WHERE id = ?", (turma_id,))

    with banco.get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM cronogramas WHERE turma_id = ?", (turma_id,)
        ).fetchone()[0] == 0


def test_apagar_aula_da_grade_nao_apaga_o_conteudo(banco_temporario):
    """O conteudo planejado precisa reaparecer como "sem data" pro professor
    remanejar — nao pode sumir junto com a aula."""
    turma_id = _turma_com_grade(dias_semana=(2,))
    cronograma.salvar_cronograma(turma_id, "2026-08-01", "2026-08-31", ["A"])

    with banco.get_connection() as conn:
        conn.execute("DELETE FROM aulas WHERE turma_id = ?", (turma_id,))

    salvo = cronograma.buscar_cronograma(turma_id)
    assert [item["titulo"] for item in salvo["itens"]] == ["A"]
    assert salvo["itens"][0]["aula_id"] is None
