"""Testes dos insights da Fase 8 (Frente B).

Usam a fixture banco_temporario (conftest) — insights.py chama as funcoes de
banco via get_connection(), que le banco.DB_PATH no momento da chamada, entao o
monkeypatch de DB_PATH feito pela fixture vale automaticamente aqui.
"""

import json

import pytest

import cupcam.analytics.insights as insights
import cupcam.persistencia.banco as banco


# --- Helpers de montagem do banco --------------------------------------------

def _criar_turma(nome="32TB - Biologia", sala_id="sala_32A"):
    """Turma e' so' identidade agora (nome + sala) — a agenda vive em `aulas`.

    O dia da semana das faltas NAO vem da turma: presenca_padrao deriva ele do
    strftime('%w', sessoes.iniciada_em) (ver analytics/insights.py), entao os
    testes de faltas_por_dia_semana continuam valendo sem dia na turma.
    """
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            (nome, sala_id),
        )
        return cursor.lastrowid


def _criar_aluno(ra, nome, turma_id):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", (ra, nome, turma_id)
        )


def _criar_sessao(turma_id, iniciada_em, encerrada_em):
    """Cria uma sessao ja com iniciada_em/encerrada_em explicitos (controle de tempo)."""
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, iniciada_em, encerrada_em),
        )
        return cursor.lastrowid


def _marcar_chamada(sessao_id, aluno_ra, presente):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO chamada (sessao_id, aluno_ra, presente) VALUES (?, ?, ?)",
            (sessao_id, aluno_ra, presente),
        )


def _inserir_leitura(sala_id, registrado_em, percentuais, media_pessoas=2.0):
    with banco.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame, percentuais_json)
            VALUES (?, ?, ?, ?)
            """,
            (sala_id, registrado_em, media_pessoas, json.dumps(percentuais)),
        )


def _ler_insights(sessao_id=None):
    """Devolve {tipo: payload_dict} dos insights gravados (opcionalmente de uma sessao)."""
    with banco.get_connection() as conn:
        if sessao_id is None:
            linhas = conn.execute("SELECT tipo, payload_json FROM insights").fetchall()
        else:
            linhas = conn.execute(
                "SELECT tipo, payload_json FROM insights WHERE sessao_id = ?", (sessao_id,)
            ).fetchall()
    return {linha["tipo"]: json.loads(linha["payload_json"]) for linha in linhas}


def _minuto(base_hora, minuto, segundo=0):
    """Monta um timestamp "2026-07-10 08:MM:SS" a partir de um minuto/segundo."""
    return f"2026-07-10 {base_hora}:{minuto:02d}:{segundo:02d}"


# --- Funcoes auxiliares puras ------------------------------------------------

def test_desatencao_total_soma_desatento_e_celular():
    assert insights._desatencao_total({"atento": 0.7, "desatento": 0.2, "usando_celular": 0.1}) == pytest.approx(0.3)
    assert insights._desatencao_total({"atento": 1.0}) == 0.0
    assert insights._desatencao_total({}) == 0.0
    assert insights._desatencao_total(None) == 0.0


def test_minuto_da_aula_conta_do_inicio():
    assert insights._minuto_da_aula("2026-07-10 08:03:40", "2026-07-10 08:00:00") == 3
    assert insights._minuto_da_aula("2026-07-10 08:00:30", "2026-07-10 08:00:00") == 0
    assert insights._minuto_da_aula("2026-07-10 09:00:00", "2026-07-10 08:00:00") == 60


def test_janelas_de_queda_detecta_so_quando_sustentada():
    # Serie curta acima do limiar (3 leituras) nao dispara com minimo=5.
    serie_curta = [(i, 0.8) for i in range(3)]
    assert insights._janelas_de_queda(serie_curta, 0.5, 5) == []

    # Serie longa o bastante dispara e reporta inicio/fim/pico corretos.
    serie_longa = [(i, 0.6) for i in range(5)]
    serie_longa[2] = (2, 0.9)  # pico no meio
    janelas = insights._janelas_de_queda(serie_longa, 0.5, 5)
    assert len(janelas) == 1
    assert janelas[0]["minuto_inicio"] == 0
    assert janelas[0]["minuto_fim"] == 4
    assert janelas[0]["pico"] == pytest.approx(0.9)


def test_janelas_de_queda_quebra_sequencia_reinicia_contagem():
    # 3 acima, 1 abaixo, 3 acima — com minimo=4, nenhuma janela isolada e' longa o bastante.
    serie = [(0, 0.6), (1, 0.6), (2, 0.6), (3, 0.1), (4, 0.6), (5, 0.6), (6, 0.6)]
    assert insights._janelas_de_queda(serie, 0.5, 4) == []


# --- gerar_insights_da_sessao: casos de contorno -----------------------------

def test_sessao_inexistente_levanta_valueerror(banco_temporario):
    with pytest.raises(ValueError):
        insights.gerar_insights_da_sessao(9999)


def test_sessao_sem_leituras_grava_so_presenca(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("32TB-01", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 09:00:00")
    _marcar_chamada(sessao_id, "32TB-01", presente=1)

    tipos = insights.gerar_insights_da_sessao(sessao_id)

    assert tipos == ["presenca_padrao"]
    gravados = _ler_insights(sessao_id)
    assert set(gravados) == {"presenca_padrao"}


# --- resumo_sessao -----------------------------------------------------------

def test_resumo_calcula_medias_e_pico_no_minuto_certo(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, _minuto("08", 0), _minuto("09", 0))

    # 3 leituras: minutos 0, 5 e 10. Pico de desatencao no minuto 5.
    _inserir_leitura("sala_32A", _minuto("08", 0), {"atento": 0.8, "desatento": 0.2}, media_pessoas=2.0)
    _inserir_leitura("sala_32A", _minuto("08", 5), {"atento": 0.2, "desatento": 0.5, "usando_celular": 0.3}, media_pessoas=4.0)
    _inserir_leitura("sala_32A", _minuto("08", 10), {"atento": 0.6, "desatento": 0.4}, media_pessoas=3.0)

    insights.gerar_insights_da_sessao(sessao_id)
    resumo = _ler_insights(sessao_id)["resumo_sessao"]

    # atento: (0.8 + 0.2 + 0.6) / 3 = 0.5333...
    assert resumo["percentuais_medios"]["atento"] == pytest.approx(0.5333, abs=1e-3)
    # desatencao media = media(0.2, 0.8, 0.4) = 0.4666...
    assert resumo["desatencao_media"] == pytest.approx(0.4667, abs=1e-3)
    # media de pessoas = (2 + 4 + 3) / 3 = 3.0
    assert resumo["media_pessoas_por_frame"] == pytest.approx(3.0)
    # pico de desatencao = 0.8 no minuto 5
    assert resumo["pico_desatencao"] == pytest.approx(0.8)
    assert resumo["minuto_pico_desatencao"] == 5
    assert resumo["total_leituras"] == 3


# --- queda_atencao + recomendacao --------------------------------------------

def test_queda_detectada_gera_recomendacao_por_janela(banco_temporario, monkeypatch):
    # minimo baixo pra montar uma janela sustentada com poucas leituras no teste.
    monkeypatch.setattr(insights, "LEITURAS_MINIMAS_QUEDA", 3)

    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, _minuto("08", 0), _minuto("09", 0))

    # 4 leituras seguidas com desatencao alta (>= 0.5), no minuto 10-13.
    for i in range(4):
        _inserir_leitura(
            "sala_32A", _minuto("08", 10, i), {"atento": 0.2, "desatento": 0.8}
        )

    insights.gerar_insights_da_sessao(sessao_id)
    gravados = _ler_insights(sessao_id)

    janelas = gravados["queda_atencao"]["janelas"]
    assert len(janelas) == 1
    assert janelas[0]["minuto_inicio"] == 10

    recomendacoes = gravados["recomendacao"]["recomendacoes"]
    assert any("~10min" in r for r in recomendacoes)
    assert gravados["recomendacao"]["baseado_em"] == "dados coletivos e anônimos da turma"
    assert gravados["queda_atencao"]["baseado_em"] == "dados coletivos e anônimos da turma"


def _janelas(*minutos):
    return {"janelas": [{"minuto_inicio": m, "minuto_fim": m + 3, "pico": 0.8} for m in minutos]}


_RESUMO_BAIXO = {"desatencao_media": 0.1}


def test_varias_quedas_viram_uma_recomendacao_so_sem_minuto_repetido():
    # Visto no relatorio real (01/10/2026): a MESMA frase saia 3 vezes, uma
    # por janela, inclusive duas com "~15min".
    recomendacoes = insights._gerar_recomendacao(_RESUMO_BAIXO, _janelas(15, 15, 21))["recomendacoes"]

    assert len(recomendacoes) == 1
    assert recomendacoes[0].startswith("Quedas de atenção sustentadas aos ~15 e ~21min.")
    assert recomendacoes[0].count("Ruhl") == 1


def test_tres_quedas_listadas_com_virgula_e_e():
    recomendacao = insights._gerar_recomendacao(_RESUMO_BAIXO, _janelas(10, 20, 30))["recomendacoes"][0]
    assert recomendacao.startswith("Quedas de atenção sustentadas aos ~10, ~20 e ~30min.")


def test_uma_queda_continua_no_singular():
    recomendacao = insights._gerar_recomendacao(_RESUMO_BAIXO, _janelas(15))["recomendacoes"][0]
    assert recomendacao.startswith("Queda de atenção sustentada aos ~15min. Uma pausa")


def test_aula_estavel_gera_recomendacao_sem_acao(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, _minuto("08", 0), _minuto("09", 0))

    # Turma bem atenta o tempo todo — sem janela de queda, desatencao media baixa.
    for i in range(5):
        _inserir_leitura("sala_32A", _minuto("08", i), {"atento": 0.9, "desatento": 0.1})

    insights.gerar_insights_da_sessao(sessao_id)
    gravados = _ler_insights(sessao_id)

    assert gravados["queda_atencao"]["janelas"] == []  # lista vazia gravada mesmo assim
    recomendacoes = gravados["recomendacao"]["recomendacoes"]
    assert len(recomendacoes) == 1
    assert "estável" in recomendacoes[0]


def test_desatencao_media_alta_recomenda_variar_formato(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, _minuto("08", 0), _minuto("09", 0))

    # Desatencao media ~0.45 (>= 0.4) mas sem janela sustentada de 30 leituras.
    for i in range(5):
        _inserir_leitura("sala_32A", _minuto("08", i), {"atento": 0.55, "desatento": 0.45})

    insights.gerar_insights_da_sessao(sessao_id)
    recomendacoes = _ler_insights(sessao_id)["recomendacao"]["recomendacoes"]

    # Checa a INTENCAO (o problema e' o formato da aula inteira, nao um momento),
    # nao a redacao exata: o texto cita a evidencia e muda quando a pesquisa muda.
    assert any("desatenção média" in r and "pausas curtas" in r for r in recomendacoes)


# --- presenca_padrao ---------------------------------------------------------

def test_presenca_padrao_calcula_frequencia_e_faltas_por_dia(banco_temporario):
    # Turma na segunda (dia_semana=1). Duas sessoes na segunda e uma na terca.
    turma_id = _criar_turma()
    _criar_aluno("32TB-01", "Ana", turma_id)

    # 2026-07-06 e' segunda; 2026-07-07 e' terca; 2026-07-13 e' segunda.
    s1 = _criar_sessao(turma_id, "2026-07-06 08:00:00", "2026-07-06 09:00:00")  # segunda
    s2 = _criar_sessao(turma_id, "2026-07-07 08:00:00", "2026-07-07 09:00:00")  # terca
    s3 = _criar_sessao(turma_id, "2026-07-13 08:00:00", "2026-07-13 09:00:00")  # segunda

    _marcar_chamada(s1, "32TB-01", presente=1)  # presente segunda
    _marcar_chamada(s2, "32TB-01", presente=0)  # faltou terca
    _marcar_chamada(s3, "32TB-01", presente=0)  # faltou segunda

    insights.gerar_insights_da_sessao(s3)
    presenca = _ler_insights(s3)["presenca_padrao"]

    assert presenca["turma"] == "32TB - Biologia"
    aluno = presenca["alunos"][0]
    assert aluno["ra"] == "32TB-01"
    assert aluno["total_aulas"] == 3
    assert aluno["presencas"] == 1
    assert aluno["frequencia_pct"] == pytest.approx(33.3, abs=0.1)
    # 1 falta na segunda + 1 falta na terca
    assert aluno["faltas_por_dia_semana"] == {"segunda": 1, "terca": 1}


def test_presenca_padrao_aluno_sem_falta_nao_tem_dia_no_dict(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("32TB-01", "Ana", turma_id)
    s1 = _criar_sessao(turma_id, "2026-07-06 08:00:00", "2026-07-06 09:00:00")
    _marcar_chamada(s1, "32TB-01", presente=1)

    insights.gerar_insights_da_sessao(s1)
    aluno = _ler_insights(s1)["presenca_padrao"]["alunos"][0]

    assert aluno["frequencia_pct"] == pytest.approx(100.0)
    assert aluno["faltas_por_dia_semana"] == {}  # sem falta, dict vazio


# --- comparativo_sessoes -----------------------------------------------------

def test_comparativo_primeira_sessao(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, _minuto("08", 0), _minuto("09", 0))
    _inserir_leitura("sala_32A", _minuto("08", 0), {"atento": 0.7, "desatento": 0.3})

    insights.gerar_insights_da_sessao(sessao_id)
    comparativo = _ler_insights(sessao_id)["comparativo_sessoes"]

    assert comparativo["tendencia"] == "primeira_sessao"
    assert comparativo["desatencao_media_historica"] is None


def test_comparativo_melhorou_com_historico(banco_temporario):
    turma_id = _criar_turma()

    # Sessao anterior com desatencao alta (0.6).
    s_antiga = _criar_sessao(turma_id, "2026-07-06 08:00:00", "2026-07-06 09:00:00")
    _inserir_leitura("sala_32A", "2026-07-06 08:01:00", {"atento": 0.4, "desatento": 0.6})

    # Sessao atual com desatencao baixa (0.2) -> melhorou.
    s_atual = _criar_sessao(turma_id, "2026-07-13 08:00:00", "2026-07-13 09:00:00")
    _inserir_leitura("sala_32A", "2026-07-13 08:01:00", {"atento": 0.8, "desatento": 0.2})

    insights.gerar_insights_da_sessao(s_atual)
    comparativo = _ler_insights(s_atual)["comparativo_sessoes"]

    assert comparativo["desatencao_media_sessao"] == pytest.approx(0.2)
    assert comparativo["desatencao_media_historica"] == pytest.approx(0.6)
    assert comparativo["tendencia"] == "melhorou"


def test_comparativo_piorou_com_historico(banco_temporario):
    turma_id = _criar_turma()
    s_antiga = _criar_sessao(turma_id, "2026-07-06 08:00:00", "2026-07-06 09:00:00")
    _inserir_leitura("sala_32A", "2026-07-06 08:01:00", {"atento": 0.8, "desatento": 0.2})

    s_atual = _criar_sessao(turma_id, "2026-07-13 08:00:00", "2026-07-13 09:00:00")
    _inserir_leitura("sala_32A", "2026-07-13 08:01:00", {"atento": 0.3, "desatento": 0.7})

    insights.gerar_insights_da_sessao(s_atual)
    comparativo = _ler_insights(s_atual)["comparativo_sessoes"]

    assert comparativo["tendencia"] == "piorou"


def test_comparativo_estavel_dentro_da_margem(banco_temporario):
    turma_id = _criar_turma()
    s_antiga = _criar_sessao(turma_id, "2026-07-06 08:00:00", "2026-07-06 09:00:00")
    _inserir_leitura("sala_32A", "2026-07-06 08:01:00", {"atento": 0.7, "desatento": 0.3})

    # Variacao de 0.02 (<= margem 0.05) -> estavel.
    s_atual = _criar_sessao(turma_id, "2026-07-13 08:00:00", "2026-07-13 09:00:00")
    _inserir_leitura("sala_32A", "2026-07-13 08:01:00", {"atento": 0.68, "desatento": 0.32})

    insights.gerar_insights_da_sessao(s_atual)
    comparativo = _ler_insights(s_atual)["comparativo_sessoes"]

    assert comparativo["tendencia"] == "estavel"


def test_comparativo_ignora_sessao_anterior_sem_leitura(banco_temporario):
    """Sessao anterior sem leitura de engajamento nao entra na media historica."""
    turma_id = _criar_turma()
    # Anterior encerrada mas sem nenhuma leitura -> fica de fora.
    _criar_sessao(turma_id, "2026-07-06 08:00:00", "2026-07-06 09:00:00")

    s_atual = _criar_sessao(turma_id, "2026-07-13 08:00:00", "2026-07-13 09:00:00")
    _inserir_leitura("sala_32A", "2026-07-13 08:01:00", {"atento": 0.7, "desatento": 0.3})

    insights.gerar_insights_da_sessao(s_atual)
    comparativo = _ler_insights(s_atual)["comparativo_sessoes"]

    # Sem historico com dado -> tratado como primeira sessao.
    assert comparativo["tendencia"] == "primeira_sessao"
    assert comparativo["desatencao_media_historica"] is None


# --- Privacidade: nenhum insight coletivo carrega RA -------------------------

def test_nenhum_insight_coletivo_carrega_ra(banco_temporario, monkeypatch):
    """Varre os payloads coletivos e garante que nenhum RA de aluno aparece neles.

    E' o teste central de privacidade: comportamento (resumo/queda/recomendacao/
    comparativo) e' sempre coletivo e anonimo. So' presenca_padrao pode ter RA.
    """
    monkeypatch.setattr(insights, "LEITURAS_MINIMAS_QUEDA", 3)

    turma_id = _criar_turma()
    ras = ["32TB-01", "32TB-02", "32TB-03"]
    for i, ra in enumerate(ras):
        _criar_aluno(ra, f"Aluno {i}", turma_id)

    sessao_id = _criar_sessao(turma_id, _minuto("08", 0), _minuto("09", 0))
    for ra in ras:
        _marcar_chamada(sessao_id, ra, presente=1)

    # Leituras com queda sustentada, pra forcar a geracao de todos os tipos.
    for i in range(4):
        _inserir_leitura("sala_32A", _minuto("08", 10, i), {"atento": 0.2, "desatento": 0.8})

    insights.gerar_insights_da_sessao(sessao_id)
    gravados = _ler_insights(sessao_id)

    tipos_coletivos = ["resumo_sessao", "queda_atencao", "recomendacao", "comparativo_sessoes"]
    for tipo in tipos_coletivos:
        # Serializa o payload inteiro em texto e procura qualquer RA de teste.
        texto = json.dumps(gravados[tipo], ensure_ascii=False)
        for ra in ras:
            assert ra not in texto, f"insight coletivo '{tipo}' vazou o RA {ra}"

    # Sanidade: presenca_padrao (dado individual permitido) de fato tem os RAs.
    texto_presenca = json.dumps(gravados["presenca_padrao"], ensure_ascii=False)
    for ra in ras:
        assert ra in texto_presenca


# --- leituras vazias nao entram no divisor -----------------------------------

def test_resumo_ignora_leituras_sem_ninguem_detectado(banco_temporario):
    """Leitura vazia ({}) e' sala sem ninguem, nao turma desatenta.

    O agregador grava {} quando nenhuma pose foi detectada na janela inteira
    (analytics/aggregator.py:_calcular_percentuais com total_amostras == 0).
    Essas leituras nao podem entrar no divisor da media: contribuiriam 0.0 no
    numerador e 1 no denominador, derrubando o engajamento como se a turma
    estivesse desatenta. No banco real eram 43,9% das leituras.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, _minuto("08", 0), _minuto("09", 0))

    # 2 leituras com gente (atento 0.8 e 0.6) e 2 sem ninguem.
    _inserir_leitura("sala_32A", _minuto("08", 0), {"atento": 0.8, "desatento": 0.2})
    _inserir_leitura("sala_32A", _minuto("08", 1), {}, media_pessoas=0.0)
    _inserir_leitura("sala_32A", _minuto("08", 2), {"atento": 0.6, "desatento": 0.4})
    _inserir_leitura("sala_32A", _minuto("08", 3), {}, media_pessoas=0.0)

    insights.gerar_insights_da_sessao(sessao_id)
    resumo = _ler_insights(sessao_id)["resumo_sessao"]

    # media sobre as 2 leituras COM gente: (0.8 + 0.6) / 2 = 0.7
    # (com o divisor errado daria (0.8 + 0.6) / 4 = 0.35)
    assert resumo["percentuais_medios"]["atento"] == pytest.approx(0.7)
    assert resumo["desatencao_media"] == pytest.approx(0.3)
    # total_leituras passa a contar so' as que tinham gente
    assert resumo["total_leituras"] == 2


def test_resumo_sem_nenhuma_leitura_com_gente_nao_divide_por_zero(banco_temporario):
    """Aula inteira com a sala vazia: nao ha' engajamento a reportar."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, _minuto("08", 0), _minuto("09", 0))

    _inserir_leitura("sala_32A", _minuto("08", 0), {}, media_pessoas=0.0)
    _inserir_leitura("sala_32A", _minuto("08", 1), {}, media_pessoas=0.0)

    insights.gerar_insights_da_sessao(sessao_id)
    insights_gerados = _ler_insights(sessao_id)

    # Sem leitura util, resumo_sessao nao e' gravado — o site mostra "sem dados"
    # em vez de "0% de engajamento", que seria uma afirmacao falsa sobre a turma.
    assert "resumo_sessao" not in insights_gerados
