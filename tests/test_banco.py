import datetime
import json

import pytest

import cupcam.persistencia.banco as banco


def test_inicializar_banco_cria_todas_as_tabelas(banco_temporario):
    with banco.get_connection() as conn:
        tabelas = {
            r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert {"turmas", "alunos", "faces_cadastradas", "sessoes", "chamada",
            "engajamento", "materias", "aulas"} <= tabelas


def test_pragmas_ativos(banco_temporario):
    with banco.get_connection() as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_chave_estrangeira_invalida_e_bloqueada(banco_temporario):
    with pytest.raises(Exception):
        with banco.get_connection() as conn:
            conn.execute(
                "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)",
                ("99XX-99", "Fantasma", 9999),
            )


def _criar_turma(dia_semana, hora_inicio, hora_fim, sala_id="sala_32A"):
    """Cria so' a turma (nome+sala) no schema novo.

    dia_semana/hora_inicio/hora_fim ficam na assinatura por compatibilidade com
    as varias chamadas existentes (a maioria so' precisa de uma turma_id valida
    pra testar sessao/chamada/insight) mas nao sao mais gravados aqui — viraram
    responsabilidade da tabela aulas. Os testes que realmente testam horario
    (buscar_turma_atual) estao skipados nesta task; a Task 3 reescreve tudo
    isso em cima de aulas.
    """
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("32TB - Biologia", sala_id),
        )
        return cursor.lastrowid


def _janela_de_hoje_em_volta_de_agora():
    """Devolve (dia_semana, hora_inicio, hora_fim) englobando o horario atual,
    sem nunca cruzar a meia-noite.

    O calculo ingenuo (agora - 5min / agora + 30min) quebrava rodando a suite
    perto da meia-noite: hora_fim virava "00:0X" do dia seguinte, e como
    buscar_turma_atual compara os horarios como texto, "00:0X" < hora_inicio e
    a turma nunca era encontrada (bug real de flakiness, visto em 10/07/2026).
    Turma cruzando a meia-noite tambem e' invalida no sistema (cadastrar_turma
    rejeita) — o teste agora fixa os limites no proprio dia.

    Limitacao conhecida: exatamente as 23:59 nao existe janela valida no mesmo
    dia que contenha "agora" (a busca exige hora_fim > agora e o maximo e' 23:59)
    — 1 minuto de flakiness por dia, contra os 30 do calculo antigo.
    """
    agora = datetime.datetime.now()
    inicio = agora - datetime.timedelta(minutes=5)
    fim = agora + datetime.timedelta(minutes=30)
    hora_inicio = inicio.strftime("%H:%M") if inicio.date() == agora.date() else "00:00"
    hora_fim = fim.strftime("%H:%M") if fim.date() == agora.date() else "23:59"
    return int(agora.strftime("%w")), hora_inicio, hora_fim


@pytest.mark.skip(reason="substituido por buscar_aula_atual na Task 3")
def test_buscar_turma_atual_encontra_turma_no_horario_certo(banco_temporario):
    dia_semana, hora_inicio, hora_fim = _janela_de_hoje_em_volta_de_agora()
    _criar_turma(dia_semana, hora_inicio, hora_fim)

    turma = banco.buscar_turma_atual("sala_32A")
    assert turma is not None
    assert turma["nome"] == "32TB - Biologia"


@pytest.mark.skip(reason="substituido por buscar_aula_atual na Task 3")
def test_buscar_turma_atual_nao_encontra_sala_diferente(banco_temporario):
    dia_semana, hora_inicio, hora_fim = _janela_de_hoje_em_volta_de_agora()
    _criar_turma(dia_semana, hora_inicio, hora_fim, sala_id="sala_32A")

    assert banco.buscar_turma_atual("sala_99Z") is None


def test_buscar_turma_por_id_encontra(banco_temporario):
    turma_id = _criar_turma(1, "08:00", "09:40")

    turma = banco.buscar_turma_por_id(turma_id)
    assert turma is not None
    assert turma["id"] == turma_id
    assert turma["nome"] == "32TB - Biologia"


def test_buscar_turma_por_id_inexistente_devolve_none(banco_temporario):
    assert banco.buscar_turma_por_id(9999) is None


def test_iniciar_e_encerrar_sessao(banco_temporario):
    turma_id = _criar_turma(1, "08:00", "09:40")

    sessao_id = banco.iniciar_sessao(turma_id)
    with banco.get_connection() as conn:
        sessao = conn.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()
    assert sessao["encerrada_em"] is None

    banco.encerrar_sessao(sessao_id)
    with banco.get_connection() as conn:
        sessao = conn.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()
    assert sessao["encerrada_em"] is not None


def test_marcar_presenca_insere_uma_vez_e_nao_duplica(banco_temporario):
    turma_id = _criar_turma(1, "08:00", "09:40")
    with banco.get_connection() as conn:
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", ("32TB-01", "Ana", turma_id))
    sessao_id = banco.iniciar_sessao(turma_id)

    banco.marcar_presenca(sessao_id, "32TB-01")
    banco.marcar_presenca(sessao_id, "32TB-01")  # chamada repetida

    with banco.get_connection() as conn:
        registros = conn.execute("SELECT * FROM chamada WHERE sessao_id = ?", (sessao_id,)).fetchall()

    assert len(registros) == 1
    assert registros[0]["detectado_automaticamente"] == 1
    assert registros[0]["presente"] == 1


def test_marcar_presenca_cria_linha_se_aluno_entrou_na_turma_apos_a_sessao_comecar(banco_temporario):
    """Fase 6: aluno cadastrado/movido pra turma depois de iniciar_sessao() nao tem
    linha pre-criada na chamada — marcar_presenca precisa criar em vez de so tentar
    um UPDATE que não acharia nada (e falharia em silencio, sem erro nenhum)."""
    turma_id = _criar_turma(1, "08:00", "09:40")
    with banco.get_connection() as conn:
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", ("32TB-01", "Ana", turma_id))

    sessao_id = banco.iniciar_sessao(turma_id)  # so a Ana existia, so ela tem linha pre-criada

    # Bruno "chega" na turma depois que a sessao ja comecou
    with banco.get_connection() as conn:
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", ("32TB-02", "Bruno", turma_id))

    banco.marcar_presenca(sessao_id, "32TB-02")

    with banco.get_connection() as conn:
        registro = conn.execute(
            "SELECT * FROM chamada WHERE sessao_id = ? AND aluno_ra = ?", (sessao_id, "32TB-02")
        ).fetchone()

    assert registro is not None
    assert registro["presente"] == 1
    assert registro["detectado_automaticamente"] == 1


def test_aluno_nunca_detectado_fica_marcado_como_ausente(banco_temporario):
    turma_id = _criar_turma(1, "08:00", "09:40")
    with banco.get_connection() as conn:
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", ("32TB-01", "Ana", turma_id))
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", ("32TB-02", "Bruno", turma_id))

    sessao_id = banco.iniciar_sessao(turma_id)
    banco.marcar_presenca(sessao_id, "32TB-01")  # so a Ana foi detectada

    with banco.get_connection() as conn:
        registros = {
            r["aluno_ra"]: r
            for r in conn.execute("SELECT * FROM chamada WHERE sessao_id = ?", (sessao_id,))
        }

    assert len(registros) == 2  # os dois alunos ja tem linha, mesmo sem serem detectados
    assert registros["32TB-01"]["presente"] == 1
    assert registros["32TB-02"]["presente"] == 0  # ausente por padrao — nunca foi detectado
    assert registros["32TB-02"]["detectado_automaticamente"] == 0


def test_registrar_engajamento_grava_percentuais_como_json(banco_temporario):
    banco.registrar_engajamento("sala_32A", 2.5, {"atento": 0.6, "desatento": 0.4})

    with banco.get_connection() as conn:
        registro = conn.execute("SELECT * FROM engajamento").fetchone()

    assert registro["sala_id"] == "sala_32A"
    assert registro["media_pessoas_por_frame"] == 2.5
    assert json.loads(registro["percentuais_json"]) == {"atento": 0.6, "desatento": 0.4}
    assert registro["registrado_em"] is not None


def test_registrar_engajamento_nao_depende_de_turma_ou_sessao(banco_temporario):
    """Engajamento e' anonimo e coletivo — deve gravar mesmo sem nenhuma turma cadastrada."""
    with banco.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS t FROM turmas").fetchone()["t"] == 0

    banco.registrar_engajamento("sala_32A", 1.0, {})

    with banco.get_connection() as conn:
        total = conn.execute("SELECT COUNT(*) AS t FROM engajamento").fetchone()["t"]
    assert total == 1


def test_registrar_insight_grava_e_le_de_volta(banco_temporario):
    """Grava um insight e confirma que o payload volta desserializado, com gerado_em."""
    # insights.sessao_id tem FK pra sessoes(id) e o PRAGMA foreign_keys esta ligado,
    # entao a sessao precisa existir de verdade (em producao ela sempre existe).
    turma_id = _criar_turma(1, "08:00", "09:40")
    sessao_id = banco.iniciar_sessao(turma_id)

    payload = {"recomendacoes": ["variar o formato"], "baseado_em": "dados coletivos"}
    banco.registrar_insight("sala_32A", sessao_id, "recomendacao", payload)

    with banco.get_connection() as conn:
        registro = conn.execute("SELECT * FROM insights").fetchone()

    assert registro["sala_id"] == "sala_32A"
    assert registro["sessao_id"] == sessao_id
    assert registro["tipo"] == "recomendacao"
    assert json.loads(registro["payload_json"]) == payload
    assert registro["gerado_em"] is not None


def test_registrar_insight_preserva_acentos_no_json(banco_temporario):
    """ensure_ascii=False: o texto pro professor deve ficar legivel, nao \\uXXXX."""
    turma_id = _criar_turma(1, "08:00", "09:40")
    sessao_id = banco.iniciar_sessao(turma_id)

    banco.registrar_insight("sala_32A", sessao_id, "recomendacao", {"texto": "atenção estável"})

    with banco.get_connection() as conn:
        payload_bruto = conn.execute("SELECT payload_json FROM insights").fetchone()["payload_json"]

    assert "atenção estável" in payload_bruto


def _inserir_engajamento(sala_id, registrado_em, media, percentuais):
    """Insere uma leitura de engajamento com registrado_em explicito (o registrar_
    engajamento normal usa 'now'; aqui precisamos controlar o horario pra testar filtro)."""
    with banco.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame, percentuais_json)
            VALUES (?, ?, ?, ?)
            """,
            (sala_id, registrado_em, media, json.dumps(percentuais)),
        )


def test_buscar_engajamento_da_sessao_filtra_por_sala_periodo_e_ordena(banco_temporario):
    # Dentro do periodo e da sala certa — inseridos fora de ordem pra checar o ORDER BY.
    _inserir_engajamento("sala_32A", "2026-07-10 08:05:00", 2.0, {"atento": 0.5})
    _inserir_engajamento("sala_32A", "2026-07-10 08:00:00", 2.0, {"atento": 0.6})
    # Fora do periodo (depois do fim) — nao deve entrar.
    _inserir_engajamento("sala_32A", "2026-07-10 09:00:00", 2.0, {"atento": 0.4})
    # Outra sala, dentro do periodo — nao deve entrar.
    _inserir_engajamento("sala_99Z", "2026-07-10 08:02:00", 2.0, {"atento": 0.9})

    leituras = banco.buscar_engajamento_da_sessao("sala_32A", "2026-07-10 08:00:00", "2026-07-10 08:10:00")

    assert len(leituras) == 2
    # Ordenado por registrado_em crescente: 08:00 antes de 08:05.
    assert leituras[0]["registrado_em"] == "2026-07-10 08:00:00"
    assert leituras[1]["registrado_em"] == "2026-07-10 08:05:00"


def test_inicializar_banco_adiciona_coluna_foto_thumb(banco_temporario):
    """A fixture ja rodou inicializar_banco (com a coluna). Simula banco legado:
    dropa alunos e recria SEM foto_thumb."""
    with banco.get_connection() as conn:
        conn.execute("DROP TABLE alunos")
        conn.execute("CREATE TABLE alunos (ra TEXT PRIMARY KEY, nome TEXT, turma_id INTEGER)")

    banco.inicializar_banco()

    with banco.get_connection() as conn:
        colunas = {linha["name"] for linha in conn.execute("PRAGMA table_info(alunos)").fetchall()}
    assert "foto_thumb" in colunas


def test_inicializar_banco_e_idempotente_com_coluna_existente(banco_temporario):
    """Coluna ja existe (fixture). Rodar de novo nao pode estourar 'duplicate column'."""
    banco.inicializar_banco()
    banco.inicializar_banco()
    with banco.get_connection() as conn:
        colunas = {linha["name"] for linha in conn.execute("PRAGMA table_info(alunos)").fetchall()}
    assert "foto_thumb" in colunas
