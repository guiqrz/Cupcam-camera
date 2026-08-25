"""Testes da sugestao da proxima aula (F11) e da semana (F12).

O teste mais importante do arquivo e' o que exige None SEM CRONOGRAMA: gerar
sugestao sem plano cairia exatamente no cenario que a trava do
ia/continuidade.py existe pra impedir — o modelo inventando a sequencia
pedagogica que "deveria" vir depois.
"""

import datetime
import json

import pytest

import cupcam.persistencia.banco as banco
from cupcam.gestao import cronograma, semana
from cupcam.ia import proxima_aula


@pytest.fixture(autouse=True)
def chave_no_ambiente(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")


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


def _aula_dada(turma_id, data, resumo="Falou de mitose.", ate_onde="Parou na anáfase."):
    with banco.get_connection() as conn:
        sessao_id = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, f"{data} 08:00:00", f"{data} 08:50:00"),
        ).lastrowid
        conn.execute(
            """INSERT INTO conteudos_aula
               (sessao_id, topicos_json, resumo, ate_onde, fonte, modelo, gerado_em)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (sessao_id, json.dumps(["mitose"]), resumo, ate_onde, "transcricao", "m",
             f"{data} 09:00:00"),
        )
    return sessao_id


def _capturador(texto="Na próxima aula você vai tratar de meiose."):
    capturado = {}

    def enviar(prompt, modelo, chave, arquivos=None):
        capturado["prompt"] = prompt
        return texto

    return enviar, capturado


INICIO, FIM = "2026-08-01", "2026-08-31"


# --- F11: a trava invertida --------------------------------------------------

def test_sem_cronograma_nao_sugere_nada(banco_temporario):
    """O teste mais importante do arquivo.

    Sem plano, o modelo teria que ADIVINHAR o que vem depois — exatamente o que
    a trava do continuidade.py existe pra impedir. A F11 so' e' segura porque
    LE o que o professor escreveu.
    """
    turma_id = _turma_com_grade()
    chamou = []

    resultado = proxima_aula.sugerir_proxima_aula(
        turma_id, enviar=lambda *a, **k: chamou.append(a)
    )

    assert resultado is None
    assert chamou == [], "nem chamou o modelo"


def test_sugere_o_conteudo_que_o_professor_planejou(banco_temporario):
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["Mitose", "Meiose", "Genética"])

    enviar, capturado = _capturador()
    resultado = proxima_aula.sugerir_proxima_aula(
        turma_id, hoje=datetime.date(2026, 8, 5), enviar=enviar
    )

    # Em 05/08 a proxima aula com data e' 11/08 (segunda terca do mes).
    assert resultado["tem_proxima"] is True
    assert resultado["conteudo_planejado"] == "Meiose"
    assert "Meiose" in capturado["prompt"]


def test_o_prompt_proibe_escolher_outro_assunto(banco_temporario):
    """O planejado entra como FATO, nao como pergunta."""
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["Mitose", "Meiose"])

    enviar, capturado = _capturador()
    proxima_aula.sugerir_proxima_aula(
        turma_id, hoje=datetime.date(2026, 8, 5), enviar=enviar
    )

    # Compara sem quebra de linha: o prompt e' montado por juncao de pedacos, e
    # onde a linha quebra e' detalhe de formatacao, nao de conteudo. Afirmar
    # sobre a quebra faria o teste cair a cada reformatacao do texto.
    prompt = " ".join(capturado["prompt"].split())
    assert "JÁ ESTÁ DECIDIDO" in prompt
    assert "não sugere outro" in prompt
    assert "nem completa a sequência com o que costuma vir depois" in prompt


def test_o_prompt_pede_sugestao_e_nao_ordem(banco_temporario):
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B"])

    enviar, capturado = _capturador()
    proxima_aula.sugerir_proxima_aula(
        turma_id, hoje=datetime.date(2026, 8, 5), enviar=enviar
    )

    prompt = " ".join(capturado["prompt"].split())
    assert "SUGESTÃO" in prompt
    assert "nunca como ordem ou obrigação" in prompt
    assert "NÃO avalie o professor" in prompt


def test_periodo_acabado_devolve_sem_proxima(banco_temporario):
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A"])

    resultado = proxima_aula.sugerir_proxima_aula(
        turma_id, hoje=datetime.date(2026, 12, 1), enviar=lambda *a, **k: "nunca"
    )

    assert resultado["tem_proxima"] is False


def test_ultima_aula_sem_conteudo_e_declarada(banco_temporario):
    """Sem isso o modelo inventaria o que foi dado na aula anterior."""
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B"])
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, "2026-08-04 08:00:00", "2026-08-04 08:50:00"),
        )

    enviar, capturado = _capturador()
    proxima_aula.sugerir_proxima_aula(
        turma_id, hoje=datetime.date(2026, 8, 5), enviar=enviar
    )

    prompt = " ".join(capturado["prompt"].split())
    assert "não teve conteúdo registrado" in prompt


def test_usa_a_ultima_aula_quando_ha_registro(banco_temporario):
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B"])
    _aula_dada(turma_id, "2026-08-04")

    enviar, capturado = _capturador()
    proxima_aula.sugerir_proxima_aula(
        turma_id, hoje=datetime.date(2026, 8, 5), enviar=enviar
    )

    assert "Parou na anáfase." in capturado["prompt"]


def test_falha_da_api_nao_vaza_o_erro_cru(banco_temporario):
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B"])

    def quebrado(prompt, modelo, chave, arquivos=None):
        raise RuntimeError("429 quota exceeded")

    with pytest.raises(proxima_aula.ErroDeSugestao) as capturado:
        proxima_aula.sugerir_proxima_aula(
            turma_id, hoje=datetime.date(2026, 8, 5), enviar=quebrado
        )

    assert "429" not in str(capturado.value)


def test_o_prompt_proibe_citar_aluno(banco_temporario):
    turma_id = _turma_com_grade()
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B"])

    enviar, capturado = _capturador()
    proxima_aula.sugerir_proxima_aula(
        turma_id, hoje=datetime.date(2026, 8, 5), enviar=enviar
    )

    prompt = " ".join(capturado["prompt"].split())
    assert "NÃO cite nenhum aluno" in prompt


# --- F12: a semana -----------------------------------------------------------

def test_semana_comeca_na_segunda(banco_temporario):
    """Semana escolar. Quem abre no domingo a noite quer ver a semana que
    COMECA, nao a que esta acabando."""
    _turma_com_grade()

    # 2026-08-26 e' uma quarta.
    resultado = semana.montar_semana(referencia=datetime.date(2026, 8, 26))

    assert resultado["inicio"] == "2026-08-24"  # segunda
    assert resultado["fim"] == "2026-08-30"  # domingo


def test_semana_traz_sete_dias_mesmo_sem_aula(banco_temporario):
    _turma_com_grade(dias_semana=(2,))

    resultado = semana.montar_semana(referencia=datetime.date(2026, 8, 26))

    assert len(resultado["dias"]) == 7
    com_aula = [dia for dia in resultado["dias"] if dia["aulas"]]
    assert len(com_aula) == 1


def test_aula_aparece_no_dia_certo(banco_temporario):
    """Convencao do projeto: 2 = terca."""
    _turma_com_grade(dias_semana=(2,))

    resultado = semana.montar_semana(referencia=datetime.date(2026, 8, 26))

    dia = next(dia for dia in resultado["dias"] if dia["aulas"])
    assert dia["data"] == "2026-08-25"  # a terca daquela semana
    assert dia["rotulo"] == "terça-feira"


def test_conteudo_previsto_do_cronograma_aparece(banco_temporario):
    turma_id = _turma_com_grade(dias_semana=(2,))
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B", "C", "D"])

    resultado = semana.montar_semana(referencia=datetime.date(2026, 8, 26))

    aula = next(dia for dia in resultado["dias"] if dia["aulas"])["aulas"][0]
    assert aula["conteudo_previsto"] is not None


def test_aponta_aula_planejada_sem_material(banco_temporario):
    """O buraco que a feature existe pra mostrar."""
    turma_id = _turma_com_grade(dias_semana=(2,))
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B", "C", "D"])

    resultado = semana.montar_semana(referencia=datetime.date(2026, 8, 26))

    assert resultado["aulas_sem_material"] == 1
    assert resultado["pendencias"][0]["conteudo_previsto"] is not None


def test_aula_com_plano_nao_conta_como_pendencia(banco_temporario):
    turma_id = _turma_com_grade(dias_semana=(2,))
    cronograma.salvar_cronograma(turma_id, INICIO, FIM, ["A", "B", "C", "D"])
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE aulas SET plano = ? WHERE turma_id = ?",
            ("começar pelo experimento", turma_id),
        )

    resultado = semana.montar_semana(referencia=datetime.date(2026, 8, 26))

    assert resultado["aulas_sem_material"] == 0


def test_aula_sem_conteudo_previsto_nao_e_pendencia(banco_temporario):
    """Sem nada planejado, nao ha material faltando — so' aula livre."""
    _turma_com_grade(dias_semana=(2,))

    resultado = semana.montar_semana(referencia=datetime.date(2026, 8, 26))

    assert resultado["aulas_sem_material"] == 0


def test_filtra_por_turma(banco_temporario):
    turma_a = _turma_com_grade(dias_semana=(2,))
    with banco.get_connection() as conn:
        turma_b = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", ("Outra", "sala_B")
        ).lastrowid
        conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) "
            "VALUES (?, ?, ?, ?)",
            (turma_b, 3, "10:00", "10:50"),
        )

    todas = semana.montar_semana(referencia=datetime.date(2026, 8, 26))
    so_a = semana.montar_semana(turma_id=turma_a, referencia=datetime.date(2026, 8, 26))

    assert todas["total_de_aulas"] == 2
    assert so_a["total_de_aulas"] == 1


def test_marca_o_dia_de_hoje(banco_temporario):
    _turma_com_grade()

    resultado = semana.montar_semana(referencia=datetime.date(2026, 8, 26))

    hoje = [dia for dia in resultado["dias"] if dia["e_hoje"]]
    assert len(hoje) == 1
    assert hoje[0]["data"] == "2026-08-26"
