"""Testes das ferramentas de turma e grade (Cup AI).

`turmas` guarda so' nome e sala; dia, horario e materia vivem em `aulas`, e o
sistema so' detecta a turma cruzando SALA + HORARIO.

MUDANCA DE 04/08/2026: a grade virou opcional na criacao, e aula pode ser
adicionada depois (adicionar_aulas). Isso mudou o que fazer quando uma aula
falha por conflito de horario:

- ANTES: a turma recem-criada era desfeita. Fazia sentido enquanto turma sem
  grade era um estado invalido — sobraria uma turma fantasma.
- AGORA: a turma fica, e a aula recusada e' reportada. Turma sem grade passou a
  ser um estado que o proprio professor pode escolher, entao apagar a turma
  dele por causa de um horario errado tira mais do que devolve — ele so'
  precisa corrigir aquela aula.
"""

from cupcam.gestao import turmas
from cupcam.ia.ferramentas import consulta, turma
from cupcam.persistencia.banco import get_connection


def test_sem_confirmacao_nao_cria_nada(banco):
    resposta = turma._criar_turma({
        "nome": "3A", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    assert resposta["precisa_confirmacao"] is True
    assert consulta._listar_turmas({})["turmas"] == []


def test_cria_turma_e_a_primeira_aula_juntas(banco):
    resposta = turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    assert resposta["ok"] is True
    assert consulta._listar_turmas({})["turmas"][0]["nome"] == "3A"
    assert consulta._ver_grade({"turma": "3A"})["aulas"][0]["hora_inicio"] == "07:30"


def test_materia_inexistente_cria_a_aula_sem_materia_e_avisa(banco):
    """materia_id e' opcional no schema. Criar a materia sozinho duplicaria
    "Matematica" e "matematica" no banco."""
    resposta = turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
        "materia": "Matemática",
    })

    assert resposta["ok"] is True
    assert consulta._ver_grade({"turma": "3A"})["aulas"][0]["materia"] is None
    # A aula entrou, marcada como sem materia — e' o que o modelo repassa ao
    # professor ("entrou, mas sem a matéria porque ela não está cadastrada").
    assert resposta["aulas_gravadas"][0]["sem_materia"] is True
    assert resposta["aulas_gravadas"][0]["materia"] == "Matemática"


def test_materia_existente_e_vinculada(banco):
    with get_connection() as conn:
        conn.execute("INSERT INTO materias (nome) VALUES ('Matemática')")

    turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
        "materia": "matematica",
    })

    assert consulta._ver_grade({"turma": "3A"})["aulas"][0]["materia"] == "Matemática"


def test_conflito_de_horario_recusa_a_aula_mas_mantem_a_turma(banco):
    """A aula que bate com outra turma na mesma sala nao entra — a turma sim.

    Mudou em 04/08/2026 junto com a grade opcional: apagar a turma inteira por
    causa de um horario errado tirava do professor mais do que devolvia. Ele
    corrige aquela aula com adicionar_aulas e segue.

    O que NAO pode acontecer: a aula entrar em silencio. Por isso o teste
    confere que ela esta em `aulas_que_falharam`, com motivo.
    """
    turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    resposta = turma._criar_turma({
        "confirmado": True, "nome": "3B", "sala": "sala-01",
        "dia_semana": "segunda", "hora_inicio": "08:00", "hora_fim": "08:50",
    })

    assert resposta["ok"] is True
    assert resposta["aulas_gravadas"] == []
    assert len(resposta["aulas_que_falharam"]) == 1
    assert resposta["aulas_que_falharam"][0]["motivo"]
    # A turma existe, mas sem a aula que conflitava.
    assert sorted(t["nome"] for t in consulta._listar_turmas({})["turmas"]) == ["3A", "3B"]
    assert consulta._ver_grade({"turma": "3B"})["aulas"] == []


def test_turma_com_nome_ja_usado_recusa(banco):
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = turma._criar_turma({
        "confirmado": True, "nome": "3a", "sala": "sala-02",
        "dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    assert resposta["ok"] is False
    assert "já existe" in resposta["erro"]


def test_dia_da_semana_por_extenso_vira_numero(banco):
    turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "QUARTA", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    assert consulta._ver_grade({"turma": "3A"})["aulas"][0]["dia"] == "quarta"


def test_dia_invalido_recusa_sem_chutar(banco):
    resposta = turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "dia_semana": "sextou", "hora_inicio": "07:30", "hora_fim": "08:20",
    })

    assert resposta["ok"] is False
    assert "sextou" in resposta["erro"]


def test_identidade_faltando_recusa(banco):
    """Nome e sala continuam obrigatorios — sao a identidade da turma."""
    resposta = turma._criar_turma({"confirmado": True, "nome": "3A"})

    assert resposta["ok"] is False
    assert "sala" in resposta["erro"]


# --- grade opcional na criacao (04/08/2026) ----------------------------------


def test_cria_turma_sem_grade_e_avisa_que_a_camera_nao_detecta(banco):
    """O professor pode criar a turma antes de ter o horario em maos.

    O aviso nao e' cortesia: sem aula cadastrada a camera nunca detecta a
    turma, e sem essa frase o professor so' descobriria na aula seguinte,
    quando nada acontecesse.
    """
    resposta = turma._criar_turma({"confirmado": True, "nome": "3A", "sala": "sala-01"})

    assert resposta["ok"] is True
    assert consulta._listar_turmas({})["turmas"][0]["nome"] == "3A"
    assert consulta._ver_grade({"turma": "3A"})["aulas"] == []
    assert "não detecta" in resposta["aviso"]
    assert "adicionar_aulas" in resposta["aviso"]


def test_cria_turma_com_a_grade_inteira_de_uma_vez(banco):
    resposta = turma._criar_turma({
        "confirmado": True, "nome": "3A", "sala": "sala-01",
        "aulas": [
            {"dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20"},
            {"dia_semana": "quarta", "hora_inicio": "09:00", "hora_fim": "09:50"},
        ],
    })

    assert resposta["ok"] is True
    assert len(resposta["aulas_gravadas"]) == 2
    assert len(consulta._ver_grade({"turma": "3A"})["aulas"]) == 2


def test_resumo_sem_grade_diz_que_nao_ha_aula(banco):
    """O professor precisa ver que vai criar uma turma VAZIA antes de confirmar."""
    resposta = turma._criar_turma({"nome": "3A", "sala": "sala-01"})

    assert resposta["precisa_confirmacao"] is True
    assert "sem aulas" in resposta["resumo"]


# --- adicionar_aulas ---------------------------------------------------------


def test_adiciona_a_grade_numa_turma_que_ja_existe(banco):
    """O caso que o professor pediu: criar a turma e por a grade depois.

    Antes de 04/08/2026 o assistente respondia que nao era possivel.
    """
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = turma._adicionar_aulas({
        "confirmado": True, "turma": "3A",
        "aulas": [
            {"dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20"},
            {"dia_semana": "terça", "hora_inicio": "07:30", "hora_fim": "08:20"},
            {"dia_semana": "quinta", "hora_inicio": "10:00", "hora_fim": "10:50"},
        ],
    })

    assert resposta["ok"] is True
    assert len(resposta["aulas_gravadas"]) == 3
    assert len(consulta._ver_grade({"turma": "3A"})["aulas"]) == 3


def test_adicionar_aulas_sem_confirmacao_nao_grava(banco):
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = turma._adicionar_aulas({
        "turma": "3A",
        "aulas": [{"dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20"}],
    })

    assert resposta["precisa_confirmacao"] is True
    assert consulta._ver_grade({"turma": "3A"})["aulas"] == []


def test_uma_aula_em_conflito_nao_derruba_a_grade_inteira(banco):
    """Numa grade de varias aulas, uma que bate com outra turma na mesma sala
    nao pode custar as outras — o professor corrige so' aquela."""
    turmas.cadastrar_turma("3A", "sala-01")
    turma._adicionar_aulas({
        "confirmado": True, "turma": "3A",
        "aulas": [{"dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20"}],
    })
    turmas.cadastrar_turma("3B", "sala-01")

    resposta = turma._adicionar_aulas({
        "confirmado": True, "turma": "3B",
        "aulas": [
            # Esta bate com a da 3A na mesma sala.
            {"dia_semana": "segunda", "hora_inicio": "08:00", "hora_fim": "08:50"},
            {"dia_semana": "terça", "hora_inicio": "07:30", "hora_fim": "08:20"},
        ],
    })

    assert resposta["ok"] is True
    assert len(resposta["aulas_gravadas"]) == 1
    assert len(resposta["aulas_que_falharam"]) == 1
    assert resposta["aulas_que_falharam"][0]["motivo"]
    assert len(consulta._ver_grade({"turma": "3B"})["aulas"]) == 1


def test_adicionar_aulas_em_turma_inexistente_recusa(banco):
    resposta = turma._adicionar_aulas({
        "confirmado": True, "turma": "9Z",
        "aulas": [{"dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20"}],
    })

    assert resposta["ok"] is False
    assert "9Z" in resposta["erro"]


def test_adicionar_aulas_em_turma_inexistente_sugere_criar_turma(banco):
    """MINOR 1 do review de 06/08/2026: esta e' a UNICA das 6 ferramentas
    onde a proxima acao certa e' `criar_turma`, nao `listar_turmas` — a
    unificacao das mensagens de erro nao pode apagar essa instrucao
    especifica."""
    resposta = turma._adicionar_aulas({
        "confirmado": True, "turma": "9Z",
        "aulas": [{"dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20"}],
    })

    assert "criar_turma" in resposta["erro"]


def test_adicionar_aulas_com_nome_parcial_mostra_o_canonico_no_resumo(banco):
    """IMPORTANT 2 do review de 06/08/2026: turma="8A" digitado, "Turma 8A"
    cadastrada — o resumo de confirmacao ("Vou adicionar N aula(s) na grade
    da turma X") tem que citar "Turma 8A", nao "8A"."""
    turmas.cadastrar_turma("Turma 8A", "sala-01")

    resposta = turma._adicionar_aulas({
        "turma": "8A",
        "aulas": [{"dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20"}],
    })

    assert "Turma 8A" in resposta["resumo"]
    assert resposta["proposta"]["turma"] == "Turma 8A"


def test_dia_invalido_na_grade_reprova_o_lote_antes_de_gravar(banco):
    """Erro de FORMATO para tudo: nao adianta cadastrar metade de uma grade que
    o professor digitou (ou a IA leu) errado."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = turma._adicionar_aulas({
        "confirmado": True, "turma": "3A",
        "aulas": [
            {"dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20"},
            {"dia_semana": "sextou", "hora_inicio": "09:00", "hora_fim": "09:50"},
        ],
    })

    assert resposta["ok"] is False
    assert "sextou" in resposta["erro"]
    assert consulta._ver_grade({"turma": "3A"})["aulas"] == []


def test_erro_da_grade_diz_qual_aula_falhou(banco):
    """Numa grade de dez, "dia invalido" sem posicao nao ajuda a corrigir."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = turma._adicionar_aulas({
        "confirmado": True, "turma": "3A",
        "aulas": [
            {"dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20"},
            {"dia_semana": "quarta", "hora_inicio": "09:00"},
        ],
    })

    assert resposta["ok"] is False
    assert "aula 2" in resposta["erro"]
    assert "hora_fim" in resposta["erro"]


def test_grade_vazia_recusa(banco):
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = turma._adicionar_aulas({"confirmado": True, "turma": "3A", "aulas": []})

    assert resposta["ok"] is False


def test_dias_de_exibicao_cobrem_os_mesmos_dias_do_banco():
    """Duas tabelas de dias, uma sem acento (interna) e outra com (tela).

    Se divergirem, um dia valido no banco estoura com KeyError na hora de
    montar o resumo — justamente no caminho de gravar a grade.
    """
    from cupcam.gestao.turmas import DIAS_SEMANA

    assert set(turma._DIAS_PARA_EXIBIR) == set(DIAS_SEMANA)


def test_resumo_da_grade_mostra_todas_as_aulas(banco):
    """A tabela sai da ferramenta, nao do modelo: numa grade de dez aulas,
    deixar o modelo redigir e' deixa-lo omitir uma linha sem ninguem notar."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = turma._adicionar_aulas({
        "turma": "3A",
        "aulas": [
            {"dia_semana": "segunda", "hora_inicio": "07:30", "hora_fim": "08:20"},
            {"dia_semana": "terça", "hora_inicio": "09:00", "hora_fim": "09:50"},
        ],
    })

    assert "segunda" in resposta["resumo"]
    assert "terça" in resposta["resumo"]
    assert "07:30-08:20" in resposta["resumo"]
