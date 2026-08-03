"""Testes do cruzamento entre a fala do professor e a atencao da turma.

Usam a fixture banco_temporario (conftest): cruzamento.py chama o banco via
get_connection(), que le banco.DB_PATH no momento da chamada.

O que estes testes protegem, em uma frase: o modulo so' fala quando os dois
relogios batem de verdade. Transcricao sem ancora nao vira palpite.
"""

import datetime
import json

import pytest

import cupcam.analytics.cruzamento as cruzamento
import cupcam.persistencia.banco as banco


# --- Helpers de montagem do banco --------------------------------------------

def _criar_turma(nome="32TB - Biologia", sala_id="sala_32A"):
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", (nome, sala_id)
        )
        return cursor.lastrowid


def _criar_sessao(turma_id, iniciada_em, encerrada_em):
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, iniciada_em, encerrada_em),
        )
        return cursor.lastrowid


def _inserir_leitura(sala_id, registrado_em, percentuais, media_pessoas=2.0):
    with banco.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame, percentuais_json)
            VALUES (?, ?, ?, ?)
            """,
            (sala_id, registrado_em, media_pessoas, json.dumps(percentuais)),
        )


def _criar_transcricao(sessao_id, trechos, gravacao_iniciada_em, duracao_seg=600):
    """Transcricao pronta com trechos e (opcionalmente) a ancora de tempo.

    `gravacao_iniciada_em=None` reproduz as transcricoes gravadas antes da coluna
    existir — o caso que o cruzamento precisa recusar.
    """
    transcricao_id = banco.iniciar_transcricao(
        sessao_id, duracao_seg, gravacao_iniciada_em=gravacao_iniciada_em
    )
    banco.concluir_transcricao(
        transcricao_id,
        texto=" ".join(t["texto"] for t in trechos),
        modelo="parakeet-tdt-0.6b-v3-int8",
        duracao_seg=duracao_seg,
        trechos=trechos,
    )
    return transcricao_id


def _aula_de_dez_minutos(desatencao_por_minuto, ancora="2026-08-02 08:00:00"):
    """Monta uma aula com 1 leitura por minuto e trechos de fala a cada minuto.

    `desatencao_por_minuto` e' uma lista de percentuais de desatento, um por
    minuto. Devolve o sessao_id. A sessao comeca 08:00 e a gravacao tambem, pra
    o minuto da aula e o minuto da gravacao coincidirem no caso simples.
    """
    turma_id = _criar_turma()
    # A sessao encerra depois do ultimo minuto com leitura: buscar_engajamento_da_sessao
    # filtra por BETWEEN iniciada_em e encerrada_em, entao uma sessao curta demais
    # descartaria silenciosamente as leituras do fim.
    fim = datetime.datetime(2026, 8, 2, 8, 0) + datetime.timedelta(
        minutes=len(desatencao_por_minuto) + 1
    )
    sessao_id = _criar_sessao(
        turma_id, "2026-08-02 08:00:00", fim.strftime("%Y-%m-%d %H:%M:%S")
    )

    inicio = datetime.datetime(2026, 8, 2, 8, 0, 30)
    for minuto, desatencao in enumerate(desatencao_por_minuto):
        registrado_em = inicio + datetime.timedelta(minutes=minuto)
        _inserir_leitura(
            "sala_32A",
            registrado_em.strftime("%Y-%m-%d %H:%M:%S"),
            {"atento": round(1.0 - desatencao, 4), "desatento": desatencao},
        )

    trechos = [
        {
            "segundo_inicio": minuto * 60,
            "segundo_fim": minuto * 60 + 59,
            "texto": f"fala do minuto {minuto}",
        }
        for minuto in range(len(desatencao_por_minuto))
    ]
    _criar_transcricao(sessao_id, trechos, gravacao_iniciada_em=ancora)
    return sessao_id


# --- Ausencia de dado: os casos que NAO podem virar palpite -------------------

def test_sessao_inexistente_devolve_indisponivel(banco_temporario):
    resultado = cruzamento.cruzar_fala_e_atencao(9999)
    assert resultado["disponivel"] is False
    assert resultado["momentos"] == []


def test_transcricao_sem_ancora_nao_cruza(banco_temporario):
    """Transcricao antiga (gravacao_iniciada_em NULL) nao pode ser cruzada.

    Este e' o teste mais importante do modulo: sem saber quando o microfone
    abriu, "segundo 40" nao vira horario nenhum. Chutar aqui produziria uma
    frase confiante e errada sobre a aula do professor.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-02 08:00:00", "2026-08-02 08:30:00")
    _inserir_leitura("sala_32A", "2026-08-02 08:00:30", {"atento": 1.0})
    _criar_transcricao(
        sessao_id,
        [{"segundo_inicio": 0, "segundo_fim": 59, "texto": "bom dia"}],
        gravacao_iniciada_em=None,
    )

    resultado = cruzamento.cruzar_fala_e_atencao(sessao_id)

    assert resultado["disponivel"] is False
    assert resultado["motivo"] == "sem_ancora"
    assert resultado["momentos"] == []


def test_sessao_sem_engajamento_nao_cruza(banco_temporario):
    """Fala sem leitura de atencao: nao ha com o que cruzar."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-02 08:00:00", "2026-08-02 08:30:00")
    _criar_transcricao(
        sessao_id,
        [{"segundo_inicio": 0, "segundo_fim": 59, "texto": "bom dia"}],
        gravacao_iniciada_em="2026-08-02 08:00:00",
    )

    resultado = cruzamento.cruzar_fala_e_atencao(sessao_id)

    assert resultado["disponivel"] is False
    assert resultado["motivo"] == "sem_engajamento"


def test_sessao_sem_transcricao_nao_cruza(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-02 08:00:00", "2026-08-02 08:30:00")
    _inserir_leitura("sala_32A", "2026-08-02 08:00:30", {"atento": 1.0})

    resultado = cruzamento.cruzar_fala_e_atencao(sessao_id)

    assert resultado["disponivel"] is False
    assert resultado["motivo"] == "sem_transcricao"


# --- O cruzamento em si ------------------------------------------------------

def test_agrega_por_minuto_juntando_fala_e_desatencao(banco_temporario):
    """Cada minuto vira UM momento: o que foi dito + como estava a atencao."""
    sessao_id = _aula_de_dez_minutos([0.1, 0.2, 0.7])

    resultado = cruzamento.cruzar_fala_e_atencao(sessao_id)

    assert resultado["disponivel"] is True
    assert [m["minuto"] for m in resultado["momentos"]] == [0, 1, 2]
    assert resultado["momentos"][2]["desatencao"] == pytest.approx(0.7)
    assert "fala do minuto 2" in resultado["momentos"][2]["fala"]


def test_varios_trechos_no_mesmo_minuto_viram_uma_fala_so(banco_temporario):
    """Trechos curtos do mesmo minuto sao concatenados, nao viram linhas soltas.

    E' o que justifica agregar por minuto: o Parakeet corta a fala em pedacos de
    poucos segundos, e 55 linhas de trecho no prompt seriam ruido.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-02 08:00:00", "2026-08-02 08:30:00")
    _inserir_leitura("sala_32A", "2026-08-02 08:00:30", {"atento": 0.5, "desatento": 0.5})
    _criar_transcricao(
        sessao_id,
        [
            {"segundo_inicio": 5, "segundo_fim": 12, "texto": "hoje vamos ver"},
            {"segundo_inicio": 13, "segundo_fim": 25, "texto": "o processo de mitose"},
        ],
        gravacao_iniciada_em="2026-08-02 08:00:00",
    )

    resultado = cruzamento.cruzar_fala_e_atencao(sessao_id)

    assert len(resultado["momentos"]) == 1
    assert resultado["momentos"][0]["fala"] == "hoje vamos ver o processo de mitose"


def test_gravacao_que_comecou_depois_da_aula_alinha_pelo_relogio(banco_temporario):
    """O microfone abre DEPOIS do inicio da sessao — o caso real.

    A aula comeca 08:00 (camera ligada), o professor liga o microfone 08:05. O
    "segundo 0" da gravacao e' o minuto 5 da AULA, e e' o minuto da aula que vale,
    porque e' nele que o engajamento e os insights ja falam.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-02 08:00:00", "2026-08-02 08:30:00")
    _inserir_leitura("sala_32A", "2026-08-02 08:05:30", {"atento": 0.2, "desatento": 0.8})
    _criar_transcricao(
        sessao_id,
        [{"segundo_inicio": 0, "segundo_fim": 30, "texto": "abrindo o livro"}],
        gravacao_iniciada_em="2026-08-02 08:05:00",
    )

    resultado = cruzamento.cruzar_fala_e_atencao(sessao_id)

    assert resultado["momentos"][0]["minuto"] == 5
    assert resultado["momentos"][0]["desatencao"] == pytest.approx(0.8)


def test_minuto_falado_sem_leitura_de_atencao_fica_de_fora(banco_temporario):
    """Fala sem leitura naquele minuto nao entra: nao ha atencao pra reportar.

    Acontece de verdade — a camera pode nao detectar ninguem por um trecho. O
    minuto sai do cruzamento em vez de aparecer com desatencao 0.0, que o modelo
    leria como "turma inteira atenta".
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-02 08:00:00", "2026-08-02 08:30:00")
    _inserir_leitura("sala_32A", "2026-08-02 08:00:30", {"atento": 1.0})
    _criar_transcricao(
        sessao_id,
        [
            {"segundo_inicio": 10, "segundo_fim": 30, "texto": "minuto com leitura"},
            {"segundo_inicio": 130, "segundo_fim": 150, "texto": "minuto sem leitura"},
        ],
        gravacao_iniciada_em="2026-08-02 08:00:00",
    )

    resultado = cruzamento.cruzar_fala_e_atencao(sessao_id)

    assert [m["minuto"] for m in resultado["momentos"]] == [0]


def test_desatencao_soma_desatento_e_celular(banco_temporario):
    """Mesma definicao de desatencao usada em insights.py — as duas telas batem."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-02 08:00:00", "2026-08-02 08:30:00")
    _inserir_leitura(
        "sala_32A",
        "2026-08-02 08:00:30",
        {"atento": 0.4, "desatento": 0.35, "usando_celular": 0.25},
    )
    _criar_transcricao(
        sessao_id,
        [{"segundo_inicio": 0, "segundo_fim": 30, "texto": "explicando"}],
        gravacao_iniciada_em="2026-08-02 08:00:00",
    )

    resultado = cruzamento.cruzar_fala_e_atencao(sessao_id)

    assert resultado["momentos"][0]["desatencao"] == pytest.approx(0.6)


def test_varias_leituras_no_minuto_viram_a_media(banco_temporario):
    """O engajamento sai ~1x/s; o minuto reporta a media, nao a ultima leitura."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-02 08:00:00", "2026-08-02 08:30:00")
    for segundo, desatencao in ((10, 0.2), (30, 0.4), (50, 0.6)):
        _inserir_leitura(
            "sala_32A",
            f"2026-08-02 08:00:{segundo:02d}",
            {"atento": round(1.0 - desatencao, 4), "desatento": desatencao},
        )
    _criar_transcricao(
        sessao_id,
        [{"segundo_inicio": 0, "segundo_fim": 55, "texto": "explicando"}],
        gravacao_iniciada_em="2026-08-02 08:00:00",
    )

    resultado = cruzamento.cruzar_fala_e_atencao(sessao_id)

    assert resultado["momentos"][0]["desatencao"] == pytest.approx(0.4)


def test_ancora_ilegivel_nao_derruba_a_leitura(banco_temporario):
    """Timestamp corrompido no banco vira "sem dado", nunca excecao.

    Mesmo principio de _estado_efetivo em consultas.py: um texto que nao parseia
    nao pode derrubar o chat inteiro do professor.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-02 08:00:00", "2026-08-02 08:30:00")
    _inserir_leitura("sala_32A", "2026-08-02 08:00:30", {"atento": 1.0})
    transcricao_id = _criar_transcricao(
        sessao_id,
        [{"segundo_inicio": 0, "segundo_fim": 30, "texto": "bom dia"}],
        gravacao_iniciada_em="2026-08-02 08:00:00",
    )
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE transcricoes SET gravacao_iniciada_em = ? WHERE id = ?",
            ("ontem de manha", transcricao_id),
        )

    resultado = cruzamento.cruzar_fala_e_atencao(sessao_id)

    assert resultado["disponivel"] is False
    assert resultado["motivo"] == "sem_ancora"


# --- Texto pro prompt --------------------------------------------------------

def test_texto_do_prompt_traz_minuto_atencao_e_fala(banco_temporario):
    sessao_id = _aula_de_dez_minutos([0.1, 0.8])

    texto = cruzamento.formatar_para_prompt(cruzamento.cruzar_fala_e_atencao(sessao_id))

    assert "min 1" in texto
    assert "80%" in texto
    assert "fala do minuto 1" in texto


def test_texto_do_prompt_avisa_quando_nao_ha_cruzamento(banco_temporario):
    """Sem dado, o prompt diz que nao tem — nao fica em silencio.

    O silencio seria pior: o modelo preencheria a lacuna com suposicao, que e'
    exatamente a alucinacao que queremos evitar.
    """
    texto = cruzamento.formatar_para_prompt(
        {"disponivel": False, "motivo": "sem_ancora", "momentos": []}
    )

    assert texto != ""
    assert "não" in texto.lower()


def test_texto_do_prompt_nunca_cita_aluno(banco_temporario):
    """O bloco carrega o rotulo de coletivo — a regra inegociavel do projeto."""
    sessao_id = _aula_de_dez_minutos([0.5])

    texto = cruzamento.formatar_para_prompt(cruzamento.cruzar_fala_e_atencao(sessao_id))

    assert "coletiv" in texto.lower()


def test_limita_a_quantidade_de_minutos_no_prompt(banco_temporario):
    """Aula de 50 min nao pode virar 50 linhas empurrando a transcricao pra fora."""
    sessao_id = _aula_de_dez_minutos([0.3] * 50)

    resultado = cruzamento.cruzar_fala_e_atencao(sessao_id)
    texto = cruzamento.formatar_para_prompt(resultado)

    assert len(resultado["momentos"]) == 50
    assert texto.count("min ") <= cruzamento.MAXIMO_MINUTOS_NO_PROMPT + 1
