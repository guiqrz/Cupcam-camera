"""Testes das ferramentas de consulta (leitura) do Cup AI.

Estas ferramentas existem pro modelo perguntar antes de agir: "esse RA ja'
existe?", "quem esta' na 3A?", "que horario ja' tem aula?". Sao so' leitura —
nao passam pelo portao de confirmacao de _comum.pedir_confirmacao.
"""

from cupcam.gestao import alunos, aulas, turmas
from cupcam.ia.ferramentas import consulta


def test_listar_turmas_traz_a_sala(banco):
    """criar_turma precisa da sala pra avisar de conflito de horario."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = consulta._listar_turmas({})

    assert resposta["ok"] is True
    assert resposta["turmas"][0]["sala"] == "sala-01"


def test_listar_alunos_da_turma(banco):
    turma_id = turmas.cadastrar_turma("3A", "sala-01")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_id)

    resposta = consulta._listar_alunos({"turma": "3a"})

    assert resposta["ok"] is True
    assert resposta["alunos"] == [{"ra": "10234", "nome": "Ana Souza"}]


def test_listar_alunos_de_turma_inexistente_recusa_sem_inventar(banco):
    resposta = consulta._listar_alunos({"turma": "9Z"})

    assert resposta["ok"] is False
    assert "9Z" in resposta["erro"]


def test_listar_alunos_aceita_nome_parcial_da_turma(banco):
    """Caso real de 06/08/2026: professor disse "Turma 8A", o modelo mandou
    turma="8A". Match exato recusava; match parcial unico resolve.

    A resposta cita o nome CANONICO ("Turma 8A"), nao o que o modelo digitou:
    o que volta pro modelo e' o que ele repete pro professor, e ecoar "8A"
    confirmaria de volta o palpite dele em vez do dado do banco.
    """
    turma_id = turmas.cadastrar_turma("Turma 8A", "sala-01")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_id)

    resposta = consulta._listar_alunos({"turma": "8A"})

    assert resposta["ok"] is True
    assert resposta["turma"] == "Turma 8A"
    assert resposta["alunos"] == [{"ra": "10234", "nome": "Ana Souza"}]


def test_ver_grade_com_nome_parcial_responde_com_o_nome_canonico(banco):
    """Mesma regra de _listar_alunos, no outro call site de consulta.py."""
    turma_id = turmas.cadastrar_turma("Turma 8A", "sala-01")
    aulas.cadastrar_aula(turma_id, 1, "08:00", "09:00")

    resposta = consulta._ver_grade({"turma": "8A"})

    assert resposta["ok"] is True
    assert resposta["turma"] == "Turma 8A"


def test_listar_alunos_com_nome_ambiguo_recusa_e_pede_pro_professor_escolher(banco):
    """"32TB" bate com duas turmas cadastradas — a ferramenta nao pode
    escolher sozinha (poria o aluno errado na turma errada)."""
    turmas.cadastrar_turma("32TB - Biologia", "sala-01")
    turmas.cadastrar_turma("32TB - Teste", "sala-02")

    resposta = consulta._listar_alunos({"turma": "32TB"})

    assert resposta["ok"] is False
    assert "32TB - Biologia" in resposta["erro"]
    assert "32TB - Teste" in resposta["erro"]


def test_listar_alunos_de_turma_vazia_diz_que_esta_vazia(banco):
    """Lista vazia e' um fato, nao um erro: a turma existe e nao tem ninguem."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = consulta._listar_alunos({"turma": "3A"})

    assert resposta["ok"] is True
    assert resposta["alunos"] == []


def test_buscar_aluno_por_nome_parcial_e_sem_acento(banco):
    turma_id = turmas.cadastrar_turma("3A", "sala-01")
    alunos.cadastrar_aluno_por_id("10234", "Antônio JOSÉ", turma_id)

    resposta = consulta._buscar_aluno({"termo": "antonio"})

    assert [aluno["ra"] for aluno in resposta["alunos"]] == ["10234"]
    assert resposta["alunos"][0]["turma"] == "3A"


def test_buscar_aluno_por_ra_responde_se_ja_existe(banco):
    turma_id = turmas.cadastrar_turma("3A", "sala-01")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_id)

    resposta = consulta._buscar_aluno({"termo": "10234"})

    assert resposta["alunos"][0]["nome"] == "Ana Souza"


def test_buscar_aluno_com_homonimos_devolve_os_dois_e_nao_escolhe(banco):
    turma_id = turmas.cadastrar_turma("3A", "sala-01")
    alunos.cadastrar_aluno_por_id("1", "Bruno Lima", turma_id)
    alunos.cadastrar_aluno_por_id("2", "Bruno Alves", turma_id)

    resposta = consulta._buscar_aluno({"termo": "bruno"})

    assert len(resposta["alunos"]) == 2
    assert "mais de um" in resposta["aviso"]


def test_buscar_aluno_sem_resultado_nao_e_erro(banco):
    resposta = consulta._buscar_aluno({"termo": "ninguem"})

    assert resposta["ok"] is True
    assert resposta["alunos"] == []


def test_buscar_aluno_sem_termo_recusa(banco):
    resposta = consulta._buscar_aluno({"termo": "  "})

    assert resposta["ok"] is False


def test_ver_grade_traz_dia_hora_e_materia(banco):
    turma_id = turmas.cadastrar_turma("3A", "sala-01")
    aulas.cadastrar_aula(turma_id, 1, "07:30", "08:20")

    resposta = consulta._ver_grade({"turma": "3A"})

    assert resposta["aulas"] == [
        {
            "dia": "segunda",
            "hora_inicio": "07:30",
            "hora_fim": "08:20",
            "materia": None,
        }
    ]
