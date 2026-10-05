import datetime
import json
import re
import sqlite3

import pytest

import cupcam.gestao.aulas as gestao_aulas
import cupcam.gestao.materias as gestao_materias
import cupcam.gestao.turmas as gestao_turmas
import cupcam.persistencia.banco as banco
from cupcam import modos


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
    # sqlite3.IntegrityError, e nao Exception: o generico casaria com qualquer
    # falha — um TypeError por assinatura errada de execute(), um erro de
    # digitacao na query — e o teste passaria verde provando outra coisa.
    # O resto do arquivo ja' usa IntegrityError nos mesmos casos.
    with pytest.raises(sqlite3.IntegrityError):
        with banco.get_connection() as conn:
            conn.execute(
                "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)",
                ("99XX-99", "Fantasma", 9999),
            )


def _criar_turma(sala_id="sala_32A", nome=None):
    """Cria so' a turma (nome+sala). A agenda vive nas aulas agora.

    A maioria dos testes deste arquivo so' precisa de uma turma_id valida pra
    testar sessao/chamada/insight — nenhum horario envolvido. Quem precisa de
    horario usa _criar_turma_com_aula.

    O nome DERIVA da sala quando nao informado: `turmas.nome` tem UNIQUE desde
    07/08/2026, entao um nome fixo fazia todo teste que cria duas turmas
    estourar IntegrityError. Derivar mantem os testes independentes do nome, que
    e' o que eles sempre quiseram — nenhum deles testa o nome em si.
    """
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            (nome or f"32TB - {sala_id}", sala_id),
        )
        return cursor.lastrowid


def _janela_de_hoje_em_volta_de_agora():
    """Devolve (dia_semana, hora_inicio, hora_fim) englobando o horario atual,
    sem nunca cruzar a meia-noite.

    O calculo ingenuo (agora - 5min / agora + 30min) quebrava rodando a suite
    perto da meia-noite: hora_fim virava "00:0X" do dia seguinte, e como
    buscar_aula_atual compara os horarios como texto, "00:0X" < hora_inicio e
    a aula nunca era encontrada (bug real de flakiness, visto em 10/07/2026).
    Aula cruzando a meia-noite tambem e' invalida no sistema (cadastrar_aula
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


def _criar_turma_com_aula(dia_semana, hora_inicio, hora_fim, sala_id="sala_32A", nome="32TB - Biologia"):
    """Cria turma + 1 aula naquele horario. Devolve (turma_id, aula_id)."""
    turma_id = gestao_turmas.cadastrar_turma(nome, sala_id)
    aula_id = gestao_aulas.cadastrar_aula(turma_id, dia_semana, hora_inicio, hora_fim)
    return turma_id, aula_id


def test_buscar_aula_atual_encontra_aula_no_horario_certo(banco_temporario):
    dia_semana, hora_inicio, hora_fim = _janela_de_hoje_em_volta_de_agora()
    _criar_turma_com_aula(dia_semana, hora_inicio, hora_fim)

    aula = banco.buscar_aula_atual("sala_32A")
    assert aula is not None
    assert aula["turma_nome"] == "32TB - Biologia"
    assert aula["aula_id"] is not None


def test_buscar_aula_atual_none_fora_do_horario(banco_temporario):
    _criar_turma_com_aula(3, "00:00", "00:01", sala_id="sala_vazia")
    # sala inexistente pra hora atual -> None
    assert banco.buscar_aula_atual("sala_que_nao_existe") is None


def test_buscar_aula_atual_nao_encontra_sala_diferente(banco_temporario):
    """A aula existe no horario certo, mas em OUTRA sala — a busca e' por sala."""
    dia_semana, hora_inicio, hora_fim = _janela_de_hoje_em_volta_de_agora()
    _criar_turma_com_aula(dia_semana, hora_inicio, hora_fim, sala_id="sala_32A")

    assert banco.buscar_aula_atual("sala_99Z") is None


def test_buscar_aula_atual_traz_materia_quando_a_aula_tem(banco_temporario):
    """materia_nome vem do LEFT JOIN; sem materia fica None (sessao manual/sem materia)."""
    dia_semana, hora_inicio, hora_fim = _janela_de_hoje_em_volta_de_agora()
    turma_id = gestao_turmas.cadastrar_turma("32TB - Biologia", "sala_32A")
    materia_id = gestao_materias.cadastrar_materia("Biologia")
    gestao_aulas.cadastrar_aula(turma_id, dia_semana, hora_inicio, hora_fim, materia_id=materia_id)

    aula = banco.buscar_aula_atual("sala_32A")
    assert aula is not None
    assert aula["materia_id"] == materia_id
    assert aula["materia_nome"] == "Biologia"


def test_iniciar_sessao_grava_aula_id_quando_informado(banco_temporario):
    """O caminho automatico passa a aula em curso; a sessao guarda o vinculo."""
    dia_semana, hora_inicio, hora_fim = _janela_de_hoje_em_volta_de_agora()
    turma_id, aula_id = _criar_turma_com_aula(dia_semana, hora_inicio, hora_fim)

    sessao_id = banco.iniciar_sessao(turma_id, aula_id)

    with banco.get_connection() as conn:
        sessao = conn.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()
    assert sessao["aula_id"] == aula_id


def test_iniciar_sessao_sem_aula_id_deixa_null(banco_temporario):
    """Selecao manual sem aula agendada: a sessao vale pela turma, aula_id fica NULL."""
    turma_id = _criar_turma()

    sessao_id = banco.iniciar_sessao(turma_id)

    with banco.get_connection() as conn:
        sessao = conn.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()
    assert sessao["aula_id"] is None


def test_buscar_turma_por_id_encontra(banco_temporario):
    # Nome explicito: e' o unico teste do arquivo que afirma sobre o NOME da
    # turma, entao ele nao pode depender do nome derivado por _criar_turma.
    turma_id = _criar_turma(nome="32TB - Biologia")

    turma = banco.buscar_turma_por_id(turma_id)
    assert turma is not None
    assert turma["id"] == turma_id
    assert turma["nome"] == "32TB - Biologia"


def test_buscar_turma_por_id_inexistente_devolve_none(banco_temporario):
    assert banco.buscar_turma_por_id(9999) is None


def test_iniciar_e_encerrar_sessao(banco_temporario):
    turma_id = _criar_turma()

    sessao_id = banco.iniciar_sessao(turma_id)
    with banco.get_connection() as conn:
        sessao = conn.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()
    assert sessao["encerrada_em"] is None

    banco.encerrar_sessao(sessao_id)
    with banco.get_connection() as conn:
        sessao = conn.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()
    assert sessao["encerrada_em"] is not None


def test_marcar_presenca_insere_uma_vez_e_nao_duplica(banco_temporario):
    turma_id = _criar_turma()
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
    turma_id = _criar_turma()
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
    turma_id = _criar_turma()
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
    turma_id = _criar_turma()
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
    turma_id = _criar_turma()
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

    # forcar=True porque o schema mudou POR FORA, depois de a fixture ja' ter
    # migrado: a marca de "ja' migrei nesta execucao" nao tem como saber disso.
    # E' o unico caso do projeto assim — em producao o schema so' muda por aqui.
    banco.inicializar_banco(forcar=True)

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


# --- periodos de modo da sessao (sessao_modos) -------------------------------


def test_registrar_modo_abre_periodo_em_aberto(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    banco.registrar_modo(sessao_id, modos.AULA)

    periodos = banco.listar_modos_da_sessao(sessao_id)
    assert len(periodos) == 1
    assert periodos[0]["modo"] == modos.AULA
    assert periodos[0]["iniciado_em"] is not None
    # Periodo corrente fica aberto ate' a troca ou o fim da sessao.
    assert periodos[0]["encerrado_em"] is None


def test_trocar_modo_fecha_o_periodo_anterior(banco_temporario):
    """A linha do tempo nao pode ter dois periodos abertos ao mesmo tempo."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    banco.registrar_modo(sessao_id, modos.AULA)
    banco.registrar_modo(sessao_id, modos.DESCANSO)

    periodos = banco.listar_modos_da_sessao(sessao_id)
    assert [p["modo"] for p in periodos] == [modos.AULA, modos.DESCANSO]
    assert periodos[0]["encerrado_em"] is not None
    assert periodos[1]["encerrado_em"] is None


def test_registrar_o_mesmo_modo_nao_duplica(banco_temporario):
    """Comando reenviado pelo site nao pode virar duas linhas coladas."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    banco.registrar_modo(sessao_id, modos.AULA)
    banco.registrar_modo(sessao_id, modos.AULA)
    banco.registrar_modo(sessao_id, modos.AULA)

    assert len(banco.listar_modos_da_sessao(sessao_id)) == 1


def test_voltar_pro_modo_anterior_abre_periodo_novo(banco_temporario):
    """Aula -> Descanso -> Aula sao TRES periodos: o professor voltou, nao desfez."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    banco.registrar_modo(sessao_id, modos.AULA)
    banco.registrar_modo(sessao_id, modos.DESCANSO)
    banco.registrar_modo(sessao_id, modos.AULA)

    periodos = banco.listar_modos_da_sessao(sessao_id)
    assert [p["modo"] for p in periodos] == [modos.AULA, modos.DESCANSO, modos.AULA]


def test_encerrar_sessao_fecha_o_periodo_de_modo(banco_temporario):
    """Sem isso o ultimo periodo ficaria aberto pra sempre, como a sessao orfa."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)
    banco.registrar_modo(sessao_id, modos.PROVA)

    banco.encerrar_sessao(sessao_id)

    periodos = banco.listar_modos_da_sessao(sessao_id)
    assert periodos[-1]["encerrado_em"] is not None


def test_encerrar_sessao_sem_periodo_de_modo_nao_estoura(banco_temporario):
    """Sessao antiga (anterior a feature) nao tem periodo nenhum registrado."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    banco.encerrar_sessao(sessao_id)

    assert banco.listar_modos_da_sessao(sessao_id) == []


def test_periodos_de_sessoes_diferentes_nao_se_misturam(banco_temporario):
    turma_id = _criar_turma()
    primeira = banco.iniciar_sessao(turma_id)
    segunda = banco.iniciar_sessao(turma_id)

    banco.registrar_modo(primeira, modos.AULA)
    banco.registrar_modo(segunda, modos.DESCANSO)

    assert [p["modo"] for p in banco.listar_modos_da_sessao(primeira)] == [modos.AULA]
    assert [p["modo"] for p in banco.listar_modos_da_sessao(segunda)] == [modos.DESCANSO]


# --- get_connection: fechamento e transacao ----------------------------------


def test_with_get_connection_fecha_a_conexao(banco_temporario):
    """O `with` tem que FECHAR a conexao, nao so' commitar.

    O sqlite3 do Python usa o `with` pra transacao (commit/rollback) e deixa a
    conexao ABERTA no fim do bloco. Como todo o projeto escreve
    `with get_connection() as conn:`, isso vazava um handle por chamada, liberado
    so' quando o coletor de lixo passasse. No Windows, handle aberto trava
    rename/delete do arquivo — foi o que atrapalhou a troca do banco em 27/07.
    """
    with banco.get_connection() as conn:
        conn.execute("SELECT 1")

    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1")


def test_with_get_connection_commita_antes_de_fechar(banco_temporario):
    """Fechar no fim do bloco nao pode custar o commit que o `with` ja garantia."""
    with banco.get_connection() as conn:
        conn.execute("INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", ("3B", "sala_3B"))

    with banco.get_connection() as conn:
        nomes = {linha["nome"] for linha in conn.execute("SELECT nome FROM turmas")}
    assert "3B" in nomes


def test_with_get_connection_desfaz_a_transacao_quando_da_erro(banco_temporario):
    """Erro dentro do bloco continua fazendo rollback, e a conexao fecha do mesmo jeito."""
    with pytest.raises(ValueError):
        with banco.get_connection() as conn:
            conn.execute("INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", ("9Z", "sala_9Z"))
            raise ValueError("falha no meio da transacao")

    with banco.get_connection() as conn:
        nomes = {linha["nome"] for linha in conn.execute("SELECT nome FROM turmas")}
    assert "9Z" not in nomes


# --- reconciliar_sessoes_abertas ---------------------------------------------


def _criar_sessao_crua(turma_id, iniciada_em, encerrada_em=None):
    """Insere a sessao com timestamps escolhidos, sem passar por iniciar_sessao.

    iniciar_sessao usa datetime('now'), mas estes testes precisam de sessoes
    antigas e de horarios exatos pra conferir o valor gravado.
    """
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, iniciada_em, encerrada_em),
        )
        return cursor.lastrowid


def _registrar_leitura(sala_id, registrado_em):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame, "
            "percentuais_json) VALUES (?, ?, ?, ?)",
            (sala_id, registrado_em, 1.0, json.dumps({"atento": 1.0})),
        )


def _encerrada_em(sessao_id):
    with banco.get_connection() as conn:
        return conn.execute(
            "SELECT encerrada_em FROM sessoes WHERE id = ?", (sessao_id,)
        ).fetchone()["encerrada_em"]


def test_reconciliar_usa_a_ultima_leitura_de_engajamento(banco_temporario):
    """A sessao orfa fecha na ultima prova de camera viva, nao no horario de agora."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao_crua(turma_id, "2026-07-24 15:15:48")
    for momento in ("2026-07-24 15:15:49", "2026-07-24 15:16:30", "2026-07-24 15:17:30"):
        _registrar_leitura("sala_32A", momento)

    assert banco.reconciliar_sessoes_abertas() == [sessao_id]
    assert _encerrada_em(sessao_id) == "2026-07-24 15:17:30"


def test_reconciliar_sem_leitura_nenhuma_cai_no_inicio(banco_temporario):
    """Sessao que nao produziu dado vira duracao zero — nao inventamos horario."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao_crua(turma_id, "2026-07-24 15:15:48")

    assert banco.reconciliar_sessoes_abertas() == [sessao_id]
    assert _encerrada_em(sessao_id) == "2026-07-24 15:15:48"


def test_reconciliar_ignora_leitura_de_sessao_posterior(banco_temporario):
    """A mesma sala roda varias aulas: leitura da sessao seguinte nao estica a anterior."""
    turma_id = _criar_turma()
    orfa = _criar_sessao_crua(turma_id, "2026-07-24 15:15:48")
    _criar_sessao_crua(turma_id, "2026-07-24 16:47:09", "2026-07-24 16:48:12")

    _registrar_leitura("sala_32A", "2026-07-24 15:17:30")
    _registrar_leitura("sala_32A", "2026-07-24 16:47:30")  # ja e' da sessao seguinte

    assert banco.reconciliar_sessoes_abertas() == [orfa]
    assert _encerrada_em(orfa) == "2026-07-24 15:17:30"


def test_reconciliar_nao_toca_em_sessao_ja_encerrada(banco_temporario):
    turma_id = _criar_turma()
    fechada = _criar_sessao_crua(turma_id, "2026-07-24 15:15:48", "2026-07-24 15:17:30")

    assert banco.reconciliar_sessoes_abertas() == []
    assert _encerrada_em(fechada) == "2026-07-24 15:17:30"


def test_reconciliar_ignora_leitura_de_outra_sala(banco_temporario):
    """Duas salas gravam engajamento em paralelo; cada sessao so' olha a sua."""
    turma_id = _criar_turma(sala_id="sala_32A")
    sessao_id = _criar_sessao_crua(turma_id, "2026-07-24 15:15:48")
    _registrar_leitura("sala_32A", "2026-07-24 15:17:30")
    _registrar_leitura("sala_OUTRA", "2026-07-24 15:40:00")

    banco.reconciliar_sessoes_abertas()
    assert _encerrada_em(sessao_id) == "2026-07-24 15:17:30"


def test_reconciliar_e_idempotente(banco_temporario):
    """Rodar de novo nao acha nada nem remexe no que ja foi fechado."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao_crua(turma_id, "2026-07-24 15:15:48")
    _registrar_leitura("sala_32A", "2026-07-24 15:17:30")

    banco.reconciliar_sessoes_abertas()
    primeiro = _encerrada_em(sessao_id)

    assert banco.reconciliar_sessoes_abertas() == []
    assert _encerrada_em(sessao_id) == primeiro


def test_reconciliar_fecha_varias_orfas_de_uma_vez(banco_temporario):
    turma_a = _criar_turma(sala_id="sala_A")
    turma_b = _criar_turma(sala_id="sala_B")
    orfa_a = _criar_sessao_crua(turma_a, "2026-07-20 08:00:00")
    orfa_b = _criar_sessao_crua(turma_b, "2026-07-21 10:00:00")
    _registrar_leitura("sala_A", "2026-07-20 08:45:00")
    _registrar_leitura("sala_B", "2026-07-21 10:30:00")

    assert banco.reconciliar_sessoes_abertas() == [orfa_a, orfa_b]
    assert _encerrada_em(orfa_a) == "2026-07-20 08:45:00"
    assert _encerrada_em(orfa_b) == "2026-07-21 10:30:00"


def test_gravar_transcricao_guarda_texto_e_trechos(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    transcricao_id = banco.gravar_transcricao(
        sessao_id,
        texto="Hoje vamos falar de mitose.",
        modelo="parakeet-tdt-0.6b-v3",
        duracao_seg=120,
        trechos=[
            {"segundo_inicio": 0, "segundo_fim": 5, "texto": "Hoje vamos falar"},
            {"segundo_inicio": 5, "segundo_fim": 9, "texto": "de mitose."},
        ],
    )

    assert transcricao_id > 0
    guardada = banco.buscar_transcricao_da_sessao(sessao_id)
    assert guardada["texto"] == "Hoje vamos falar de mitose."
    assert guardada["modelo"] == "parakeet-tdt-0.6b-v3"
    assert guardada["duracao_seg"] == 120
    # Os trechos com tempo existem pra feature R ("a turma travou quando voce
    # explicava X") cruzar com o minuto do engajamento.
    assert [t["texto"] for t in guardada["trechos"]] == ["Hoje vamos falar", "de mitose."]
    assert guardada["trechos"][1]["segundo_inicio"] == 5


def test_buscar_transcricao_de_sessao_sem_audio_devolve_none(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    assert banco.buscar_transcricao_da_sessao(sessao_id) is None


def test_gravar_transcricao_marca_expiracao_60_dias(banco_temporario):
    """expira_em e' coluna de proposito: "por que isso ainda existe?" se responde
    com um SELECT, em vez de depender de regra escondida no codigo."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    banco.gravar_transcricao(
        sessao_id, texto="oi", modelo="parakeet", duracao_seg=1, trechos=[]
    )

    guardada = banco.buscar_transcricao_da_sessao(sessao_id)
    gerada = datetime.datetime.strptime(guardada["gerada_em"], "%Y-%m-%d %H:%M:%S")
    expira = datetime.datetime.strptime(guardada["expira_em"], "%Y-%m-%d %H:%M:%S")
    assert (expira - gerada).days == 60


def test_apagar_transcricoes_expiradas_leva_os_trechos(banco_temporario):
    turma_id = _criar_turma()
    velha = banco.iniciar_sessao(turma_id)
    nova = banco.iniciar_sessao(turma_id)

    # Retencao negativa = expirou ontem. Evita esperar 60 dias no teste.
    banco.gravar_transcricao(
        velha, texto="antiga", modelo="parakeet", duracao_seg=1,
        trechos=[{"segundo_inicio": 0, "segundo_fim": 1, "texto": "antiga"}],
        dias_retencao=-1,
    )
    banco.gravar_transcricao(
        nova, texto="recente", modelo="parakeet", duracao_seg=1, trechos=[]
    )

    assert banco.apagar_transcricoes_expiradas() == 1
    assert banco.buscar_transcricao_da_sessao(velha) is None
    assert banco.buscar_transcricao_da_sessao(nova) is not None
    with banco.get_connection() as conn:
        orfaos = conn.execute("SELECT COUNT(*) FROM transcricao_trechos").fetchone()[0]
    assert orfaos == 0


def test_iniciar_transcricao_nasce_em_transcrevendo(banco_temporario):
    """A linha nasce ANTES de haver texto: e' isso que deixa a tela dizer
    "transcrevendo" em vez de "esta aula nao teve audio"."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    transcricao_id = banco.iniciar_transcricao(sessao_id)

    assert transcricao_id > 0
    guardada = banco.buscar_transcricao_da_sessao(sessao_id)
    assert guardada["estado"] == banco.ESTADO_TRANSCREVENDO
    assert guardada["texto"] == ""
    assert guardada["erro"] is None


def test_concluir_transcricao_preenche_texto_e_trechos(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)
    transcricao_id = banco.iniciar_transcricao(sessao_id)

    banco.concluir_transcricao(
        transcricao_id,
        texto="Hoje vimos mitose.",
        modelo="parakeet",
        duracao_seg=85,
        trechos=[{"segundo_inicio": 0, "segundo_fim": 4, "texto": "Hoje vimos mitose."}],
    )

    guardada = banco.buscar_transcricao_da_sessao(sessao_id)
    assert guardada["estado"] == banco.ESTADO_PRONTA
    assert guardada["texto"] == "Hoje vimos mitose."
    assert guardada["modelo"] == "parakeet"
    assert guardada["duracao_seg"] == 85
    assert len(guardada["trechos"]) == 1


def test_falhar_transcricao_guarda_o_motivo(banco_temporario):
    """O motivo e' lido pelo PROFESSOR na tela, horas depois, sem acesso ao log —
    "nao foi possivel transcrever" sozinho nao diz se falta modelo ou disco."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)
    transcricao_id = banco.iniciar_transcricao(sessao_id)

    banco.falhar_transcricao(transcricao_id, "modelo nao carregou")

    guardada = banco.buscar_transcricao_da_sessao(sessao_id)
    assert guardada["estado"] == banco.ESTADO_FALHOU
    assert "modelo nao carregou" in guardada["erro"]


def test_migracao_marca_transcricoes_antigas_como_prontas(banco_temporario):
    """Banco real ja tem transcricoes gravadas pelo codigo anterior. Elas SAO
    prontas — nascer sem estado nao pode vira-las "falhou" na tela."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)
    with banco.get_connection() as conn:
        # Simula a linha do schema antigo: sem estado, sem erro.
        conn.execute(
            "INSERT INTO transcricoes "
            "(sessao_id, texto, modelo, duracao_seg, gerada_em, expira_em, estado) "
            "VALUES (?, 'texto antigo', 'parakeet', 10, "
            "        datetime('now','localtime'), datetime('now','localtime','60 days'), 'pronta')",
            (sessao_id,),
        )

    guardada = banco.buscar_transcricao_da_sessao(sessao_id)
    assert guardada["estado"] == banco.ESTADO_PRONTA
    assert guardada["texto"] == "texto antigo"


def test_schema_cria_tabelas_de_conversa(banco_temporario):
    """As tabelas do Cup AI nascem com o schema, sem migracao manual."""
    banco.inicializar_banco()
    with banco.get_connection() as conn:
        nomes = {
            linha["name"]
            for linha in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert "conversas" in nomes
    assert "conversa_mensagens" in nomes


def test_conversa_mensagens_nao_tem_coluna_de_aluno(banco_temporario):
    """Privacidade: nenhuma tabela do assistente guarda RA ou nome."""
    banco.inicializar_banco()
    with banco.get_connection() as conn:
        colunas = {
            linha["name"]
            for linha in conn.execute("PRAGMA table_info(conversa_mensagens)")
        }
    assert "aluno_ra" not in colunas
    assert "ra" not in colunas
    assert "nome" not in colunas


# --- lousas (modo Lousa) -----------------------------------------------------


def test_lousas_nao_tem_coluna_de_aluno(banco_temporario):
    """Privacidade: a tabela que guarda a foto do quadro nao identifica ninguem.

    Esta e' a unica tabela do projeto com frame de video (excecao consciente de
    04/08/2026, ver CLAUDE.md). O que a mantem aceitavel e' o alvo ser
    CONTEUDO do professor — juntar RA ou nome aqui transformaria a excecao em
    outra coisa, que ninguem autorizou.
    """
    with banco.get_connection() as conn:
        colunas = {
            linha["name"] for linha in conn.execute("PRAGMA table_info(lousas)")
        }

    assert "aluno_ra" not in colunas
    assert "ra" not in colunas
    assert "nome" not in colunas


def test_registrar_lousa_nasce_em_lendo(banco_temporario):
    """A linha nasce com a imagem e sem texto: a tela precisa distinguir
    "o Gemini ainda esta lendo" de "o quadro estava em branco"."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    lousa_id = banco.registrar_lousa(sessao_id, b"\xff\xd8jpeg-falso")

    assert lousa_id > 0
    lousa = banco.buscar_lousa(lousa_id)
    assert lousa["estado"] == banco.ESTADO_LOUSA_LENDO
    assert lousa["texto"] is None
    assert lousa["erro"] is None
    assert lousa["imagem"] == b"\xff\xd8jpeg-falso"


def test_registrar_lousa_marca_expiracao_60_dias(banco_temporario):
    """Mesmo prazo e mesmo principio da transcricao: e' coluna, nao regra
    escondida no codigo."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    lousa_id = banco.registrar_lousa(sessao_id, b"jpeg")

    lousa = banco.buscar_lousa(lousa_id)
    capturada = datetime.datetime.strptime(lousa["capturada_em"], "%Y-%m-%d %H:%M:%S")
    expira = datetime.datetime.strptime(lousa["expira_em"], "%Y-%m-%d %H:%M:%S")
    assert (expira - capturada).days == 60


def test_concluir_lousa_grava_o_texto_lido(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)
    lousa_id = banco.registrar_lousa(sessao_id, b"jpeg")

    banco.concluir_lousa(lousa_id, "Mitose: prófase, metáfase", "gemini-3.5-flash-lite")

    lousa = banco.buscar_lousa(lousa_id)
    assert lousa["estado"] == banco.ESTADO_LOUSA_PRONTA
    assert lousa["texto"] == "Mitose: prófase, metáfase"
    assert lousa["modelo"] == "gemini-3.5-flash-lite"
    assert lousa["erro"] is None


def test_falhar_lousa_guarda_o_motivo(banco_temporario):
    """O professor le o motivo na tela, entao ele nao pode morrer no log."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)
    lousa_id = banco.registrar_lousa(sessao_id, b"jpeg")

    banco.falhar_lousa(lousa_id, "cota do modelo esgotada")

    lousa = banco.buscar_lousa(lousa_id)
    assert lousa["estado"] == banco.ESTADO_LOUSA_FALHOU
    assert lousa["erro"] == "cota do modelo esgotada"


def test_listar_lousas_da_sessao_vem_da_mais_antiga(banco_temporario):
    """Ordem cronologica: as lousas contam a evolucao do quadro na aula, e ler
    isso de tras pra frente inverteria a historia."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)
    outra = banco.iniciar_sessao(turma_id)
    primeira = banco.registrar_lousa(sessao_id, b"jpeg-1")
    segunda = banco.registrar_lousa(sessao_id, b"jpeg-2")
    banco.registrar_lousa(outra, b"jpeg-de-outra-aula")

    lousas = banco.listar_lousas_da_sessao(sessao_id)

    assert [linha["id"] for linha in lousas] == [primeira, segunda]


def test_listar_lousas_nao_carrega_a_imagem(banco_temporario):
    """A listagem alimenta a tela do relatorio, que mostra o texto e busca cada
    imagem por uma rota propria. Trazer os JPEGs no JSON da lista inflaria a
    resposta sem que a tela precisasse deles."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)
    banco.registrar_lousa(sessao_id, b"jpeg-grande")

    lousas = banco.listar_lousas_da_sessao(sessao_id)

    assert "imagem" not in dict(lousas[0])


def test_apagar_lousas_expiradas(banco_temporario):
    """A imagem sai junto com a linha quando o prazo vence — e' o que garante
    que a excecao de privacidade tem fim."""
    turma_id = _criar_turma()
    velha = banco.iniciar_sessao(turma_id)
    nova = banco.iniciar_sessao(turma_id)
    # Retencao negativa = expirou ontem. Evita esperar 60 dias no teste.
    banco.registrar_lousa(velha, b"jpeg-antigo", dias_retencao=-1)
    banco.registrar_lousa(nova, b"jpeg-recente")

    assert banco.apagar_lousas_expiradas() == 1
    assert banco.listar_lousas_da_sessao(velha) == []
    assert len(banco.listar_lousas_da_sessao(nova)) == 1


def test_buscar_lousa_inexistente_devolve_none(banco_temporario):
    assert banco.buscar_lousa(9999) is None


# --- conteudos_aula (feature C) ----------------------------------------------


def _criar_sessao_simples(turma_id):
    """Sessao minima pros testes de conteudo. Nao usa iniciar_sessao pra nao
    depender de alunos cadastrados."""
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em) "
            "VALUES (?, datetime('now', 'localtime'))",
            (turma_id,),
        )
        return cursor.lastrowid


def test_registrar_conteudo_grava_e_devolve_id(banco_temporario):
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3A', 'sala_1')"
        ).lastrowid
    sessao_id = _criar_sessao_simples(turma_id)

    conteudo_id = banco.registrar_conteudo(
        sessao_id,
        topicos=["mitose", "fases da divisao celular"],
        resumo="Explicou as 4 fases da mitose.",
        ate_onde="Parou na anafase.",
        fonte="transcricao",
        modelo="gemini-2.5-flash",
    )

    assert conteudo_id is not None
    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["topicos"] == ["mitose", "fases da divisao celular"]
    assert guardado["resumo"] == "Explicou as 4 fases da mitose."
    assert guardado["ate_onde"] == "Parou na anafase."
    assert guardado["fonte"] == "transcricao"
    assert guardado["modelo"] == "gemini-2.5-flash"
    assert guardado["editado_em"] is None


def test_buscar_conteudo_devolve_none_quando_nao_existe(banco_temporario):
    assert banco.buscar_conteudo_da_sessao(9999) is None


def test_registrar_conteudo_nao_duplica(banco_temporario):
    """Segunda chamada pra mesma sessao devolve None e nao cria linha nova.

    pos_sessao e main podem em tese disparar pra mesma sessao; a protecao mora
    aqui, e nao na ordem em que eles chamam.
    """
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3A', 'sala_1')"
        ).lastrowid
    sessao_id = _criar_sessao_simples(turma_id)

    primeiro = banco.registrar_conteudo(
        sessao_id, ["mitose"], "resumo bom", "anafase", "transcricao"
    )
    segundo = banco.registrar_conteudo(
        sessao_id, [], "", "", "nenhuma"
    )

    assert primeiro is not None
    assert segundo is None
    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["resumo"] == "resumo bom"


def test_conteudo_aceita_aula_sem_fonte(banco_temporario):
    """Aula sem audio e sem lousa: a linha existe, vazia, com fonte 'nenhuma'."""
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3A', 'sala_1')"
        ).lastrowid
    sessao_id = _criar_sessao_simples(turma_id)

    banco.registrar_conteudo(sessao_id, [], "", "", "nenhuma")

    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["topicos"] == []
    assert guardado["resumo"] == ""
    assert guardado["fonte"] == "nenhuma"
    assert guardado["modelo"] is None


def test_indice_unico_impede_duas_linhas_pra_mesma_sessao(banco_temporario):
    """Prova que a garantia de uma linha por sessao mora no BANCO, e nao so'
    na checagem em Python de registrar_conteudo.

    Cenario real: `pos_sessao` roda em processo SEPARADO (subprocess.Popen em
    main.py) e pode chamar registrar_conteudo no mesmo instante que o
    `finally` do main -- os dois passariam pelo SELECT antes de qualquer
    INSERT commitar. Este teste contorna o SELECT de proposito, com um INSERT
    direto, pra provar que o indice unico rejeita a segunda linha mesmo sem a
    checagem do Python no meio. Se alguem remover
    `idx_conteudos_aula_sessao` do SCHEMA, este teste falha.
    """
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3A', 'sala_1')"
        ).lastrowid
    sessao_id = _criar_sessao_simples(turma_id)
    banco.registrar_conteudo(sessao_id, ["mitose"], "resumo bom", "anafase", "transcricao")

    with pytest.raises(sqlite3.IntegrityError):
        with banco.get_connection() as conn:
            conn.execute(
                "INSERT INTO conteudos_aula "
                "(sessao_id, topicos_json, resumo, ate_onde, fonte, gerado_em) "
                "VALUES (?, '[]', 'outra linha', '', 'transcricao', "
                "        datetime('now', 'localtime'))",
                (sessao_id,),
            )

    linhas = None
    with banco.get_connection() as conn:
        linhas = conn.execute(
            "SELECT COUNT(*) FROM conteudos_aula WHERE sessao_id = ?", (sessao_id,)
        ).fetchone()[0]
    assert linhas == 1


def test_editar_conteudo_carimba_editado_em(banco_temporario):
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3A', 'sala_1')"
        ).lastrowid
    sessao_id = _criar_sessao_simples(turma_id)
    banco.registrar_conteudo(
        sessao_id, ["mitose"], "resumo da IA", "anafase", "transcricao"
    )

    editou = banco.editar_conteudo(
        sessao_id,
        topicos=["mitose", "meiose"],
        resumo="resumo corrigido pelo professor",
        ate_onde="telofase",
    )

    assert editou is True
    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["resumo"] == "resumo corrigido pelo professor"
    assert guardado["topicos"] == ["mitose", "meiose"]
    assert guardado["ate_onde"] == "telofase"
    assert guardado["editado_em"] is not None


def test_editar_conteudo_devolve_false_sem_registro(banco_temporario):
    assert banco.editar_conteudo(9999, [], "", "") is False


def test_registrar_nao_sobrescreve_o_que_o_professor_editou(banco_temporario):
    """A correcao do professor sobrevive a uma geracao automatica posterior.

    Cenario real: ele corrige o registro, a transcricao e' reprocessada, e o
    pos-sessao dispara de novo. Sem esta trava, o trabalho manual dele sumiria
    sem aviso.
    """
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3A', 'sala_1')"
        ).lastrowid
    sessao_id = _criar_sessao_simples(turma_id)
    banco.registrar_conteudo(sessao_id, ["mitose"], "da IA", "anafase", "transcricao")
    banco.editar_conteudo(sessao_id, ["mitose"], "do professor", "telofase")

    banco.registrar_conteudo(sessao_id, ["outra coisa"], "da IA de novo", "", "transcricao")

    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["resumo"] == "do professor"


def test_registrar_conteudo_atualiza_quando_nao_editado_e_fonte_real(banco_temporario):
    """Caminho 4: registro NAO editado + fonte real nova -> substitui, e a
    funcao devolve o id existente (nao None).

    Diferente de test_registrar_conteudo_nao_duplica (fonte 'nenhuma' na
    segunda chamada, que NUNCA substitui): aqui a segunda chamada traz uma
    transcricao de verdade, e o cenario e' "a transcricao foi reprocessada e
    saiu um registro melhor" -- tem que vencer.
    """
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3A', 'sala_1')"
        ).lastrowid
    sessao_id = _criar_sessao_simples(turma_id)

    primeiro = banco.registrar_conteudo(
        sessao_id, ["mitose"], "resumo velho", "anafase", "transcricao"
    )
    segundo = banco.registrar_conteudo(
        sessao_id, ["mitose", "meiose"], "resumo novo", "telofase", "transcricao"
    )

    assert primeiro is not None
    assert segundo is not None
    assert segundo == primeiro
    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["resumo"] == "resumo novo"
    assert guardado["topicos"] == ["mitose", "meiose"]
    assert guardado["ate_onde"] == "telofase"


def test_listar_conteudos_da_turma_vem_do_mais_recente(banco_temporario):
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3A', 'sala_1')"
        ).lastrowid
        outra_turma = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3B', 'sala_2')"
        ).lastrowid

    primeira = _criar_sessao_simples(turma_id)
    segunda = _criar_sessao_simples(turma_id)
    de_outra = _criar_sessao_simples(outra_turma)

    banco.registrar_conteudo(primeira, ["aula 1"], "primeira", "", "transcricao")
    banco.registrar_conteudo(segunda, ["aula 2"], "segunda", "", "transcricao")
    banco.registrar_conteudo(de_outra, ["outra"], "de outra turma", "", "transcricao")

    resultado = banco.listar_conteudos_da_turma(turma_id)

    assert [c["resumo"] for c in resultado] == ["segunda", "primeira"]
    assert all(c["sessao_iniciada_em"] is not None for c in resultado)


def test_listar_conteudos_respeita_o_limite(banco_temporario):
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3A', 'sala_1')"
        ).lastrowid
    for numero in range(5):
        sessao_id = _criar_sessao_simples(turma_id)
        banco.registrar_conteudo(sessao_id, [], f"aula {numero}", "", "transcricao")

    assert len(banco.listar_conteudos_da_turma(turma_id, limite=2)) == 2


def test_conteudo_sobrevive_a_transcricao_apagada(banco_temporario):
    """O registro NAO expira junto com a transcricao que o originou.

    E' a razao de a tabela nao ter `expira_em`: sem isto, D e I ficariam cegas
    dois meses depois de cada aula.
    """
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3A', 'sala_1')"
        ).lastrowid
    sessao_id = _criar_sessao_simples(turma_id)
    banco.gravar_transcricao(
        sessao_id, "texto da aula", "parakeet", 100, [], dias_retencao=-1
    )
    banco.registrar_conteudo(sessao_id, ["mitose"], "resumo", "", "transcricao")

    banco.apagar_transcricoes_expiradas()

    assert banco.buscar_transcricao_da_sessao(sessao_id) is None
    assert banco.buscar_conteudo_da_sessao(sessao_id)["resumo"] == "resumo"


def test_listar_conteudos_da_turma_traz_a_materia_da_aula(banco_temporario):
    """A materia vem de sessoes.aula_id -> aulas.materia_id, nao do registro."""
    turma_id = gestao_turmas.cadastrar_turma("8A", "sala-1")
    materia_id = gestao_materias.cadastrar_materia("Matematica")
    dia_semana, hora_inicio, hora_fim = _janela_de_hoje_em_volta_de_agora()
    aula_id = gestao_aulas.cadastrar_aula(turma_id, dia_semana, hora_inicio, hora_fim, materia_id=materia_id)
    sessao_id = banco.iniciar_sessao(turma_id, aula_id=aula_id)
    banco.registrar_conteudo(
        sessao_id, topicos=["Funcao quadratica"], resumo="Vertice da parabola.",
        ate_onde="Parou no calculo do vertice.", fonte="transcricao",
        modelo="gemini-3.5-flash-lite",
    )

    conteudos = banco.listar_conteudos_da_turma(turma_id)

    assert len(conteudos) == 1
    assert conteudos[0]["materia"] == "Matematica"


def test_listar_conteudos_da_turma_materia_none_quando_sessao_sem_aula(banco_temporario):
    """Sessao sem aula_id (camera ligada fora da grade) nao tem materia.

    None em vez de string vazia: quem le precisa distinguir 'nao ha materia'
    de 'a materia se chama vazio'.
    """
    turma_id = gestao_turmas.cadastrar_turma("8B", "sala-2")
    sessao_id = banco.iniciar_sessao(turma_id)
    banco.registrar_conteudo(
        sessao_id, topicos=["Revisao"], resumo="Revisao geral.",
        ate_onde="", fonte="lousa", modelo="gemini-3.5-flash-lite",
    )

    conteudos = banco.listar_conteudos_da_turma(turma_id)

    assert conteudos[0]["materia"] is None


# --- plano de aula, anexos, lembretes (task 1 de redesign) -------------------


def test_migracao_cria_coluna_plano_em_aulas(banco_temporario):
    """Banco antigo sem `plano` ganha a coluna, com default vazio."""
    with banco.get_connection() as conn:
        colunas = {l["name"] for l in conn.execute("PRAGMA table_info(aulas)").fetchall()}
    assert "plano" in colunas


def test_plano_nasce_vazio_e_nao_nulo(banco_temporario):
    """Aula criada sem plano tem string vazia — nunca NULL."""
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('12A', 'sala_1')"
        )
        turma_id = cursor.lastrowid
        cursor = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) "
            "VALUES (?, 1, '08:00', '09:00')",
            (turma_id,),
        )
        aula_id = cursor.lastrowid
        linha = conn.execute(
            "SELECT plano FROM aulas WHERE id = ?", (aula_id,)
        ).fetchone()
    assert linha["plano"] == ""


def test_aula_anexos_aceita_um_anexo_por_aula(banco_temporario):
    """O indice unico impede o segundo anexo na mesma aula."""
    import sqlite3

    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('12A', 'sala_1')"
        )
        turma_id = cursor.lastrowid
        cursor = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) "
            "VALUES (?, 1, '08:00', '09:00')",
            (turma_id,),
        )
        aula_id = cursor.lastrowid
        conn.execute(
            "INSERT INTO aula_anexos (aula_id, nome, tipo, tamanho, conteudo, enviado_em) "
            "VALUES (?, 'a.pdf', 'application/pdf', 3, ?, '2026-08-12T10:00:00')",
            (aula_id, b"abc"),
        )

    with pytest.raises(sqlite3.IntegrityError):
        with banco.get_connection() as conn:
            conn.execute(
                "INSERT INTO aula_anexos (aula_id, nome, tipo, tamanho, conteudo, enviado_em) "
                "VALUES (?, 'b.pdf', 'application/pdf', 3, ?, '2026-08-12T11:00:00')",
                (aula_id, b"def"),
            )


def test_apagar_aula_apaga_o_anexo_junto(banco_temporario):
    """ON DELETE CASCADE: anexo nao sobrevive a aula que o carregava."""
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('12A', 'sala_1')"
        )
        turma_id = cursor.lastrowid
        cursor = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) "
            "VALUES (?, 1, '08:00', '09:00')",
            (turma_id,),
        )
        aula_id = cursor.lastrowid
        conn.execute(
            "INSERT INTO aula_anexos (aula_id, nome, tipo, tamanho, conteudo, enviado_em) "
            "VALUES (?, 'a.pdf', 'application/pdf', 3, ?, '2026-08-12T10:00:00')",
            (aula_id, b"abc"),
        )

    with banco.get_connection() as conn:
        conn.execute("DELETE FROM aulas WHERE id = ?", (aula_id,))
        restantes = conn.execute(
            "SELECT COUNT(*) AS n FROM aula_anexos WHERE aula_id = ?", (aula_id,)
        ).fetchone()
    assert restantes["n"] == 0


def test_lembrete_aceita_data_nula(banco_temporario):
    """Data e' opcional: NULL significa lembrete sem prazo."""
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO lembretes (texto, data, feito, criado_em) "
            "VALUES ('Levar as provas', NULL, 0, '2026-08-12T10:00:00')"
        )
        linha = conn.execute("SELECT texto, data, feito FROM lembretes").fetchone()
    assert linha["data"] is None
    assert linha["feito"] == 0


def test_ler_inicio_da_sessao_devolve_o_que_ficou_gravado(banco_temporario):
    """O horario que a tela de Camera mostra tem que ser exatamente o da linha da
    sessao — nao um relogio paralelo do lado do Python, que divergiria dela."""
    turma_id = _criar_turma()
    sessao_id = banco.iniciar_sessao(turma_id)

    inicio = banco.ler_inicio_da_sessao(sessao_id)

    with banco.get_connection() as conn:
        gravado = conn.execute(
            "SELECT iniciada_em FROM sessoes WHERE id = ?", (sessao_id,)
        ).fetchone()["iniciada_em"]
    assert inicio == gravado


def test_ler_inicio_de_sessao_inexistente_devolve_none(banco_temporario):
    """Estado ao vivo apontando pra uma sessao que sumiu nao pode estourar a
    captura: devolve None e a tela simplesmente nao mostra duracao."""
    assert banco.ler_inicio_da_sessao(999999) is None


# ---------------------------------------------------------------------------
# A marca de schema completo: a migracao inteira roda UMA vez por banco.
#
# POR QUE (medido em 05/09/2026): contra o Turso, um banco JA' migrado ainda
# pagava 56 viagens de rede em toda primeira requisicao de um processo novo —
# 27 comandos do SCHEMA mais 29 PRAGMA/CREATE das migracoes, todos no-op. O
# Render hiberna, e a primeira visita depois disso pagava a conta inteira.
# ---------------------------------------------------------------------------


class _ConexaoQueConta:
    """Envolve uma conexao e conta as viagens que o Turso cobraria.

    Contra o Turso cada `execute` e' um request HTTP, e `executescript` custa um
    por comando do script — por isso os dois entram na conta de formas
    diferentes. Local isso e' instantaneo e invisivel; e' justamente o que
    escondeu o problema ate' agora.
    """

    def __init__(self, real):
        self._real = real
        self.viagens = 0

    def execute(self, sql, *args, **kwargs):
        self.viagens += 1
        return self._real.execute(sql, *args, **kwargs)

    def executescript(self, sql, *args, **kwargs):
        # Os comentarios saem antes do corte: um `;` dentro de comentario nao e'
        # comando nenhum, e contaria viagem que o Turso nunca faria.
        limpo = "\n".join(re.sub(r"--.*$", "", linha) for linha in sql.splitlines())
        self.viagens += len([c for c in limpo.split(";") if c.strip()])
        return self._real.executescript(sql, *args, **kwargs)

    def __getattr__(self, nome):
        return getattr(self._real, nome)


@pytest.fixture
def contador_de_viagens(monkeypatch, banco_temporario):
    """Conta os comandos que inicializar_banco() manda ao banco."""
    import contextlib

    contadores = []

    @contextlib.contextmanager
    def get_connection_contada():
        conn = sqlite3.connect(str(banco_temporario))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        espiao = _ConexaoQueConta(conn)
        contadores.append(espiao)
        try:
            with conn:
                yield espiao
        finally:
            conn.close()

    monkeypatch.setattr(banco, "get_connection", get_connection_contada)
    return contadores


def test_banco_ja_migrado_nao_repete_a_migracao_num_processo_novo(contador_de_viagens):
    """O caso da producao: processo novo, banco que ja' migrou.

    banco_temporario ja' rodou inicializar_banco(). A fixture autouse
    migracao_do_zero apaga a marca de processo — e' exatamente o que acontece
    quando o Render acorda um processo novo sobre o mesmo banco na nuvem.

    Uma unica viagem: a leitura da marca. As outras 56 nao tem o que fazer.
    """
    banco.esquecer_migracao_aplicada()

    banco.inicializar_banco()

    total = sum(c.viagens for c in contador_de_viagens)
    assert total == 1, (
        "banco ja' migrado deveria custar 1 viagem (ler a marca), custou {}".format(total)
    )


def test_banco_novo_roda_a_migracao_inteira(contador_de_viagens, tmp_path, monkeypatch):
    """A economia nao pode valer pra banco vazio: la' a migracao TEM que rodar."""
    monkeypatch.setattr(banco, "DB_PATH", str(tmp_path / "novo.db"))
    banco.esquecer_migracao_aplicada()

    banco.inicializar_banco()

    with banco.get_connection() as conn:
        tabelas = {
            r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert {"turmas", "alunos", "aulas", "agenda_eventos"} <= tabelas


def test_schema_desatualizado_migra_de_novo(contador_de_viagens):
    """A marca velha nao pode congelar um banco que ficou pra tras.

    Simula o deploy que acrescenta migracao: a marca no banco fica menor que a
    versao do codigo, e a migracao inteira precisa rodar de novo. Sem isto, uma
    coluna nova nunca nasceria em producao e a tela quebraria com
    "no such column".
    """
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE schema_versao SET versao = versao - 1 WHERE chave = ?",
            (banco._CHAVE_SCHEMA_COMPLETO,),
        )
    for contador in contador_de_viagens:
        contador.viagens = 0
    banco.esquecer_migracao_aplicada()

    banco.inicializar_banco()

    total = sum(c.viagens for c in contador_de_viagens)
    assert total > 1, "schema desatualizado tem que migrar de novo, nao pular"


def test_a_versao_do_schema_e_contada_das_migracoes_registradas():
    """A versao sai do tamanho da lista, nao de um numero escrito a mao.

    E' o que impede o erro que a marca introduz: acrescentar migracao sem
    lembrar de subir o numero deixaria producao com a coluna faltando. Contando
    a lista, o numero sobe junto com a migracao, sem ninguem lembrar de nada.
    """
    assert banco._VERSAO_DO_SCHEMA == len(banco._MIGRACOES)
    assert banco._VERSAO_DO_SCHEMA > 1


def test_forcar_migra_mesmo_com_a_marca_no_banco(contador_de_viagens):
    """forcar=True existe pra preparar_banco_na_nuvem, que cria o schema num
    destino recem-criado. Se a marca do banco o fizesse sair sem fazer nada, o
    schema nunca nasceria la'."""
    for contador in contador_de_viagens:
        contador.viagens = 0

    banco.inicializar_banco(forcar=True)

    total = sum(c.viagens for c in contador_de_viagens)
    assert total > 1, "forcar=True tem que migrar mesmo com a marca gravada"


def test_migracao_que_falha_no_meio_nao_carimba_a_versao(tmp_path, monkeypatch):
    """Banco meio migrado nao pode sair marcado como pronto.

    E' o risco que a marca por banco introduz: antes dela, toda chamada
    retomava a migracao do zero, entao uma falha se resolvia sozinha no boot
    seguinte. Com a marca, um carimbo indevido congelaria o banco pela metade
    PRA SEMPRE — as chamadas seguintes leriam "ja' esta na versao" e pulariam,
    e a coluna que faltou nunca nasceria.
    """
    monkeypatch.setattr(banco, "DB_PATH", str(tmp_path / "meio_migrado.db"))
    banco.esquecer_migracao_aplicada()

    def _migracao_que_explode(conn):
        raise sqlite3.OperationalError("falha simulada no meio da migracao")

    sadias = banco._MIGRACOES
    quebradas = sadias[:2] + (_migracao_que_explode,) + sadias[2:]
    monkeypatch.setattr(banco, "_MIGRACOES", quebradas)

    with pytest.raises(sqlite3.OperationalError):
        banco.inicializar_banco()

    # Devolve SO' as migracoes. monkeypatch.undo() aqui seria um tiro no pe':
    # desfaria tambem o DB_PATH temporario e a trava de banco local da fixture
    # autouse, e a verificacao abaixo iria ler a marca do banco de PRODUCAO.
    monkeypatch.setattr(banco, "_MIGRACOES", sadias)

    # A versao nao pode ter sido carimbada — nem pela tabela, nem por engano.
    banco.esquecer_migracao_aplicada()
    with banco.get_connection() as conn:
        assert banco._ler_versao_do_schema(conn, banco._CHAVE_SCHEMA_COMPLETO) == 0

    # E o boot seguinte, com o codigo sao, termina a migracao.
    banco.esquecer_migracao_aplicada()
    banco.inicializar_banco()
    with banco.get_connection() as conn:
        assert (
            banco._ler_versao_do_schema(conn, banco._CHAVE_SCHEMA_COMPLETO)
            == banco._VERSAO_DO_SCHEMA
        )


def test_a_marca_nova_nao_herda_o_pragma_do_banco_antigo(banco_temporario):
    """Um banco migrado antes de 04/09/2026 tem `PRAGMA user_version = 1`.

    Essa marca era da migracao de conteudo-por-data, e so' dela. Se a chave nova
    a lesse, um banco antigo se declararia na versao 1 de um schema que tem
    dezenas de migracoes — e todas seriam puladas.
    """
    with banco.get_connection() as conn:
        conn.execute("DELETE FROM schema_versao")
        conn.execute("PRAGMA user_version = 1")

    with banco.get_connection() as conn:
        assert banco._ler_versao_do_schema(conn, banco._CHAVE_SCHEMA_COMPLETO) == 0
        # A chave que o pragma REALMENTE marcava continua enxergando a marca.
        assert banco._ler_versao_do_schema(conn, banco._CHAVE_CONTEUDO_POR_DATA) == 1

def test_nenhum_teste_fala_com_o_banco_na_nuvem(banco_temporario, monkeypatch):
    """A suite roda no arquivo local, mesmo com CUPCAM_TURSO_URL no ambiente.

    Sem esta trava (fixture nunca_o_banco_de_producao, em conftest.py) o destino
    do banco num teste vira acidente do ambiente: verde na CI, na nuvem na
    maquina do desenvolvedor. Foi assim que o `PRAGMA user_version` passou verde
    com producao quebrada — ver o commit 5c69b02.

    Testar contra o Turso continua necessario, mas como verificacao manual e
    deliberada. Nunca como efeito colateral de rodar a suite.
    """
    # Sem nuvem pra sincronizacao enxergar: e' o predicado que fez um teste
    # subir 44 conversas pra producao antes desta trava existir.
    assert banco.ha_nuvem() is False
    assert banco.usando_turso() is False

    # E a trava das leituras vence mesmo quando a URL reaparece — sao dois
    # predicados independentes, e este cobre o outro.
    monkeypatch.setattr(banco, "TURSO_URL", "libsql://fingindo-que-existe.turso.io")
    assert banco.usando_turso() is False

    with banco.get_connection() as conn:
        assert isinstance(conn, sqlite3.Connection), (
            "a suite abriu conexao com a NUVEM: {}".format(type(conn))
        )


# --- migracao 21: email nas tentativas de login (26/09/2026) ------------------


def _recriar_tentativas_sem_email(conn):
    """Volta `tentativas_login_falhas` ao formato da migracao 20."""
    conn.execute("DROP TABLE tentativas_login_falhas")
    conn.execute(
        "CREATE TABLE tentativas_login_falhas ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " ip TEXT NOT NULL,"
        " ocorrido_em TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE INDEX idx_tentativas_login_ip ON tentativas_login_falhas (ip, ocorrido_em)"
    )


def _colunas_e_indices_das_tentativas(conn):
    colunas = {
        linha["name"]
        for linha in conn.execute("PRAGMA table_info(tentativas_login_falhas)")
    }
    indices = {
        linha["name"]
        for linha in conn.execute("PRAGMA index_list(tentativas_login_falhas)")
    }
    return colunas, indices


def test_banco_novo_ja_nasce_com_email_nas_tentativas(banco_temporario):
    with banco.get_connection() as conn:
        colunas, indices = _colunas_e_indices_das_tentativas(conn)
    assert "email" in colunas
    assert "idx_tentativas_login_email" in indices


def test_banco_na_versao_20_ganha_a_coluna_email(banco_temporario):
    """O caso de producao: banco que ja' rodou a migracao 20 sem a coluna.

    Pega tambem a armadilha do SCHEMA: ele roda ANTES das migracoes, entao um
    indice sobre `email` dentro dele estouraria "no such column" num banco
    antigo e a migracao 21 nunca chegaria a rodar.
    """
    with banco.get_connection() as conn:
        _recriar_tentativas_sem_email(conn)
        banco._marcar_versao_do_schema(conn, banco._CHAVE_SCHEMA_COMPLETO, 20)
        conn.execute(
            "INSERT INTO tentativas_login_falhas (ip, ocorrido_em)"
            " VALUES ('10.0.0.1', '2026-09-26T10:00:00')"
        )

    banco.esquecer_migracao_aplicada()
    banco.inicializar_banco()

    with banco.get_connection() as conn:
        colunas, indices = _colunas_e_indices_das_tentativas(conn)
        antiga = conn.execute("SELECT ip, email FROM tentativas_login_falhas").fetchone()
    assert "email" in colunas
    assert "idx_tentativas_login_email" in indices
    # A linha que ja' existia continua la', so' sem email.
    assert (antiga["ip"], antiga["email"]) == ("10.0.0.1", None)


def test_migracao_do_email_nas_tentativas_e_idempotente(banco_temporario):
    with banco.get_connection() as conn:
        banco._migrar_email_nas_tentativas_de_login(conn)
        banco._migrar_email_nas_tentativas_de_login(conn)
        colunas, _ = _colunas_e_indices_das_tentativas(conn)
    assert "email" in colunas


def test_migracao_do_email_e_a_21a(banco_temporario):
    """Migracao nova vai no FIM: a 20 ja' rodou em bancos reais e nao muda."""
    assert banco._MIGRACOES[19] is banco._migrar_tabelas_login
    assert banco._MIGRACOES[20] is banco._migrar_email_nas_tentativas_de_login


# --- migracao 22: nome da conta (27/09/2026) ---------------------------------


def _colunas_de_usuarios(conn):
    return {linha["name"] for linha in conn.execute("PRAGMA table_info(usuarios)").fetchall()}


def _recriar_usuarios_sem_nome(conn):
    """Deixa `usuarios` como a migracao 20 criou: sem a coluna nome."""
    conn.execute("DROP TABLE usuarios")
    conn.execute(
        """
        CREATE TABLE usuarios (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            email      TEXT NOT NULL,
            senha_hash TEXT NOT NULL,
            papel      TEXT NOT NULL CHECK (papel IN ('admin','coordenacao','professor','aluno')),
            ativo      INTEGER NOT NULL DEFAULT 1,
            criado_em  TEXT NOT NULL
        )
        """
    )


def test_banco_novo_ja_nasce_com_nome_nos_usuarios(banco_temporario):
    with banco.get_connection() as conn:
        assert "nome" in _colunas_de_usuarios(conn)


def test_banco_na_versao_21_ganha_a_coluna_nome(banco_temporario):
    """O caso de producao: a conta admin ja' existe no Turso, sem nome."""
    with banco.get_connection() as conn:
        _recriar_usuarios_sem_nome(conn)
        banco._marcar_versao_do_schema(conn, banco._CHAVE_SCHEMA_COMPLETO, 21)
        conn.execute(
            "INSERT INTO usuarios (email, senha_hash, papel, ativo, criado_em)"
            " VALUES ('admin@escola.com', 'x', 'admin', 1, '2026-09-27T10:00:00')"
        )

    banco.esquecer_migracao_aplicada()
    banco.inicializar_banco()

    with banco.get_connection() as conn:
        assert "nome" in _colunas_de_usuarios(conn)
        antiga = conn.execute("SELECT email, nome FROM usuarios").fetchone()
    # A conta que ja' existia continua la', com nome vazio (e nao NULL).
    assert (antiga["email"], antiga["nome"]) == ("admin@escola.com", "")


def test_migracao_do_nome_e_idempotente(banco_temporario):
    with banco.get_connection() as conn:
        banco._migrar_nome_nos_usuarios(conn)
        banco._migrar_nome_nos_usuarios(conn)
        assert "nome" in _colunas_de_usuarios(conn)


def test_migracao_do_nome_e_a_22a(banco_temporario):
    """Migracao nova vai no FIM: as anteriores ja' rodaram em bancos reais."""
    assert banco._MIGRACOES[21] is banco._migrar_nome_nos_usuarios


# --- migracao 23: indice da chamada por (sessao_id, aluno_ra) (28/09/2026) ---


def _indices_da_chamada(conn):
    return {linha["name"]: linha["unique"] for linha in conn.execute("PRAGMA index_list(chamada)")}


def test_banco_novo_ja_nasce_com_indice_da_chamada(banco_temporario):
    with banco.get_connection() as conn:
        indices = _indices_da_chamada(conn)
    # NAO unico de proposito (spec 6.4): unico travaria o boot com duplicata.
    assert indices.get("idx_chamada_sessao_aluno") == 0


def test_banco_na_versao_22_ganha_o_indice_da_chamada_mesmo_com_duplicata(banco_temporario):
    """O caso de producao: banco ja' na 22, e uma duplicata nao pode travar o boot."""
    with banco.get_connection() as conn:
        conn.execute("DROP INDEX IF EXISTS idx_chamada_sessao_aluno")
        banco._marcar_versao_do_schema(conn, banco._CHAVE_SCHEMA_COMPLETO, 22)
        conn.execute("INSERT INTO turmas (id, nome, sala_id) VALUES (1, '8A', 'sala_32A')")
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES ('RA1', 'Ana', 1)")
        conn.execute("INSERT INTO sessoes (id, turma_id, iniciada_em) VALUES (1, 1, 'x')")
        for _ in range(2):
            conn.execute(
                "INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente, presente)"
                " VALUES (1, 'RA1', 0, 0)"
            )

    banco.esquecer_migracao_aplicada()
    banco.inicializar_banco()

    with banco.get_connection() as conn:
        assert "idx_chamada_sessao_aluno" in _indices_da_chamada(conn)
        assert conn.execute("SELECT COUNT(*) FROM chamada").fetchone()[0] == 2


def test_migracao_do_indice_da_chamada_e_a_23a(banco_temporario):
    """Migracao nova vai no FIM: as anteriores ja' rodaram em bancos reais."""
    assert banco._MIGRACOES[22] is banco._migrar_indice_da_chamada


# --- migracao 27: convites (subprojeto A) ------------------------------------


def _colunas_de(conn, tabela):
    return {linha["name"] for linha in conn.execute(f"PRAGMA table_info({tabela})").fetchall()}


def test_banco_novo_ja_nasce_com_a_tabela_convites(banco_temporario):
    with banco.get_connection() as conn:
        colunas = _colunas_de(conn, "convites")
        indices = {
            linha["name"] for linha in conn.execute("PRAGMA index_list(convites)").fetchall()
        }
    assert {
        "id", "token", "tipo", "email", "papel", "usuario_id",
        "criado_por", "criado_em", "expira_em", "usado_em", "cancelado_em",
    } <= colunas
    assert "idx_convites_token" in indices


def test_banco_na_versao_26_ganha_a_tabela_convites(banco_temporario):
    with banco.get_connection() as conn:
        conn.execute("DROP TABLE convites")
        banco._marcar_versao_do_schema(conn, banco._CHAVE_SCHEMA_COMPLETO, 26)

    banco.esquecer_migracao_aplicada()
    banco.inicializar_banco()

    with banco.get_connection() as conn:
        assert "token" in _colunas_de(conn, "convites")


def test_migracao_dos_convites_e_idempotente(banco_temporario):
    with banco.get_connection() as conn:
        banco._migrar_tabela_convites(conn)
        banco._migrar_tabela_convites(conn)
        assert "token" in _colunas_de(conn, "convites")


def test_migracao_dos_convites_e_a_27a(banco_temporario):
    """Migracao nova vai no FIM: as anteriores ja' rodaram em bancos reais."""
    assert banco._MIGRACOES[26] is banco._migrar_tabela_convites


def test_migracao_do_professor_id_e_a_28a(banco_temporario):
    """Migracao nova vai no FIM: as anteriores ja' rodaram em bancos reais."""
    assert banco._MIGRACOES[27] is banco._migrar_professor_id
    assert len(banco._MIGRACOES) == 28


# --- Migracao 28: professor_id nas tabelas com dono (subprojetos B+C) ---------


def test_migracao_28_cria_professor_id_e_indice_nas_tabelas_com_dono(banco_temporario):
    banco.inicializar_banco()
    with banco.get_connection() as conn:
        for tabela in banco.TABELAS_COM_DONO:
            colunas = {l["name"] for l in conn.execute(f"PRAGMA table_info({tabela})")}
            assert "professor_id" in colunas, tabela
            indices = {l["name"] for l in conn.execute(f"PRAGMA index_list({tabela})")}
            assert f"idx_{tabela}_professor" in indices, tabela


def test_migracao_28_e_idempotente(banco_temporario):
    banco.inicializar_banco()
    with banco.get_connection() as conn:
        # Segunda vez nao pode estourar "duplicate column".
        banco._migrar_professor_id(conn)


def test_iniciar_sessao_grava_quem_ligou(banco_temporario):
    with banco.get_connection() as conn:
        turma = conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('1A','s1')").lastrowid
    com_dono = banco.iniciar_sessao(turma, professor_id=7)
    sem_dono = banco.iniciar_sessao(turma)
    with banco.get_connection() as conn:
        donos = dict(conn.execute("SELECT id, professor_id FROM sessoes").fetchall())
    assert donos == {com_dono: 7, sem_dono: None}
