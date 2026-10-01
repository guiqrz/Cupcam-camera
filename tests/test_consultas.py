"""Testes da camada de leitura pro site (cupcam/persistencia/consultas.py).

consultas.py so' le (SELECT) — devolve dados ja em dict/list, prontos pro site
(outro repositorio) serializar como JSON sem escrever SQL na mao. Usa a fixture
banco_temporario (conftest), que monkeypatcha banco.DB_PATH pra um arquivo
temporario isolado; como get_connection() le banco.DB_PATH no momento da chamada,
essas consultas usam o banco de teste automaticamente.
"""

import datetime
import json

import pytest

import cupcam.gestao.materias as gestao_materias
import cupcam.persistencia.banco as banco
import cupcam.persistencia.consultas as consultas
from cupcam.gestao.alunos import cadastrar_aluno_por_id
from cupcam.gestao.turmas import cadastrar_turma
from cupcam.persistencia.banco import inicializar_banco
from cupcam.persistencia.consultas import buscar_thumb_do_aluno, montar_visao_admin


# --- Helpers de montagem do banco (mesmo estilo de test_insights.py) ----------

def _criar_turma(nome="32TB - Biologia", sala_id="sala_32A"):
    """Turma agora e' so' nome + sala — a agenda mora nas aulas (ver _criar_aula)."""
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            (nome, sala_id),
        )
        return cursor.lastrowid


def _criar_materia(nome):
    with banco.get_connection() as conn:
        cursor = conn.execute("INSERT INTO materias (nome) VALUES (?)", (nome,))
        return cursor.lastrowid


def _criar_aula(turma_id, dia_semana=1, hora_inicio="08:00", hora_fim="09:40", materia_id=None):
    """Uma faixa da grade da turma. materia_id None = aula sem materia atribuida."""
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim, materia_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (turma_id, dia_semana, hora_inicio, hora_fim, materia_id),
        )
        return cursor.lastrowid


def _criar_aluno(ra, nome, turma_id):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", (ra, nome, turma_id)
        )


def _criar_sessao(turma_id, iniciada_em="2026-07-10 08:00:00", encerrada_em="2026-07-10 09:40:00",
                  aula_id=None):
    """Sessao da turma. aula_id None de proposito no default: e' o caminho manual
    (professor escolhe a turma na tela de Camera, sem aula agendada) e tambem o
    estado de uma sessao cuja aula foi excluida depois — os montadores precisam
    aguentar os dois sem quebrar."""
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, aula_id, iniciada_em, encerrada_em) VALUES (?, ?, ?, ?)",
            (turma_id, aula_id, iniciada_em, encerrada_em),
        )
        return cursor.lastrowid


def _marcar_chamada(sessao_id, aluno_ra, presente, detectado=0, confirmado=0):
    with banco.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente, presente, confirmado_professor)
            VALUES (?, ?, ?, ?, ?)
            """,
            (sessao_id, aluno_ra, detectado, presente, confirmado),
        )


def _gravar_insight(sala_id, sessao_id, tipo, payload):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO insights (sala_id, sessao_id, tipo, payload_json, gerado_em) VALUES (?, ?, ?, ?, ?)",
            (sala_id, sessao_id, tipo, json.dumps(payload, ensure_ascii=False), "2026-07-10 09:40:01"),
        )


# --- listar_turmas -----------------------------------------------------------

def test_listar_turmas_vazio_devolve_lista_vazia(banco_temporario):
    assert consultas.listar_turmas() == []


def test_listar_turmas_devolve_dicts_com_todos_os_campos(banco_temporario):
    turma_id = _criar_turma(nome="32TB", sala_id="sala_32A")
    # A aula existe pra provar que ela NAO vaza pra listagem de turmas: a turma
    # agora e' so' identidade (nome + sala), a agenda vem por listar_aulas_da_turma.
    _criar_aula(turma_id)

    turmas = consultas.listar_turmas()

    assert len(turmas) == 1
    assert turmas[0] == {
        "id": turma_id,
        "nome": "32TB",
        "sala_id": "sala_32A",
    }


# --- listar_materias ----------------------------------------------------------

def test_listar_materias_vazio_devolve_lista_vazia(banco_temporario):
    assert consultas.listar_materias() == []


def test_listar_materias_ordenado_por_nome(banco_temporario):
    id_historia = _criar_materia("Historia")
    id_biologia = _criar_materia("Biologia")

    materias = consultas.listar_materias()

    # cor None: materia cadastrada sem cor aparece sem grifo na grade.
    assert materias == [
        {"id": id_biologia, "nome": "Biologia", "cor": None},
        {"id": id_historia, "nome": "Historia", "cor": None},
    ]


def test_listar_materias_devolve_a_cor_gravada(banco_temporario):
    id_quimica = gestao_materias.cadastrar_materia("Quimica", "azul")

    materias = consultas.listar_materias()

    assert materias == [{"id": id_quimica, "nome": "Quimica", "cor": "azul"}]


# --- listar_alunos_da_turma --------------------------------------------------

def test_listar_alunos_da_turma_vazio(banco_temporario):
    turma_id = _criar_turma()
    assert consultas.listar_alunos_da_turma(turma_id) == []


def test_listar_alunos_da_turma_ordena_por_nome(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("202602", "Nicolas", turma_id)
    _criar_aluno("202601", "Guilherme", turma_id)

    alunos = consultas.listar_alunos_da_turma(turma_id)

    assert alunos == [
        {"ra": "202601", "nome": "Guilherme"},
        {"ra": "202602", "nome": "Nicolas"},
    ]


def test_listar_alunos_da_turma_nao_vaza_de_outra_turma(banco_temporario):
    turma_a = _criar_turma(nome="Turma A")
    turma_b = _criar_turma(nome="Turma B")
    _criar_aluno("111", "Aluno A", turma_a)
    _criar_aluno("222", "Aluno B", turma_b)

    alunos = consultas.listar_alunos_da_turma(turma_a)

    assert [a["ra"] for a in alunos] == ["111"]


# --- listar_sessoes_da_turma -------------------------------------------------

def test_listar_sessoes_da_turma_vazio(banco_temporario):
    turma_id = _criar_turma()
    assert consultas.listar_sessoes_da_turma(turma_id) == []


def test_listar_sessoes_da_turma_mais_recente_primeiro(banco_temporario):
    turma_id = _criar_turma()
    antiga = _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 09:40:00")
    recente = _criar_sessao(turma_id, "2026-07-11 08:00:00", "2026-07-11 09:40:00")

    sessoes = consultas.listar_sessoes_da_turma(turma_id)

    assert [s["id"] for s in sessoes] == [recente, antiga]
    assert sessoes[0] == {
        "id": recente,
        "iniciada_em": "2026-07-11 08:00:00",
        "encerrada_em": "2026-07-11 09:40:00",
    }


def test_listar_sessoes_inclui_sessao_em_andamento(banco_temporario):
    """encerrada_em None (sessao ainda rodando) deve aparecer, com encerrada_em=None."""
    turma_id = _criar_turma()
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em) VALUES (?, ?)",
            (turma_id, "2026-07-12 08:00:00"),
        )
        aberta = cursor.lastrowid

    sessoes = consultas.listar_sessoes_da_turma(turma_id)

    assert sessoes[0]["id"] == aberta
    assert sessoes[0]["encerrada_em"] is None


# --- buscar_chamada_da_sessao ------------------------------------------------

def test_buscar_chamada_da_sessao_vazio(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    assert consultas.buscar_chamada_da_sessao(sessao_id) == []


def test_buscar_chamada_da_sessao_traz_presenca_por_aluno(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("202601", "Guilherme", turma_id)
    _criar_aluno("202602", "Nicolas", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "202601", presente=1, detectado=1, confirmado=1)
    _marcar_chamada(sessao_id, "202602", presente=0)

    chamada = consultas.buscar_chamada_da_sessao(sessao_id)

    assert chamada == [
        {
            "ra": "202601",
            "nome": "Guilherme",
            "presente": 1,
            "detectado_automaticamente": 1,
            "confirmado_professor": 1,
        },
        {
            "ra": "202602",
            "nome": "Nicolas",
            "presente": 0,
            "detectado_automaticamente": 0,
            "confirmado_professor": 0,
        },
    ]


# --- buscar_insights_da_sessao -----------------------------------------------

def test_buscar_insights_da_sessao_vazio(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    assert consultas.buscar_insights_da_sessao(sessao_id) == {}


def test_buscar_insights_da_sessao_desserializa_payload(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _gravar_insight("sala_32A", sessao_id, "resumo_sessao", {"desatencao_media": 0.15})
    _gravar_insight("sala_32A", sessao_id, "recomendacao", {"recomendacoes": ["Faça uma pausa"]})

    insights = consultas.buscar_insights_da_sessao(sessao_id)

    assert insights == {
        "resumo_sessao": {"desatencao_media": 0.15},
        "recomendacao": {"recomendacoes": ["Faça uma pausa"]},
    }


# --- buscar_ultimo_insight ---------------------------------------------------

def test_buscar_ultimo_insight_inexistente_devolve_none(banco_temporario):
    assert consultas.buscar_ultimo_insight("sala_32A", "presenca_padrao") is None


def test_buscar_ultimo_insight_pega_o_mais_recente(banco_temporario):
    turma_id = _criar_turma()
    antiga = _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 09:40:00")
    recente = _criar_sessao(turma_id, "2026-07-11 08:00:00", "2026-07-11 09:40:00")
    _gravar_insight("sala_32A", antiga, "presenca_padrao", {"turma": "antiga"})
    _gravar_insight("sala_32A", recente, "presenca_padrao", {"turma": "recente"})

    ultimo = consultas.buscar_ultimo_insight("sala_32A", "presenca_padrao")

    assert ultimo == {"turma": "recente"}


def test_buscar_ultimo_insight_filtra_por_sala(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _gravar_insight("sala_outra", sessao_id, "resumo_sessao", {"onde": "outra"})

    assert consultas.buscar_ultimo_insight("sala_32A", "resumo_sessao") is None


# --- Helpers extras pros montadores da API (17/07/2026) -----------------------

def _gravar_engajamento(sala_id, registrado_em, percentuais, media_pessoas=1.0):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame, percentuais_json) VALUES (?, ?, ?, ?)",
            (sala_id, registrado_em, media_pessoas, json.dumps(percentuais)),
        )


# --- Funcoes puras de calculo ------------------------------------------------

def test_agrupar_atencao_por_minuto_vazio_devolve_lista_vazia():
    assert consultas.agrupar_atencao_por_minuto([], "2026-07-10 08:00:00") == []


def test_agrupar_atencao_por_minuto_faz_media_por_minuto():
    leituras = [
        {"registrado_em": "2026-07-10 08:00:10", "percentuais_json": json.dumps({"atento": 0.9})},
        {"registrado_em": "2026-07-10 08:00:40", "percentuais_json": json.dumps({"atento": 0.7})},
        {"registrado_em": "2026-07-10 08:01:10", "percentuais_json": json.dumps({"atento": 0.4})},
    ]

    pontos = consultas.agrupar_atencao_por_minuto(leituras, "2026-07-10 08:00:00")

    assert pontos == [
        {"minuto": 0, "horario": "08:00", "atencao_pct": 80},
        {"minuto": 1, "horario": "08:01", "atencao_pct": 40},
    ]


def test_agrupar_atencao_por_minuto_leitura_sem_classe_atento_conta_zero():
    # Turma 100% desatenta nem tem a chave "atento" no dict de percentuais.
    leituras = [
        {"registrado_em": "2026-07-10 08:00:05", "percentuais_json": json.dumps({"desatento": 1.0})},
    ]

    pontos = consultas.agrupar_atencao_por_minuto(leituras, "2026-07-10 08:00:00")

    assert pontos == [{"minuto": 0, "horario": "08:00", "atencao_pct": 0}]


def test_pico_e_queda_de_atencao_vazio_devolve_none_none():
    assert consultas.pico_e_queda_de_atencao([]) == (None, None)


def test_pico_e_queda_de_atencao_acha_maior_e_menor():
    pontos = [
        {"minuto": 0, "horario": "08:00", "atencao_pct": 80},
        {"minuto": 1, "horario": "08:01", "atencao_pct": 95},
        {"minuto": 2, "horario": "08:02", "atencao_pct": 40},
    ]

    pico, queda = consultas.pico_e_queda_de_atencao(pontos)

    assert pico == {"minuto": 1, "horario": "08:01", "atencao_pct": 95}
    assert queda == {"minuto": 2, "horario": "08:02", "atencao_pct": 40}


def _periodo(modo, iniciado_em, encerrado_em=None):
    return {"modo": modo, "iniciado_em": iniciado_em, "encerrado_em": encerrado_em}


def test_periodos_sem_medicao_sem_periodo_devolve_lista_vazia():
    assert consultas.montar_periodos_sem_medicao([], "2026-07-10 08:00:00",
                                                 "2026-07-10 09:40:00") == []


def test_periodos_sem_medicao_ignora_modo_aula():
    """Aula mede atencao, entao nao abre vao nenhum na linha do tempo."""
    periodos = [_periodo("aula", "2026-07-10 08:00:00", "2026-07-10 09:40:00")]

    assert consultas.montar_periodos_sem_medicao(
        periodos, "2026-07-10 08:00:00", "2026-07-10 09:40:00"
    ) == []


def test_periodos_sem_medicao_converte_descanso_em_minutos_do_inicio():
    """Minuto contado do inicio da aula, igual agrupar_atencao_por_minuto faz —
    e' o que faz a faixa do grafico cair alinhada com os pontos da curva."""
    periodos = [_periodo("descanso", "2026-07-10 08:20:00", "2026-07-10 08:50:00")]

    assert consultas.montar_periodos_sem_medicao(
        periodos, "2026-07-10 08:00:00", "2026-07-10 09:40:00"
    ) == [
        {
            "modo": "descanso",
            "rotulo": "Descanso",
            "cor": "ambar",
            "minuto_inicio": 20,
            "minuto_fim": 50,
            "horario_inicio": "08:20",
            "horario_fim": "08:50",
        }
    ]


def test_periodos_sem_medicao_periodo_aberto_fecha_no_fim_da_sessao():
    """encerrado_em NULL = modo corrente. Fecha no fim da aula pro site nao
    precisar decidir o que aquele None significa."""
    periodos = [_periodo("prova", "2026-07-10 09:00:00")]

    resultado = consultas.montar_periodos_sem_medicao(
        periodos, "2026-07-10 08:00:00", "2026-07-10 09:40:00"
    )

    assert resultado[0]["minuto_inicio"] == 60
    assert resultado[0]["minuto_fim"] == 100
    assert resultado[0]["horario_fim"] == "09:40"
    assert resultado[0]["cor"] == "azul"


def test_periodos_sem_medicao_aula_inteira_em_descanso():
    """Aula que subiu em Descanso e nunca trocou: um vao cobrindo tudo. A tela
    troca o grafico por um estado vazio explicado neste caso."""
    periodos = [_periodo("descanso", "2026-07-10 08:00:00", "2026-07-10 09:40:00")]

    resultado = consultas.montar_periodos_sem_medicao(
        periodos, "2026-07-10 08:00:00", "2026-07-10 09:40:00"
    )

    assert len(resultado) == 1
    assert resultado[0]["minuto_inicio"] == 0
    assert resultado[0]["minuto_fim"] == 100


def test_periodos_sem_medicao_varios_periodos_mantem_a_ordem():
    """Aula -> Descanso -> Aula -> Prova: sobram dois vaos, na ordem do tempo."""
    periodos = [
        _periodo("aula", "2026-07-10 08:00:00", "2026-07-10 08:20:00"),
        _periodo("descanso", "2026-07-10 08:20:00", "2026-07-10 08:40:00"),
        _periodo("aula", "2026-07-10 08:40:00", "2026-07-10 09:00:00"),
        _periodo("prova", "2026-07-10 09:00:00", "2026-07-10 09:30:00"),
    ]

    resultado = consultas.montar_periodos_sem_medicao(
        periodos, "2026-07-10 08:00:00", "2026-07-10 09:40:00"
    )

    assert [(p["modo"], p["minuto_inicio"], p["minuto_fim"]) for p in resultado] == [
        ("descanso", 20, 40),
        ("prova", 60, 90),
    ]


def test_tempo_de_foco_conta_minutos_no_limiar_ou_acima():
    pontos = [
        {"minuto": 0, "horario": "08:00", "atencao_pct": 70},  # exatamente no limiar: conta
        {"minuto": 1, "horario": "08:01", "atencao_pct": 95},
        {"minuto": 2, "horario": "08:02", "atencao_pct": 69},  # abaixo: nao conta
    ]

    assert consultas.tempo_de_foco_minutos(pontos, limiar=0.7) == 2


# --- montar_aulas_da_turma ---------------------------------------------------

def test_montar_aulas_turma_inexistente_devolve_none(banco_temporario):
    assert consultas.montar_aulas_da_turma(999) is None


def test_montar_aulas_com_insights_preenche_card(banco_temporario):
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id, dia_semana=2, hora_inicio="08:00", hora_fim="09:40")
    sessao_id = _criar_sessao(turma_id, aula_id=aula_id)  # 2026-07-10 e' uma sexta
    _gravar_insight("sala_32A", sessao_id, "resumo_sessao",
                    {"percentuais_medios": {"atento": 0.81, "desatento": 0.19}})
    _gravar_insight("sala_32A", sessao_id, "recomendacao",
                    {"recomendacoes": ["Engajamento estável ao longo da aula."]})

    resultado = consultas.montar_aulas_da_turma(turma_id)

    assert resultado["turma"]["nome"] == "32TB - Biologia"
    card = resultado["aulas"][0]
    assert card["sessao_id"] == sessao_id
    assert card["data"] == "2026-07-10"
    assert card["dia_semana"] == "sexta"
    assert card["hora_inicio"] == "08:00"
    assert card["engajamento_pct"] == 81
    assert card["status"] == "alto"
    assert card["resumo"] == "Engajamento estável ao longo da aula."
    assert card["em_andamento"] is False


def test_montar_aulas_da_turma_traz_horario_da_aula(banco_temporario):
    """Horario e materia do card vem da AULA da sessao, nao mais da turma."""
    turma_id = _criar_turma()
    materia_id = _criar_materia("Biologia")
    aula_id = _criar_aula(turma_id, dia_semana=3, hora_inicio="09:00", hora_fim="09:45",
                          materia_id=materia_id)
    sessao_id = _criar_sessao(turma_id, aula_id=aula_id)

    card = consultas.montar_aulas_da_turma(turma_id)["aulas"][0]

    assert card["sessao_id"] == sessao_id
    assert card["hora_inicio"] == "09:00"
    assert card["hora_fim"] == "09:45"
    assert card["materia"] == "Biologia"


def test_montar_aulas_da_turma_titulo_vem_do_primeiro_topico(banco_temporario):
    """O card usa o 1o topico registrado como TITULO da aula.

    E' o que o site mostra em destaque na lista e nos cards de Relatorios —
    sem isso ele so' teria a data pra exibir no lugar do titulo.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _registrar_conteudo(
        sessao_id,
        topicos=("tipos de herança", "dominância completa"),
        resumo="A aula abordou os tipos de herança genética.",
    )

    card = consultas.montar_aulas_da_turma(turma_id)["aulas"][0]

    assert card["titulo"] == "tipos de herança"
    assert card["conteudo_resumo"] == "A aula abordou os tipos de herança genética."


def test_montar_aulas_da_turma_sem_conteudo_vem_com_titulo_none(banco_temporario):
    """Aula sem registro nao inventa titulo.

    None deixa o site escrever "Aula sem registro"; derivar um rotulo da data
    faria toda aula sem conteudo parecer registrada.
    """
    turma_id = _criar_turma()
    _criar_sessao(turma_id)

    card = consultas.montar_aulas_da_turma(turma_id)["aulas"][0]

    assert card["titulo"] is None
    assert card["conteudo_resumo"] is None


def test_montar_aulas_da_turma_topicos_vazios_vem_com_titulo_none(banco_temporario):
    """Registro com lista de topicos VAZIA tambem nao vira titulo.

    Caso real e dominante no banco: a aula sem audio grava um registro com
    `fonte='nenhuma'` e topicos `[]` — ela tem LINHA, mas nao tem titulo.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _registrar_conteudo(sessao_id, topicos=(), resumo="", ate_onde="", fonte="nenhuma")

    card = consultas.montar_aulas_da_turma(turma_id)["aulas"][0]

    assert card["titulo"] is None


def test_montar_aulas_da_turma_aula_sem_materia_vem_com_materia_none(banco_temporario):
    """Aula com materia_id NULL continua no card, so' sem materia — o LEFT JOIN
    em materias impede que ela desapareca."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id, hora_inicio="10:00", hora_fim="11:40", materia_id=None)
    _criar_sessao(turma_id, aula_id=aula_id)

    card = consultas.montar_aulas_da_turma(turma_id)["aulas"][0]

    assert card["hora_inicio"] == "10:00"
    assert card["hora_fim"] == "11:40"
    assert card["materia"] is None


def test_montar_aulas_da_turma_sessao_manual_sem_aula(banco_temporario):
    """Sessao sem aula_id (camera ligada na mao, ou aula excluida depois) segue
    aparecendo no card, so' sem horario/materia — LEFT JOIN, nunca INNER."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)  # aula_id NULL

    aulas = consultas.montar_aulas_da_turma(turma_id)["aulas"]

    assert [a["sessao_id"] for a in aulas] == [sessao_id]
    card = aulas[0]
    assert card["hora_inicio"] is None
    assert card["hora_fim"] is None
    assert card["materia"] is None


def test_montar_aulas_da_turma_mistura_sessao_com_e_sem_aula(banco_temporario):
    """Prova direta de que aula_id NULL nao derruba linha: as DUAS sessoes vem."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id, hora_inicio="08:00", hora_fim="09:40")
    com_aula = _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 09:40:00",
                             aula_id=aula_id)
    sem_aula = _criar_sessao(turma_id, "2026-07-11 08:00:00", "2026-07-11 09:40:00")

    aulas = consultas.montar_aulas_da_turma(turma_id)["aulas"]

    # Mais recente primeiro (ordem de listar_sessoes_da_turma).
    assert [a["sessao_id"] for a in aulas] == [sem_aula, com_aula]
    assert aulas[0]["hora_inicio"] is None
    assert aulas[1]["hora_inicio"] == "08:00"


def test_montar_aulas_sessao_sem_insight_vem_com_nones(banco_temporario):
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-07-10 08:00:00", None)  # em andamento

    card = consultas.montar_aulas_da_turma(turma_id)["aulas"][0]

    assert card["engajamento_pct"] is None
    assert card["status"] is None
    assert card["resumo"] is None
    assert card["em_andamento"] is True


def test_montar_aulas_faixas_de_status(banco_temporario):
    turma_id = _criar_turma()
    for atento in (0.85, 0.5, 0.2):
        sessao_id = _criar_sessao(turma_id)
        _gravar_insight("sala_32A", sessao_id, "resumo_sessao",
                        {"percentuais_medios": {"atento": atento}})

    aulas = consultas.montar_aulas_da_turma(turma_id)["aulas"]

    assert sorted(a["status"] for a in aulas) == ["alto", "atencao", "moderado"]


# --- _buscar_sessao_com_turma -------------------------------------------------
# Busca de apoio dos montadores. Testada direto porque e' ela que carrega a
# decisao central desta task: horario/materia vem da AULA da sessao, via LEFT
# JOIN — INNER JOIN aqui esconderia toda sessao com aula_id NULL.

def test_buscar_sessao_com_turma_traz_contexto_da_aula(banco_temporario):
    turma_id = _criar_turma(nome="32TB", sala_id="sala_32A")
    materia_id = _criar_materia("Historia")
    aula_id = _criar_aula(turma_id, hora_inicio="14:00", hora_fim="15:40",
                          materia_id=materia_id)
    sessao_id = _criar_sessao(turma_id, aula_id=aula_id)

    linha = consultas._buscar_sessao_com_turma(sessao_id)

    assert linha["turma_nome"] == "32TB"
    assert linha["sala_id"] == "sala_32A"
    assert linha["aula_id"] == aula_id
    assert linha["hora_inicio"] == "14:00"
    assert linha["hora_fim"] == "15:40"
    assert linha["materia_nome"] == "Historia"


def test_buscar_sessao_com_turma_sem_aula_traz_nulos_mas_acha_a_sessao(banco_temporario):
    turma_id = _criar_turma(nome="32TB")
    sessao_id = _criar_sessao(turma_id)  # aula_id NULL

    linha = consultas._buscar_sessao_com_turma(sessao_id)

    assert linha is not None  # a sessao NAO pode desaparecer
    assert linha["turma_nome"] == "32TB"
    assert linha["aula_id"] is None
    assert linha["hora_inicio"] is None
    assert linha["hora_fim"] is None
    assert linha["materia_nome"] is None


def test_buscar_sessao_com_turma_inexistente_devolve_none(banco_temporario):
    assert consultas._buscar_sessao_com_turma(999) is None


# --- montar_chamada_da_sessao ------------------------------------------------

def test_montar_chamada_sessao_inexistente_devolve_none(banco_temporario):
    assert consultas.montar_chamada_da_sessao(999) is None


def test_montar_chamada_resumo_e_alunos(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    _criar_aluno("RA2", "Bruno", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "RA1", presente=1, detectado=1)
    _marcar_chamada(sessao_id, "RA2", presente=0)

    resultado = consultas.montar_chamada_da_sessao(sessao_id)

    assert resultado["resumo"] == {
        "total": 2,
        "presentes": 1,
        "ausentes": 1,
        "detectados_automaticamente": 1,
        "presenca_pct": 50.0,
    }
    ana = resultado["alunos"][0]
    assert ana["nome"] == "Ana"
    assert ana["presente"] == 1
    # Unica sessao encerrada = o proprio historico dela (presente): 100%.
    assert ana["frequencia_pct"] == 100.0


def test_montar_chamada_frequencia_sem_historico_devolve_none(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id, "2026-07-10 08:00:00", None)  # nao encerrada
    _marcar_chamada(sessao_id, "RA1", presente=1)

    aluno = consultas.montar_chamada_da_sessao(sessao_id)["alunos"][0]

    # Sem sessao encerrada nao ha historico — None ("—" no site), nunca 0%.
    assert aluno["frequencia_pct"] is None


def test_montar_chamada_comparativo_exclui_a_propria_sessao(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    anterior = _criar_sessao(turma_id, "2026-07-03 08:00:00", "2026-07-03 09:40:00")
    _marcar_chamada(anterior, "RA1", presente=1)  # 100% na aula anterior
    atual = _criar_sessao(turma_id)
    _marcar_chamada(atual, "RA1", presente=0)  # 0% hoje

    comparativo = consultas.montar_chamada_da_sessao(atual)["comparativo"]

    assert comparativo["hoje_pct"] == 0.0
    assert comparativo["media_historica_pct"] == 100.0


def test_montar_chamada_sessao_expoe_horario_e_materia_do_bloco_sessao(banco_temporario):
    """O bloco "sessao" do card de Chamada usa o mesmo vocabulario de "Minhas
    Aulas" (hora_inicio/hora_fim/materia). Com aula vinculada, os tres campos
    trazem o valor real; sem aula (aula_id NULL), as tres chaves continuam
    presentes e valem None — nunca desaparecem do dict."""
    turma_id = _criar_turma()
    materia_id = _criar_materia("Biologia")
    aula_id = _criar_aula(turma_id, hora_inicio="08:00", hora_fim="09:40", materia_id=materia_id)
    com_aula = _criar_sessao(turma_id, aula_id=aula_id)
    sem_aula = _criar_sessao(turma_id, "2026-07-11 08:00:00", "2026-07-11 09:40:00")

    bloco_com_aula = consultas.montar_chamada_da_sessao(com_aula)["sessao"]
    assert bloco_com_aula["hora_inicio"] == "08:00"
    assert bloco_com_aula["hora_fim"] == "09:40"
    assert bloco_com_aula["materia"] == "Biologia"

    bloco_sem_aula = consultas.montar_chamada_da_sessao(sem_aula)["sessao"]
    assert "hora_inicio" in bloco_sem_aula
    assert bloco_sem_aula["hora_inicio"] is None
    assert "hora_fim" in bloco_sem_aula
    assert bloco_sem_aula["hora_fim"] is None
    assert "materia" in bloco_sem_aula
    assert bloco_sem_aula["materia"] is None


# --- montar_relatorio_da_sessao ----------------------------------------------

def test_montar_relatorio_sessao_inexistente_devolve_none(banco_temporario):
    assert consultas.montar_relatorio_da_sessao(999) is None


def test_montar_relatorio_sem_leituras_vem_com_nones(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    relatorio = consultas.montar_relatorio_da_sessao(sessao_id)

    assert relatorio["engajamento_medio_pct"] is None
    assert relatorio["pico_atencao"] is None
    assert relatorio["queda_atencao"] is None
    assert relatorio["tempo_foco_minutos"] is None
    assert relatorio["linha_do_tempo"] == []
    assert relatorio["recomendacoes"] == []
    assert relatorio["feed_insights"] == []


def test_montar_relatorio_calcula_campos_das_leituras(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "RA1", presente=1, detectado=1)
    _gravar_engajamento("sala_32A", "2026-07-10 08:00:10", {"atento": 0.9, "desatento": 0.1})
    _gravar_engajamento("sala_32A", "2026-07-10 08:00:40", {"atento": 0.7, "desatento": 0.3})
    _gravar_engajamento("sala_32A", "2026-07-10 08:01:10", {"atento": 0.4, "desatento": 0.6})

    relatorio = consultas.montar_relatorio_da_sessao(sessao_id)

    # media de atento = (0.9+0.7+0.4)/3 = 0.6667 -> 67
    assert relatorio["engajamento_medio_pct"] == 67
    assert relatorio["pico_atencao"] == {"minuto": 0, "horario": "08:00", "atencao_pct": 80}
    assert relatorio["queda_atencao"] == {"minuto": 1, "horario": "08:01", "atencao_pct": 40}
    assert relatorio["tempo_foco_minutos"] == 1  # so' o minuto 0 (80 >= 70)
    assert len(relatorio["linha_do_tempo"]) == 2
    assert relatorio["presenca"]["presentes"] == 1
    assert relatorio["presenca"]["total"] == 1


def test_montar_relatorio_de_sessao_com_aula_continua_completo(banco_temporario):
    """O relatorio depende de sessao["sala_id"] pra buscar o engajamento; o LEFT
    JOIN novo em aulas/materias nao pode atrapalhar quando a aula existe."""
    turma_id = _criar_turma()
    materia_id = _criar_materia("Biologia")
    aula_id = _criar_aula(turma_id, hora_inicio="08:00", hora_fim="09:40",
                          materia_id=materia_id)
    sessao_id = _criar_sessao(turma_id, aula_id=aula_id)
    _gravar_engajamento("sala_32A", "2026-07-10 08:00:10", {"atento": 0.9, "desatento": 0.1})

    relatorio = consultas.montar_relatorio_da_sessao(sessao_id)

    assert relatorio["sessao"]["id"] == sessao_id
    assert relatorio["engajamento_medio_pct"] == 90
    # Privacidade: nada de RA nos blocos coletivos do relatorio.
    assert "ra" not in relatorio["presenca"]
    assert all("ra" not in ponto for ponto in relatorio["linha_do_tempo"])


def test_montar_relatorio_traduz_insights_gravados(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _gravar_insight("sala_32A", sessao_id, "recomendacao", {"recomendacoes": ["Faça uma pausa"]})
    _gravar_insight("sala_32A", sessao_id, "queda_atencao",
                    {"janelas": [{"minuto_inicio": 25, "minuto_fim": 30, "pico": 0.65}]})
    _gravar_insight("sala_32A", sessao_id, "comparativo_sessoes",
                    {"desatencao_media_sessao": 0.2, "desatencao_media_historica": 0.3,
                     "tendencia": "melhorou"})

    relatorio = consultas.montar_relatorio_da_sessao(sessao_id)

    assert relatorio["recomendacoes"] == ["Faça uma pausa"]
    assert relatorio["feed_insights"] == [{
        "tipo": "queda_atencao",
        "titulo": "Dispersão detectada",
        "minuto_inicio": 25,
        "minuto_fim": 30,
        "pico_desatencao_pct": 65,
        # O site renderiza "descricao" direto; sem ela o item saia' com o
        # subtitulo em branco na tela.
        "descricao": "Entre os minutos 25 e 30, até 65% da turma dispersa.",
    }]
    # menos desatencao que o historico (0.2 < 0.3) = engajamento melhorou +10
    assert relatorio["variacao_vs_historico_pct"] == 10


def test_janela_de_um_minuto_so_nao_diz_entre_15_e_15(banco_temporario):
    # Visto no relatorio real (01/10/2026): "Entre os minutos 15 e 15".
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _gravar_insight("sala_32A", sessao_id, "queda_atencao",
                    {"janelas": [{"minuto_inicio": 15, "minuto_fim": 15, "pico": 0.82}]})

    feed = consultas.montar_relatorio_da_sessao(sessao_id)["feed_insights"]

    assert feed[0]["descricao"] == "No minuto 15, até 82% da turma dispersa."


def test_montar_relatorio_anuncia_modos_que_nao_medem_atencao(banco_temporario):
    """Trocas pra Descanso/Prova entram no feed; Aula nao.

    Sem estes eventos o professor ve' um vao no engajamento e acha que o dado
    se perdeu — o feed e' o que explica que ali a atencao nao estava sendo
    medida de proposito (ver cupcam/modos.py).

    Aula fica de fora porque e' o padrao e mediu tudo normalmente: anuncia-la
    so' encheria o feed de ruido.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    banco.registrar_modo(sessao_id, "aula")
    banco.registrar_modo(sessao_id, "descanso")
    banco.registrar_modo(sessao_id, "prova")

    feed = consultas.montar_relatorio_da_sessao(sessao_id)["feed_insights"]

    assert [evento["tipo"] for evento in feed] == ["modo_descanso", "modo_prova"]
    # Titulo sai do DESCRICOES do backend, nao de texto repetido aqui.
    assert feed[0]["titulo"] == "Modo Descanso ativado"
    # Periodo fechado tem fim; o ultimo, ainda aberto, vem com None.
    assert feed[0]["encerrado_em"] is not None
    assert feed[1]["encerrado_em"] is None


def _registrar_periodo_de_modo(sessao_id, modo, iniciado_em, encerrado_em=None):
    """Insere um periodo com horario CONTROLADO.

    banco.registrar_modo usa datetime('now'), que nao serve pra checar minuto —
    aqui o teste precisa de horarios fixos pra conferir a conversao.
    """
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO sessao_modos (sessao_id, modo, iniciado_em, encerrado_em) "
            "VALUES (?, ?, ?, ?)",
            (sessao_id, modo, iniciado_em, encerrado_em),
        )


def test_montar_relatorio_expoe_periodos_sem_medicao_em_minutos(banco_temporario):
    """O grafico do site precisa dos minutos pra marcar a faixa e CORTAR a curva.

    Sem isso a linha do tempo liga o ponto anterior ao Descanso com o posterior,
    desenhando uma queda de atencao que nunca foi medida.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 09:40:00")
    _registrar_periodo_de_modo(sessao_id, "aula", "2026-07-10 08:00:00", "2026-07-10 08:20:00")
    _registrar_periodo_de_modo(sessao_id, "descanso", "2026-07-10 08:20:00", "2026-07-10 08:50:00")

    relatorio = consultas.montar_relatorio_da_sessao(sessao_id)

    assert relatorio["periodos_sem_medicao"] == [
        {
            "modo": "descanso",
            "rotulo": "Descanso",
            "cor": "ambar",
            "minuto_inicio": 20,
            "minuto_fim": 50,
            "horario_inicio": "08:20",
            "horario_fim": "08:50",
        }
    ]


def test_montar_relatorio_sem_troca_de_modo_nao_tem_periodo(banco_temporario):
    """Aula normal: a chave existe (o site sempre itera) e vem vazia."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    assert consultas.montar_relatorio_da_sessao(sessao_id)["periodos_sem_medicao"] == []


def test_montar_relatorio_descreve_o_periodo_de_modo_no_feed(banco_temporario):
    """O feed mostra "descricao" logo abaixo do titulo; sem ela o item aparecia
    com o subtitulo em branco, escondendo justamente o horario do vao."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 09:40:00")
    _registrar_periodo_de_modo(sessao_id, "descanso", "2026-07-10 08:20:00", "2026-07-10 08:50:00")
    _registrar_periodo_de_modo(sessao_id, "prova", "2026-07-10 09:00:00")

    feed = consultas.montar_relatorio_da_sessao(sessao_id)["feed_insights"]

    assert feed[0]["descricao"] == "Das 08:20 às 08:50 a atenção não foi medida."
    # Modo ainda em aberto muda o tempo do verbo em vez de mostrar meio intervalo.
    assert feed[1]["descricao"] == "Desde as 09:00 a atenção não está sendo medida."


def test_montar_relatorio_expoe_horario_e_materia_do_bloco_sessao(banco_temporario):
    """Mesmo vocabulario da tela de Chamada e do card de "Minhas Aulas"
    (hora_inicio/hora_fim/materia) dentro do bloco "sessao" do Relatorio. Com
    aula vinculada os tres campos vem preenchidos; sem aula (aula_id NULL) as
    tres chaves continuam existindo no dict, valendo None."""
    turma_id = _criar_turma()
    materia_id = _criar_materia("Historia")
    aula_id = _criar_aula(turma_id, hora_inicio="14:00", hora_fim="15:40", materia_id=materia_id)
    com_aula = _criar_sessao(turma_id, aula_id=aula_id)
    sem_aula = _criar_sessao(turma_id, "2026-07-11 08:00:00", "2026-07-11 09:40:00")

    bloco_com_aula = consultas.montar_relatorio_da_sessao(com_aula)["sessao"]
    assert bloco_com_aula["hora_inicio"] == "14:00"
    assert bloco_com_aula["hora_fim"] == "15:40"
    assert bloco_com_aula["materia"] == "Historia"

    bloco_sem_aula = consultas.montar_relatorio_da_sessao(sem_aula)["sessao"]
    assert "hora_inicio" in bloco_sem_aula
    assert bloco_sem_aula["hora_inicio"] is None
    assert "hora_fim" in bloco_sem_aula
    assert bloco_sem_aula["hora_fim"] is None
    assert "materia" in bloco_sem_aula
    assert bloco_sem_aula["materia"] is None


# --- montar_estatisticas_da_turma --------------------------------------------

def test_montar_estatisticas_turma_inexistente_devolve_none(banco_temporario):
    assert consultas.montar_estatisticas_da_turma(999) is None


def test_montar_estatisticas_conta_aulas_e_alunos(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    _criar_aluno("RA2", "Bruno", turma_id)
    _criar_sessao(turma_id, "2026-07-03 08:00:00", "2026-07-03 09:40:00")
    _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 09:40:00")

    estatisticas = consultas.montar_estatisticas_da_turma(turma_id)

    assert estatisticas["aulas_monitoradas"] == 2
    assert estatisticas["alunos_analisados"] == 2
    assert estatisticas["primeira_sessao"] == "2026-07-03 08:00:00"
    assert estatisticas["ultima_sessao"] == "2026-07-10 08:00:00"


def test_montar_estatisticas_calcula_frequencia_media_da_turma(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    _criar_aluno("RA2", "Bruno", turma_id)
    sessao_1 = _criar_sessao(turma_id, "2026-07-03 08:00:00", "2026-07-03 09:40:00")
    sessao_2 = _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 09:40:00")

    # 3 presencas em 4 registros de chamada = 75%.
    _marcar_chamada(sessao_1, "RA1", presente=1)
    _marcar_chamada(sessao_1, "RA2", presente=1)
    _marcar_chamada(sessao_2, "RA1", presente=1)
    _marcar_chamada(sessao_2, "RA2", presente=0)

    estatisticas = consultas.montar_estatisticas_da_turma(turma_id)

    assert estatisticas["frequencia_media_pct"] == 75.0
    assert estatisticas["presencas_registradas"] == 3
    assert estatisticas["chamadas_registradas"] == 4


def test_montar_estatisticas_sem_chamada_devolve_frequencia_none(banco_temporario):
    """Sem chamada nenhuma, a frequencia e' None — nunca 0.0.

    0.0 afirmaria "a turma inteira faltou"; o fato e' que nada foi medido.
    """
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    _criar_sessao(turma_id, "2026-07-03 08:00:00", "2026-07-03 09:40:00")

    estatisticas = consultas.montar_estatisticas_da_turma(turma_id)

    assert estatisticas["frequencia_media_pct"] is None
    assert estatisticas["chamadas_registradas"] == 0


def test_montar_estatisticas_frequencia_ignora_chamada_de_outra_turma(banco_temporario):
    """A chamada e' contada pela SESSAO, nao pela turma atual do aluno.

    Aluno que muda de turma leva o RA junto; se o vinculo fosse por
    `alunos.turma_id`, o historico dele migraria e mudaria a frequencia de
    duas turmas de uma vez. A sessao registra onde a chamada aconteceu.
    """
    turma_a = _criar_turma(nome="Turma A", sala_id="sala_a")
    turma_b = _criar_turma(nome="Turma B", sala_id="sala_b")
    _criar_aluno("RA1", "Ana", turma_a)
    _criar_aluno("RA2", "Bruno", turma_b)

    sessao_a = _criar_sessao(turma_a, "2026-07-03 08:00:00", "2026-07-03 09:40:00")
    sessao_b = _criar_sessao(turma_b, "2026-07-03 10:00:00", "2026-07-03 11:40:00")
    _marcar_chamada(sessao_a, "RA1", presente=1)
    _marcar_chamada(sessao_b, "RA2", presente=0)

    assert consultas.montar_estatisticas_da_turma(turma_a)["frequencia_media_pct"] == 100.0
    assert consultas.montar_estatisticas_da_turma(turma_b)["frequencia_media_pct"] == 0.0


# --- montar_visao_admin -------------------------------------------------------

def test_montar_visao_admin_banco_vazio_devolve_listas_vazias_e_totais_zero(banco_temporario):
    resultado = consultas.montar_visao_admin()

    assert resultado == {
        "turmas": [],
        "alunos": [],
        "totais": {"turmas": 0, "alunos": 0},
    }


def test_montar_visao_admin_turmas_com_contagem_de_alunos(banco_temporario):
    turma_a = _criar_turma(nome="32TB - Biologia", sala_id="sala_32A")
    turma_b = _criar_turma(nome="10A - Matematica", sala_id="sala_10A")
    # Aulas de proposito: a visao admin lista TURMAS (identidade), sem agenda —
    # a grade vem por listar_aulas_da_turma quando o site abre uma turma.
    _criar_aula(turma_a, dia_semana=1, hora_inicio="08:00", hora_fim="09:40")
    _criar_aula(turma_b, dia_semana=5, hora_inicio="10:00", hora_fim="11:40")
    _criar_aluno("RA1", "Ana", turma_a)
    _criar_aluno("RA2", "Bruno", turma_a)
    _criar_aluno("RA3", "Carla", turma_b)

    resultado = consultas.montar_visao_admin()

    # Ordenadas por nome: "10A - Matematica" vem antes de "32TB - Biologia".
    assert [t["nome"] for t in resultado["turmas"]] == ["10A - Matematica", "32TB - Biologia"]

    turma_b_visao = resultado["turmas"][0]
    assert turma_b_visao == {
        "id": turma_b,
        "nome": "10A - Matematica",
        "sala_id": "sala_10A",
        "total_alunos": 1,
    }

    turma_a_visao = resultado["turmas"][1]
    assert turma_a_visao["id"] == turma_a
    assert turma_a_visao["total_alunos"] == 2


def test_montar_visao_admin_turma_com_duas_aulas_aparece_uma_vez(banco_temporario):
    """Duas aulas na mesma turma nao podem duplicar a linha da turma nem inflar
    total_alunos — a visao admin nao junta com aulas de proposito."""
    turma_id = _criar_turma(nome="Turma Cheia")
    _criar_aula(turma_id, dia_semana=1, hora_inicio="08:00", hora_fim="09:40")
    _criar_aula(turma_id, dia_semana=3, hora_inicio="10:00", hora_fim="11:40")
    _criar_aluno("RA1", "Ana", turma_id)

    resultado = consultas.montar_visao_admin()

    assert len(resultado["turmas"]) == 1
    assert resultado["turmas"][0]["total_alunos"] == 1
    assert resultado["totais"]["turmas"] == 1


def test_montar_visao_admin_turma_sem_aluno_tem_total_zero(banco_temporario):
    _criar_turma(nome="Turma Vazia")

    resultado = consultas.montar_visao_admin()

    assert resultado["turmas"][0]["total_alunos"] == 0


def test_montar_visao_admin_alunos_ordenados_por_nome_com_turma_id(banco_temporario):
    turma_a = _criar_turma(nome="Turma A")
    turma_b = _criar_turma(nome="Turma B")
    _criar_aluno("RA2", "Nicolas", turma_a)
    _criar_aluno("RA1", "Guilherme", turma_b)

    resultado = consultas.montar_visao_admin()

    assert resultado["alunos"] == [
        {"ra": "RA1", "nome": "Guilherme", "turma_id": turma_b, "tem_reconhecimento": False},
        {"ra": "RA2", "nome": "Nicolas", "turma_id": turma_a, "tem_reconhecimento": False},
    ]


def test_montar_visao_admin_totais_refletem_contagens_gerais(banco_temporario):
    turma_a = _criar_turma(nome="Turma A")
    turma_b = _criar_turma(nome="Turma B")
    _criar_aluno("RA1", "Ana", turma_a)
    _criar_aluno("RA2", "Bruno", turma_a)
    _criar_aluno("RA3", "Carla", turma_b)

    resultado = consultas.montar_visao_admin()

    assert resultado["totais"] == {"turmas": 2, "alunos": 3}


def test_visao_marca_tem_reconhecimento_por_aluno(banco_temporario):
    inicializar_banco()
    tid = cadastrar_turma("T1", "SALA-1")
    cadastrar_aluno_por_id("111", "Com", tid, embedding=b"emb", thumb=b"t")
    cadastrar_aluno_por_id("222", "Sem", tid, embedding=None, thumb=None)
    visao = montar_visao_admin()
    por_ra = {a["ra"]: a for a in visao["alunos"]}
    assert por_ra["111"]["tem_reconhecimento"] is True
    assert por_ra["222"]["tem_reconhecimento"] is False


# --- buscar_sessao_aberta -----------------------------------------------------

def test_buscar_sessao_aberta_sem_sessao_devolve_none(banco_temporario):
    assert consultas.buscar_sessao_aberta() is None


def test_buscar_sessao_aberta_ignora_sessao_ja_encerrada(banco_temporario):
    turma_id = _criar_turma()
    _criar_sessao(turma_id)  # usa os defaults: encerrada_em preenchido

    assert consultas.buscar_sessao_aberta() is None


def test_buscar_sessao_aberta_devolve_a_em_curso(banco_temporario):
    turma_id = _criar_turma(nome="3B")
    sessao_id = _criar_sessao(turma_id, encerrada_em=None)

    aberta = consultas.buscar_sessao_aberta()

    assert aberta == {"sessao_id": sessao_id, "turma_id": turma_id, "turma_nome": "3B"}

    banco.encerrar_sessao(sessao_id)

    assert consultas.buscar_sessao_aberta() is None


def test_buscar_thumb_devolve_bytes_ou_none(banco_temporario):
    inicializar_banco()
    tid = cadastrar_turma("T1", "SALA-1")
    cadastrar_aluno_por_id("111", "Com", tid, embedding=b"emb", thumb=b"thumbjpeg")
    cadastrar_aluno_por_id("222", "Sem", tid, embedding=None, thumb=None)
    assert buscar_thumb_do_aluno("111") == b"thumbjpeg"
    assert buscar_thumb_do_aluno("222") is None
    assert buscar_thumb_do_aluno("999") is None


def test_montar_transcricao_junta_dados_da_aula(banco_temporario):
    """O chat precisa de turma e materia pro prompt saber de que aula se fala."""
    turma_id = _criar_turma("12A")
    materia_id = _criar_materia("Biologia")
    aula_id = _criar_aula(turma_id, materia_id=materia_id)
    sessao_id = _criar_sessao(turma_id, aula_id=aula_id)
    banco.gravar_transcricao(
        sessao_id, texto="Hoje vimos mitose.", modelo="parakeet", duracao_seg=60,
        trechos=[{"segundo_inicio": 0, "segundo_fim": 4, "texto": "Hoje vimos mitose."}],
    )

    resultado = consultas.montar_transcricao_da_sessao(sessao_id)

    assert resultado["texto"] == "Hoje vimos mitose."
    assert resultado["turma"] == "12A"
    assert resultado["materia"] == "Biologia"
    assert resultado["modelo"] == "parakeet"
    assert len(resultado["trechos"]) == 1


def test_montar_transcricao_de_sessao_sem_audio_devolve_none(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    assert consultas.montar_transcricao_da_sessao(sessao_id) is None


def test_montar_transcricao_de_sessao_inexistente_devolve_none(banco_temporario):
    assert consultas.montar_transcricao_da_sessao(9999) is None


def test_transcricao_orfa_e_lida_como_falha(banco_temporario):
    """Processo morto no meio (queda de energia) deixa a linha em
    'transcrevendo' pra sempre. Passado o prazo, a leitura a apresenta como
    falha reprocessavel — senao a tela ficaria "transcrevendo" eternamente."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    transcricao_id = banco.iniciar_transcricao(sessao_id)
    with banco.get_connection() as conn:
        # 85s de audio x fator 10 = 850s de prazo. 2h atras esta muito vencido.
        conn.execute(
            "UPDATE transcricoes SET duracao_seg = 85, "
            "gerada_em = datetime('now','localtime','-2 hours') WHERE id = ?",
            (transcricao_id,),
        )

    resultado = consultas.montar_transcricao_da_sessao(sessao_id)

    assert resultado["estado"] == banco.ESTADO_FALHOU
    # A mensagem diz que o PRAZO venceu, sem afirmar por que (ver
    # test_timeout_da_transcricao_nao_afirma_que_o_processo_morreu).
    assert "prazo" in resultado["erro"]


def test_transcricao_recem_iniciada_continua_transcrevendo(banco_temporario):
    """Dentro do prazo, continua 'transcrevendo' — marcar como falha uma
    transcricao que ainda esta rodando seria pior que esperar demais."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    banco.iniciar_transcricao(sessao_id)

    resultado = consultas.montar_transcricao_da_sessao(sessao_id)

    assert resultado["estado"] == banco.ESTADO_TRANSCREVENDO


def test_transcricao_pronta_nao_e_afetada_pelo_timeout(banco_temporario):
    """Uma transcricao antiga e concluida continua pronta — o timeout so' vale
    pra quem ficou preso em 'transcrevendo'."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    transcricao_id = banco.iniciar_transcricao(sessao_id)
    banco.concluir_transcricao(
        transcricao_id, texto="aula antiga", modelo="parakeet", duracao_seg=85, trechos=[]
    )
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE transcricoes SET gerada_em = datetime('now','localtime','-30 days') "
            "WHERE id = ?",
            (transcricao_id,),
        )

    resultado = consultas.montar_transcricao_da_sessao(sessao_id)

    assert resultado["estado"] == banco.ESTADO_PRONTA
    assert resultado["texto"] == "aula antiga"


def test_transcricao_sem_duracao_usa_prazo_minimo(banco_temporario):
    """duracao_seg e' NULL enquanto a transcricao roda se o WAV nao pode ser
    medido. Sem o piso o prazo seria zero (0 * fator = 0) e uma transcricao
    recem-iniciada ja nasceria vencida. 60s de recuo fica dentro do piso de
    600s mas venceria um prazo zero, entao so' o piso mantem 'transcrevendo'."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    transcricao_id = banco.iniciar_transcricao(sessao_id)  # duracao_seg fica NULL
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE transcricoes SET gerada_em = datetime('now','localtime','-60 seconds') "
            "WHERE id = ?",
            (transcricao_id,),
        )

    resultado = consultas.montar_transcricao_da_sessao(sessao_id)

    assert resultado["estado"] == banco.ESTADO_TRANSCREVENDO


def test_aula_longa_ganha_prazo_proporcional_a_duracao(banco_temporario):
    """Uma aula de 90 min ainda transcrevendo ha 1h continua 'transcrevendo'.

    Este era o bug do FATOR_TIMEOUT_TRANSCRICAO virar codigo morto: o INSERT
    gravava duracao_seg NULL, entao o prazo caia sempre no piso de 600s e uma
    transcricao legitima de aula longa aparecia como "falhou" apos 10 min. A
    tela entao oferecia "Tentar de novo", e o 409 da rota nao protegia — o
    estado efetivo ja nao era 'transcrevendo'. Resultado: dois subprocessos
    sobre o mesmo WAV, trechos duplicados na mesma transcricao_id.

    5400s x fator 10 = 15h de prazo; 1h de recuo cabe folgado. Sem a duracao no
    iniciar, o prazo seria 600s e 1h ja teria vencido.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    transcricao_id = banco.iniciar_transcricao(sessao_id, duracao_seg=5400)
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE transcricoes SET gerada_em = datetime('now','localtime','-1 hour') "
            "WHERE id = ?",
            (transcricao_id,),
        )

    resultado = consultas.montar_transcricao_da_sessao(sessao_id)

    assert resultado["estado"] == banco.ESTADO_TRANSCREVENDO


def test_montar_aulas_da_turma_traz_o_horario_REAL_da_sessao(banco_temporario):
    """O card precisa dos dois horarios: o agendado e o que de fato aconteceu.

    Ate 31/07/2026 so' existia o da GRADE (`aulas.hora_inicio`), entao uma aula
    que comecou atrasada ou terminou cedo aparecia com o horario planejado — e a
    sessao ligada na mao, sem aula vinculada, nao mostrava horario nenhum.
    """
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id, hora_inicio="08:00", hora_fim="09:40")
    _criar_sessao(
        turma_id,
        iniciada_em="2026-07-10 08:07:00",
        encerrada_em="2026-07-10 09:31:00",
        aula_id=aula_id,
    )

    card = consultas.montar_aulas_da_turma(turma_id)["aulas"][0]

    assert card["hora_inicio"] == "08:00", "o agendado continua vindo da grade"
    assert card["hora_fim"] == "09:40"
    assert card["hora_real_inicio"] == "08:07"
    assert card["hora_real_fim"] == "09:31"


def test_montar_aulas_da_turma_sessao_manual_tem_horario_real(banco_temporario):
    """Sessao sem aula vinculada nao tem horario agendado, mas TEM horario real.

    E' o caso da camera ligada na mao: antes o card ficava sem horario nenhum,
    embora o banco sempre soubesse a que horas aquilo rodou.
    """
    turma_id = _criar_turma()
    _criar_sessao(
        turma_id, iniciada_em="2026-07-10 14:02:00", encerrada_em="2026-07-10 15:45:00"
    )

    card = consultas.montar_aulas_da_turma(turma_id)["aulas"][0]

    assert card["hora_inicio"] is None
    assert card["hora_real_inicio"] == "14:02"
    assert card["hora_real_fim"] == "15:45"


def test_montar_aulas_da_turma_aula_em_andamento_nao_tem_fim_real(banco_temporario):
    """Aula rodando agora nao terminou: o fim real e' None, nunca 'agora'.

    Inventar um fim faria o card afirmar que a aula acabou num horario em que
    ela ainda estava acontecendo.
    """
    turma_id = _criar_turma()
    _criar_sessao(turma_id, iniciada_em="2026-07-10 10:00:00", encerrada_em=None)

    card = consultas.montar_aulas_da_turma(turma_id)["aulas"][0]

    assert card["em_andamento"] is True
    assert card["hora_real_inicio"] == "10:00"
    assert card["hora_real_fim"] is None


# --- Aluno cadastrado DEPOIS do inicio da sessao (bug de 03/08/2026) ---------

def test_aluno_cadastrado_depois_do_inicio_aparece_na_chamada(banco_temporario):
    """A tela de Chamada precisa mostrar os alunos ATUAIS da turma.

    Bug visto pelo usuario em 03/08/2026: a coordenacao cadastrou 3 alunos na
    12A e nenhum aparecia na chamada. Causa: iniciar_sessao() cria as linhas de
    `chamada` uma vez, no comeco da aula — quem entra na turma depois nunca
    ganha linha naquela sessao, e a consulta partia de `chamada`, entao o aluno
    sumia da tela.

    A correcao parte de `alunos` (quem esta na turma AGORA) e traz a presenca
    por LEFT JOIN. Sem linha de chamada = ausente, que e' o default correto.
    """
    turma_id = _criar_turma()
    _criar_aluno("202601", "Guilherme", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "202601", presente=1, detectado=1)

    # Cadastrado DEPOIS da sessao comecar: nao tem linha em `chamada`.
    _criar_aluno("202699", "Aluno Novo", turma_id)

    chamada = consultas.buscar_chamada_da_sessao(sessao_id)

    ras = [linha["ra"] for linha in chamada]
    assert "202699" in ras
    novo = next(l for l in chamada if l["ra"] == "202699")
    assert novo["presente"] == 0
    assert novo["detectado_automaticamente"] == 0
    assert novo["confirmado_professor"] == 0


def test_aluno_de_outra_turma_nao_entra_na_chamada(banco_temporario):
    """Partir de `alunos` nao pode vazar aluno de turma vizinha pra sessao."""
    turma_id = _criar_turma()
    outra_turma = _criar_turma(nome="9B", sala_id="sala_9B")
    _criar_aluno("202601", "Guilherme", turma_id)
    _criar_aluno("909090", "De Outra Turma", outra_turma)
    sessao_id = _criar_sessao(turma_id)

    ras = [linha["ra"] for linha in consultas.buscar_chamada_da_sessao(sessao_id)]

    assert ras == ["202601"]


def test_contagem_da_tela_conta_o_aluno_novo(banco_temporario):
    """O total da tela vinha das linhas de chamada — ficava menor que a turma."""
    turma_id = _criar_turma()
    _criar_aluno("202601", "Guilherme", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "202601", presente=1)
    _criar_aluno("202699", "Aluno Novo", turma_id)

    montada = consultas.montar_chamada_da_sessao(sessao_id)

    assert montada["resumo"]["total"] == 2
    assert montada["resumo"]["presentes"] == 1


def test_aluno_movido_para_outra_turma_sai_da_chamada(banco_temporario):
    """Aluno transferido nao pode continuar na chamada da turma antiga.

    Efeito colateral de partir de `alunos`: a lista passa a refletir a turma
    ATUAL, o que e' o comportamento certo — a chamada de hoje e' de quem esta na
    turma hoje.
    """
    turma_id = _criar_turma()
    outra_turma = _criar_turma(nome="9B", sala_id="sala_9B")
    _criar_aluno("202601", "Guilherme", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "202601", presente=1)

    with banco.get_connection() as conn:
        conn.execute("UPDATE alunos SET turma_id = ? WHERE ra = ?", (outra_turma, "202601"))

    assert consultas.buscar_chamada_da_sessao(sessao_id) == []


# --- montar_continuidade_da_turma (feature D) --------------------------------

def _registrar_conteudo(sessao_id, topicos=("mitose",), resumo="Explicou as fases.",
                        ate_onde="Parou na anáfase.", fonte="transcricao"):
    """Registro de conteudo da aula, do jeito que a feature C grava."""
    return banco.registrar_conteudo(
        sessao_id,
        topicos=list(topicos),
        resumo=resumo,
        ate_onde=ate_onde,
        fonte=fonte,
        modelo="gemini-teste",
    )


def test_continuidade_de_turma_inexistente_e_none(banco_temporario):
    assert consultas.montar_continuidade_da_turma(9999) is None


def test_continuidade_de_turma_sem_aula_vem_vazia(banco_temporario):
    """Turma nova nao e' erro: a tela mostra "nenhuma aula registrada ainda"."""
    turma_id = _criar_turma()

    resultado = consultas.montar_continuidade_da_turma(turma_id)

    assert resultado["turma"]["id"] == turma_id
    assert resultado["aulas"] == []
    assert resultado["ultima_aula"] is None
    assert resultado["total"] == 0


def test_continuidade_traz_a_mais_recente_como_ultima_aula(banco_temporario):
    turma_id = _criar_turma()
    antiga = _criar_sessao(turma_id, iniciada_em="2026-07-01 08:00:00")
    recente = _criar_sessao(turma_id, iniciada_em="2026-07-20 08:00:00")
    _registrar_conteudo(antiga, ate_onde="parou no comeco")
    _registrar_conteudo(recente, ate_onde="parou no fim")

    resultado = consultas.montar_continuidade_da_turma(turma_id)

    assert resultado["total"] == 2
    assert resultado["ultima_aula"]["ate_onde"] == "parou no fim"
    assert resultado["ultima_aula"]["sessao_id"] == recente
    # A ultima aparece repetida na lista de proposito (destaque + historico).
    assert resultado["aulas"][0]["sessao_id"] == recente
    assert resultado["aulas"][1]["sessao_id"] == antiga


def test_continuidade_nao_filtra_aula_sem_material(banco_temporario):
    """Quem filtra pro prompt e' ia.continuidade; a TELA mostra o historico todo.

    "Esta aula nao teve registro" e' informacao legitima pro professor.
    """
    turma_id = _criar_turma()
    sessao_boa = _criar_sessao(turma_id, iniciada_em="2026-07-20 08:00:00")
    sessao_vazia = _criar_sessao(turma_id, iniciada_em="2026-07-21 08:00:00")
    _registrar_conteudo(sessao_boa)
    _registrar_conteudo(sessao_vazia, topicos=(), resumo="", ate_onde="", fonte="nenhuma")

    resultado = consultas.montar_continuidade_da_turma(turma_id)

    assert resultado["total"] == 2
    assert resultado["ultima_aula"]["fonte"] == "nenhuma"


def test_continuidade_nao_mistura_outra_turma(banco_temporario):
    turma_id = _criar_turma()
    outra = _criar_turma(nome="9B", sala_id="sala_9B")
    minha = _criar_sessao(turma_id)
    alheia = _criar_sessao(outra)
    _registrar_conteudo(minha, ate_onde="minha aula")
    _registrar_conteudo(alheia, ate_onde="aula da outra turma")

    resultado = consultas.montar_continuidade_da_turma(turma_id)

    assert resultado["total"] == 1
    assert resultado["aulas"][0]["ate_onde"] == "minha aula"


def test_continuidade_devolve_topicos_como_lista(banco_temporario):
    """A coluna e' JSON no banco; quem consome nunca deve precisar saber disso."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _registrar_conteudo(sessao_id, topicos=("mitose", "meiose"))

    resultado = consultas.montar_continuidade_da_turma(turma_id)

    assert resultado["aulas"][0]["topicos"] == ["mitose", "meiose"]


# --- montar_diario_da_sessao (feature I) -------------------------------------

def test_diario_de_sessao_inexistente_e_none(banco_temporario):
    assert consultas.montar_diario_da_sessao(9999) is None


def test_diario_junta_conteudo_e_chamada(banco_temporario):
    turma_id = _criar_turma()
    _criar_aluno("202601", "Ana", turma_id)
    _criar_aluno("202602", "Bruno", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "202601", presente=1)
    _marcar_chamada(sessao_id, "202602", presente=0)
    _registrar_conteudo(sessao_id)

    resultado = consultas.montar_diario_da_sessao(sessao_id)

    assert resultado["chamada"]["total"] == 2
    assert resultado["chamada"]["presentes"] == 1
    assert resultado["chamada"]["ausentes"] == 1
    assert resultado["chamada"]["presenca_pct"] == 50.0
    assert [a["nome"] for a in resultado["chamada"]["nomes_ausentes"]] == ["Bruno"]
    assert resultado["conteudo"]["ate_onde"] == "Parou na anáfase."
    assert "Bruno" in resultado["texto"]


def test_diario_de_aula_sem_conteudo_ainda_sai(banco_temporario):
    """A presenca sozinha ja e' o que a escola cobra todo dia."""
    turma_id = _criar_turma()
    _criar_aluno("202601", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "202601", presente=1)

    resultado = consultas.montar_diario_da_sessao(sessao_id)

    assert resultado["conteudo"] is None
    assert resultado["chamada"]["presentes"] == 1
    assert "Não há registro do conteúdo desta aula." in resultado["texto"]


def test_diario_de_turma_sem_aluno_nao_divide_por_zero(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _registrar_conteudo(sessao_id)

    resultado = consultas.montar_diario_da_sessao(sessao_id)

    assert resultado["chamada"]["total"] == 0
    assert resultado["chamada"]["presenca_pct"] is None
    assert "Nenhum aluno cadastrado nesta turma." in resultado["texto"]


# --- montar_panorama_coordenacao ---------------------------------------------
#
# A tela de Coordenacao. O que estes testes travam NAO e' so' formato: e' a
# regra do CLAUDE.md de que coordenacao nunca vigia aluno nem professor.
# Por isso ha teste explicito de que engajamento, transcricao e conteudo de
# aula NAO saem daqui, e de que nada vem ordenado por desempenho.

def test_montar_panorama_banco_vazio_devolve_listas_vazias_e_totais_zero(banco_temporario):
    panorama = consultas.montar_panorama_coordenacao()

    assert panorama["turmas"] == []
    assert panorama["pendencias"] == []
    assert panorama["totais"] == {
        "turmas": 0,
        "alunos": 0,
        "materias": 0,
        "aulas_na_grade": 0,
        "sessoes_monitoradas": 0,
        "sessoes_em_aberto": 0,
    }


def test_montar_panorama_turma_traz_cadastro_e_frequencia(banco_temporario):
    turma_id = _criar_turma(nome="12A", sala_id="sala_12A")
    _criar_aula(turma_id)
    _criar_aluno("1", "Ana", turma_id)
    _criar_aluno("2", "Bruno", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "1", presente=1)
    _marcar_chamada(sessao_id, "2", presente=0)

    panorama = consultas.montar_panorama_coordenacao()

    assert len(panorama["turmas"]) == 1
    turma = panorama["turmas"][0]
    assert turma["id"] == turma_id
    assert turma["nome"] == "12A"
    assert turma["sala_id"] == "sala_12A"
    assert turma["total_alunos"] == 2
    assert turma["aulas_na_grade"] == 1
    assert turma["sessoes_monitoradas"] == 1
    # 1 presenca em 2 registros
    assert turma["frequencia_media_pct"] == 50.0


def test_montar_panorama_turma_sem_chamada_tem_frequencia_none_e_nao_zero(banco_temporario):
    """None e' "nada foi medido"; 0.0 afirmaria "a turma inteira faltou"."""
    turma_id = _criar_turma()
    _criar_sessao(turma_id)

    panorama = consultas.montar_panorama_coordenacao()

    assert panorama["turmas"][0]["frequencia_media_pct"] is None


def test_montar_panorama_turmas_ordenadas_por_nome_e_nao_por_desempenho(banco_temporario):
    """A ordem e' ALFABETICA, sempre.

    Ordenar por frequencia transformaria a lista num ranking de turmas — e
    como cada turma tem um professor atras, num ranking de professores. O
    CLAUDE.md proibe. Este teste existe pra que ninguem "melhore" a ordenacao
    depois sem perceber o que esta fazendo.
    """
    turma_a = _criar_turma(nome="Alfa", sala_id="sala_a")
    turma_z = _criar_turma(nome="Zulu", sala_id="sala_z")
    _criar_aluno("1", "Ana", turma_a)
    _criar_aluno("2", "Bruno", turma_z)
    # Alfa fica com frequencia BAIXA e Zulu com ALTA: num ranking, Zulu viria
    # primeiro. Na ordem alfabetica, Alfa vem — e e' isso que exigimos.
    sessao_a = _criar_sessao(turma_a)
    _marcar_chamada(sessao_a, "1", presente=0)
    sessao_z = _criar_sessao(turma_z)
    _marcar_chamada(sessao_z, "2", presente=1)

    panorama = consultas.montar_panorama_coordenacao()

    assert [t["nome"] for t in panorama["turmas"]] == ["Alfa", "Zulu"]


def test_montar_panorama_nao_expoe_engajamento_nem_conteudo_de_aula(banco_temporario):
    """Coordenacao nunca ve engajamento, transcricao ou conteudo de aula.

    Sao as tres travas do CLAUDE.md pra esta tela. O teste varre o retorno
    inteiro atras dos nomes proibidos em vez de checar campo por campo, pra
    pegar tambem um campo novo que alguem adicione no futuro.
    """
    turma_id = _criar_turma()
    _criar_aluno("1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "1", presente=1)
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame, percentuais_json) "
            "VALUES (?, ?, ?, ?)",
            ("sala_32A", "2026-07-10 08:10:00", 2.0, json.dumps({"atento": 80})),
        )

    panorama = consultas.montar_panorama_coordenacao()

    texto = json.dumps(panorama, ensure_ascii=False).lower()
    for proibido in ("engajamento", "atento", "desatento", "transcricao", "topicos", "resumo"):
        assert proibido not in texto, f"'{proibido}' vazou pro panorama da coordenacao"


def test_montar_panorama_nao_expoe_ra_de_aluno(banco_temporario):
    """O panorama e' agregado: nenhum aluno identificado sai daqui.

    A lista de alunos continua vindo por montar_visao_admin (cadastro), que e'
    outra coisa — la o RA e' o proprio dado que a tela edita.
    """
    turma_id = _criar_turma()
    _criar_aluno("303453", "Ana", turma_id)

    panorama = consultas.montar_panorama_coordenacao()

    assert "303453" not in json.dumps(panorama, ensure_ascii=False)


def test_montar_panorama_totais_da_escola(banco_temporario):
    turma_a = _criar_turma(nome="Alfa", sala_id="sala_a")
    turma_b = _criar_turma(nome="Beta", sala_id="sala_b")
    materia_id = _criar_materia("Biologia")
    _criar_aula(turma_a, materia_id=materia_id)
    _criar_aula(turma_b)
    _criar_aluno("1", "Ana", turma_a)
    _criar_sessao(turma_a)
    # Sessao ainda aberta: encerrada_em NULL.
    _criar_sessao(turma_b, encerrada_em=None)

    panorama = consultas.montar_panorama_coordenacao()

    assert panorama["totais"] == {
        "turmas": 2,
        "alunos": 1,
        "materias": 1,
        "aulas_na_grade": 2,
        "sessoes_monitoradas": 2,
        "sessoes_em_aberto": 1,
    }


# --- pendencias do panorama --------------------------------------------------
#
# Pendencia e' sempre "falta CONFIGURAR isto", nunca "esta turma vai mal".
# A diferenca importa: a primeira e' um fato sobre o sistema, a segunda seria
# um juizo sobre o professor daquela turma — que o CLAUDE.md proibe.

def _tipos(panorama):
    return [p["tipo"] for p in panorama["pendencias"]]


def test_pendencia_turma_sem_aluno(banco_temporario):
    turma_id = _criar_turma(nome="21TC")

    panorama = consultas.montar_panorama_coordenacao()

    pendencia = next(p for p in panorama["pendencias"] if p["tipo"] == "turma_sem_aluno")
    assert pendencia["turma_id"] == turma_id
    assert pendencia["turma_nome"] == "21TC"


def test_pendencia_turma_sem_grade(banco_temporario):
    """Turma sem aula cadastrada: a camera nunca vai saber que turma e' aquela."""
    turma_id = _criar_turma(nome="21TC")

    panorama = consultas.montar_panorama_coordenacao()

    pendencia = next(p for p in panorama["pendencias"] if p["tipo"] == "turma_sem_grade")
    assert pendencia["turma_id"] == turma_id


def test_turma_completa_nao_gera_pendencia(banco_temporario):
    turma_id = _criar_turma()
    _criar_aula(turma_id, materia_id=_criar_materia("Biologia"))
    _criar_aluno("1", "Ana", turma_id)
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO faces_cadastradas (aluno_ra, embedding) VALUES (?, ?)", ("1", b"x")
        )

    panorama = consultas.montar_panorama_coordenacao()

    assert panorama["pendencias"] == []


def test_pendencia_aulas_sem_materia_conta_e_nao_lista_turma(banco_temporario):
    """Aula sem materia e' pendencia AGREGADA: um contador, nao uma lista de turmas.

    Listar por turma aqui viraria "estas turmas estao mal configuradas", que e'
    a leitura que queremos evitar. O numero total responde "falta vincular
    materia" sem apontar ninguem.
    """
    turma_id = _criar_turma()
    _criar_aluno("1", "Ana", turma_id)
    _criar_aula(turma_id, dia_semana=1, materia_id=None)
    _criar_aula(turma_id, dia_semana=2, materia_id=None)

    panorama = consultas.montar_panorama_coordenacao()

    pendencia = next(p for p in panorama["pendencias"] if p["tipo"] == "aulas_sem_materia")
    assert pendencia["total"] == 2
    assert "turma_id" not in pendencia


def test_pendencia_alunos_sem_reconhecimento_e_agregada(banco_temporario):
    """Contador, nunca a lista de quem falta.

    Nomear os alunos aqui seria expor individuo numa tela de gestao — e a
    coordenacao nao precisa saber QUEM: precisa saber que faltam N cadastros.
    """
    turma_id = _criar_turma()
    _criar_aula(turma_id)
    _criar_aluno("1", "Ana", turma_id)
    _criar_aluno("2", "Bruno", turma_id)
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO faces_cadastradas (aluno_ra, embedding) VALUES (?, ?)", ("1", b"x")
        )

    panorama = consultas.montar_panorama_coordenacao()

    pendencia = next(
        p for p in panorama["pendencias"] if p["tipo"] == "alunos_sem_reconhecimento"
    )
    assert pendencia["total"] == 1
    texto = json.dumps(pendencia, ensure_ascii=False)
    assert "Bruno" not in texto and "2" not in texto.replace('"total": 1', "")


def test_pendencia_sessao_em_aberto(banco_temporario):
    """Camera ligada e nunca encerrada — o unico alerta OPERACIONAL da tela."""
    turma_id = _criar_turma(nome="12A")
    _criar_aula(turma_id)
    _criar_aluno("1", "Ana", turma_id)
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO faces_cadastradas (aluno_ra, embedding) VALUES (?, ?)", ("1", b"x")
        )
    _criar_sessao(turma_id, encerrada_em=None)

    panorama = consultas.montar_panorama_coordenacao()

    pendencia = next(p for p in panorama["pendencias"] if p["tipo"] == "sessoes_em_aberto")
    assert pendencia["total"] == 1


def test_pendencias_nao_mencionam_frequencia_nem_desempenho(banco_temporario):
    """A trava central desta tela.

    Frequencia BAIXA nunca pode virar pendencia: seria "esta turma vai mal",
    ou seja, um juizo sobre o professor. Aqui a turma tem 0% de presenca e
    mesmo assim NAO aparece nenhuma pendencia sobre isso — as unicas pendencias
    possiveis sao de cadastro/operacao.
    """
    turma_id = _criar_turma()
    _criar_aula(turma_id, materia_id=_criar_materia("Biologia"))
    _criar_aluno("1", "Ana", turma_id)
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO faces_cadastradas (aluno_ra, embedding) VALUES (?, ?)", ("1", b"x")
        )
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "1", presente=0)  # 0% de presenca

    panorama = consultas.montar_panorama_coordenacao()

    assert panorama["turmas"][0]["frequencia_media_pct"] == 0.0
    assert panorama["pendencias"] == []


# --- confiabilidade da leitura -----------------------------------------------

def test_relatorio_expoe_cobertura_e_leitura_incerta(banco_temporario):
    """O professor precisa saber o quanto do numero e' medicao de verdade.

    Duas coisas diferentes limitam a leitura, e a tela mostra as duas:
      - leitura vazia ({}) = ninguem detectado -> reduz a COBERTURA
      - rotulo "indeterminado" = viu alguem, nao soube classificar -> incerteza

    Sem isso, 45% de engajamento medido em 20% da aula parece igual a 45%
    medido na aula inteira.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    # 3 leituras com gente, 1 sem ninguem -> cobertura 75%
    _gravar_engajamento("sala_32A", "2026-07-10 08:00:10", {"atento": 0.6, "indeterminado": 0.4})
    _gravar_engajamento("sala_32A", "2026-07-10 08:00:40", {"atento": 0.5, "indeterminado": 0.5})
    _gravar_engajamento("sala_32A", "2026-07-10 08:01:10", {"atento": 0.7, "desatento": 0.3})
    _gravar_engajamento("sala_32A", "2026-07-10 08:01:40", {})

    relatorio = consultas.montar_relatorio_da_sessao(sessao_id)

    # engajamento = media de atento SO' entre as leituras com gente:
    # (0.6 + 0.5 + 0.7) / 3 = 0.6 -> 60
    assert relatorio["engajamento_medio_pct"] == 60
    # 3 de 4 leituras tinham alguem na sala
    assert relatorio["leitura"]["cobertura_pct"] == 75
    # indeterminado medio entre as leituras com gente: (0.4+0.5+0.0)/3 = 0.3 -> 30
    assert relatorio["leitura"]["incerteza_pct"] == 30
    assert relatorio["leitura"]["leituras_uteis"] == 3
    assert relatorio["leitura"]["leituras_totais"] == 4


def test_relatorio_sem_leitura_nenhuma_nao_afirma_cobertura(banco_temporario):
    """Sessao sem nenhuma leitura: cobertura e' desconhecida, nao 0%."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    relatorio = consultas.montar_relatorio_da_sessao(sessao_id)

    assert relatorio["engajamento_medio_pct"] is None
    assert relatorio["leitura"]["cobertura_pct"] is None
    assert relatorio["leitura"]["incerteza_pct"] is None
    assert relatorio["leitura"]["leituras_totais"] == 0


def test_timeout_da_transcricao_nao_afirma_que_o_processo_morreu(tmp_path, monkeypatch):
    """A mensagem do timeout dizia um fato que o sistema NAO sabe.

    Regressao 21/08/2026, sessao 61: "a transcricao nao terminou (processo
    interrompido)". O sistema so' sabe que o PRAZO passou — nao se o processo
    morreu, travou, ou esta' apenas lento. Naquele caso ele estava vivo e
    terminou normalmente pouco depois.

    Afirmar a causa errada manda o professor pro caminho errado: ele aperta
    "Tentar de novo" e dispara um SEGUNDO processo sobre o mesmo audio.
    """
    import datetime as modulo_datetime

    from cupcam.persistencia import consultas

    # gerada_em bem no passado: o prazo (10x 60s, minimo 600s) ja' venceu.
    muito_antes = modulo_datetime.datetime.now() - modulo_datetime.timedelta(hours=2)
    transcricao = {
        "estado": consultas.ESTADO_TRANSCREVENDO,
        "erro": None,
        "duracao_seg": 60,
        "gerada_em": muito_antes.strftime("%Y-%m-%d %H:%M:%S"),
    }

    estado, erro = consultas._estado_efetivo(transcricao)

    assert estado == consultas.ESTADO_FALHOU
    assert "interrompido" not in erro, (
        "a mensagem afirma uma causa que o sistema nao verificou: {!r}".format(erro)
    )
    assert "demorou" in erro or "prazo" in erro, (
        "a mensagem deve dizer o que E' sabido (o prazo passou): {!r}".format(erro)
    )


# --- Mes inteiro numa requisicao (06/09/2026) --------------------------------
#
# Cada clique na seta da semana custava 1.165 ms contra o Turso, dos quais
# ~536 ms eram so' o handshake da conexao. A rota do mes traz 4-6 semanas em UM
# comando (683 ms medidos) e a tela troca de semana sem ir a' rede.
#
# O risco desta otimizacao nao e' lentidao, e' DIVERGENCIA: se o bloco do mes
# nao for identico ao que a rota da semana devolvia, a tela mostra material no
# dia errado. Dai o teste central abaixo comparar as duas saidas.


def _criar_conteudo(aula_id, data, plano):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO aula_conteudos (aula_id, data, plano) VALUES (?, ?, ?)",
            (aula_id, data, plano),
        )


def test_semanas_do_mes_cobre_o_mes_em_semanas_fechadas(banco_temporario):
    """Comeca antes do dia 1 e termina depois do ultimo, se o mes nao fechar."""
    domingos = consultas.semanas_do_mes("2026-09-15")

    # Setembro/2026 comeca numa terca: a primeira semana comeca em 30/08.
    assert domingos[0] == "2026-08-30"
    assert domingos[-1] == "2026-09-27"
    # Todos sao domingos, espacados de 7 em 7 dias.
    assert all(datetime.date.fromisoformat(d).isoweekday() == 7 for d in domingos)


def test_o_mes_devolve_o_MESMO_que_a_rota_da_semana(banco_temporario):
    """O teste que sustenta a otimizacao inteira.

    Se estas duas saidas divergirem, a tela passa a mostrar plano e anexo em
    dias diferentes dependendo de qual rota respondeu — e o professor abriria a
    aula errada.
    """
    turma = _criar_turma()
    aula = _criar_aula(turma, dia_semana=1, hora_inicio="08:00")
    # Plano em UMA semana so': e' o que prova que o mes nao repete o material
    # de uma semana nas outras.
    _criar_conteudo(aula, "2026-09-07", "plano da segunda dia 7")

    mes = consultas.montar_mes_do_professor(referencia="2026-09-15")

    for bloco in mes["semanas"]:
        esperado = consultas.montar_semana_do_professor(semana=bloco["domingo"])
        assert bloco["dias"] == esperado, f"semana {bloco['domingo']} divergiu"


def test_o_plano_cai_na_semana_certa_e_nao_vaza_pras_outras(banco_temporario):
    """A grade se repete toda semana; o que o professor preparou nao."""
    turma = _criar_turma()
    aula = _criar_aula(turma, dia_semana=1, hora_inicio="08:00")
    _criar_conteudo(aula, "2026-09-07", "so' nesta segunda")

    mes = consultas.montar_mes_do_professor(referencia="2026-09-15")
    planos = {
        bloco["domingo"]: [
            a["plano"] for dia in bloco["dias"] for a in dia["aulas"]
        ]
        for bloco in mes["semanas"]
    }

    assert planos["2026-09-06"] == ["so' nesta segunda"]
    for domingo, encontrados in planos.items():
        if domingo != "2026-09-06":
            assert encontrados == [""], f"{domingo} recebeu plano que nao e' dele"


def test_toda_semana_traz_os_7_dias_mesmo_sem_aula_nenhuma(banco_temporario):
    """Dia ausente faria a grade encolher e as colunas desalinharem."""
    mes = consultas.montar_mes_do_professor(referencia="2027-01-15")

    assert mes["semanas"], "mes sem aula nao pode vir sem semanas"
    for bloco in mes["semanas"]:
        assert [dia["dia_semana"] for dia in bloco["dias"]] == list(range(7))
        assert all(dia["aulas"] == [] for dia in bloco["dias"])


def test_o_filtro_de_turma_vale_pro_mes_inteiro(banco_temporario):
    turma_a = _criar_turma("32TB - Biologia")
    turma_b = _criar_turma("12A - Historia")
    _criar_aula(turma_a, dia_semana=1)
    _criar_aula(turma_b, dia_semana=1)

    mes = consultas.montar_mes_do_professor(turma_a, referencia="2026-09-15")

    turmas_vistas = {
        a["turma_id"] for bloco in mes["semanas"] for dia in bloco["dias"] for a in dia["aulas"]
    }
    assert turmas_vistas == {turma_a}


def test_a_aula_do_mes_nao_carrega_campo_a_mais_que_o_da_semana(banco_temporario):
    """`domingo` e' coluna de agrupamento do SQL, nao dado da aula.

    _montar_aula_da_grade copia a linha inteira, entao sem remove-la a tela
    receberia dois formatos pro mesmo objeto. Ja aconteceu uma vez.
    """
    turma = _criar_turma()
    _criar_aula(turma, dia_semana=1)

    mes = consultas.montar_mes_do_professor(referencia="2026-09-15")
    da_semana = consultas.montar_semana_do_professor(semana="2026-09-06")

    aula_do_mes = [
        a for bloco in mes["semanas"] for dia in bloco["dias"] for a in dia["aulas"]
    ][0]
    aula_da_semana = [a for dia in da_semana for a in dia["aulas"]][0]

    assert "domingo" not in aula_do_mes
    assert set(aula_do_mes) == set(aula_da_semana)
