"""Cup AI por papel (subprojetos B+C, 03/10/2026).

O escopo chega as ferramentas por `escopo.usando(...)` (a rota de perguntar
abre esse bloco). Sem contexto = comportamento de antes dos papeis.
Fixture `mundo` no conftest.
"""

from cupcam.gestao import escopo as esc
from cupcam.ia import ferramentas
from cupcam.persistencia import banco

RECUSA_DO_PAPEL = {"ok": False, "erro": "Esta conta não tem acesso a essa ação."}


def _nomes_declarados():
    return {d["name"] for d in ferramentas.declaracoes()}


def _como(m, quem):
    papel = {"admin": "admin", "coord": "coordenacao", "a": "professor", "b": "professor"}[quem]
    return esc.usando(esc.Escopo(m[quem], papel))


# --- Quais ferramentas cada papel recebe -------------------------------------


def test_sem_contexto_todas_as_ferramentas(banco_temporario):
    assert _nomes_declarados() == set(ferramentas.EXECUTORES)


def test_declaracoes_por_papel(banco_temporario):
    with esc.usando(esc.Escopo(1, "professor")):
        nomes = _nomes_declarados()
    assert {"cadastrar_alunos", "editar_aluno", "criar_turma"}.isdisjoint(nomes)
    assert {"consultar_historico", "gerar_material_adaptado", "adicionar_aulas"} <= nomes

    with esc.usando(esc.Escopo(2, "coordenacao")):
        assert _nomes_declarados() == {
            "listar_turmas", "listar_alunos", "buscar_aluno", "ver_grade",
            "cadastrar_alunos", "editar_aluno", "criar_turma", "adicionar_aulas",
            "gerenciar_agenda", "gerenciar_lembretes",
        }

    with esc.usando(esc.Escopo(3, "admin")):
        assert _nomes_declarados() == set(ferramentas.EXECUTORES)


def test_executar_recusa_ferramenta_fora_do_papel(banco_temporario):
    with esc.usando(esc.Escopo(2, "coordenacao")):
        assert ferramentas.executar("consultar_historico", {"tipo": "presenca", "turma": "1A"}) == RECUSA_DO_PAPEL
    with esc.usando(esc.Escopo(1, "professor")):
        assert ferramentas.executar("criar_turma", {"nome": "X", "sala": "s"}) == RECUSA_DO_PAPEL


# --- Turmas e alunos ---------------------------------------------------------


def _segunda_turma():
    with banco.get_connection() as conn:
        t9 = conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('9Z','s9')").lastrowid
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES ('r9','Zeca',?)", (t9,))
    return t9


def test_listar_turmas_do_professor_so_as_dele(mundo):
    _segunda_turma()
    with _como(mundo, "a"):
        r = ferramentas.executar("listar_turmas", {})
    assert [t["nome"] for t in r["turmas"]] == ["1A"]
    with _como(mundo, "coord"):
        r = ferramentas.executar("listar_turmas", {})
    assert sorted(t["nome"] for t in r["turmas"]) == ["1A", "9Z"]


def test_professor_nao_resolve_turma_alheia(mundo):
    _segunda_turma()
    with _como(mundo, "a"):
        r = ferramentas.executar("listar_alunos", {"turma": "9Z"})
    assert r["ok"] is False and "não está cadastrada" in r["erro"]


def test_buscar_aluno_do_professor_so_nas_turmas_dele(mundo):
    _segunda_turma()
    with _como(mundo, "a"):
        r = ferramentas.executar("buscar_aluno", {"termo": "zeca"})
    assert r["alunos"] == []
    with _como(mundo, "coord"):
        r = ferramentas.executar("buscar_aluno", {"termo": "zeca"})
    assert [a["ra"] for a in r["alunos"]] == ["r9"]


def test_ver_grade_do_professor_so_as_aulas_dele(mundo):
    with _como(mundo, "a"):
        r = ferramentas.executar("ver_grade", {"turma": "1A"})
    assert [a["dia"] for a in r["aulas"]] == ["segunda"]
    with _como(mundo, "coord"):
        r = ferramentas.executar("ver_grade", {"turma": "1A"})
    assert len(r["aulas"]) == 2


def test_material_adaptado_de_aluno_alheio_e_recusado(mundo):
    _segunda_turma()
    with _como(mundo, "a"):
        r = ferramentas.executar("gerar_material_adaptado", {"ra": "r9"})
    assert r == {"ok": False, "erro": "não existe aluno com RA r9"}


# --- Sessoes e conteudo ------------------------------------------------------


def test_historico_do_professor_so_as_sessoes_dele(mundo):
    m = mundo
    with _como(m, "a"):
        r = ferramentas.executar("consultar_historico", {"tipo": "insight", "turma": "1A"})
    assert [s["sessao_id"] for s in r["sessoes"]] == [m["s_a"]]
    with _como(m, "admin"):
        r = ferramentas.executar("consultar_historico", {"tipo": "insight", "turma": "1A"})
    assert len(r["sessoes"]) == 3


def test_conteudo_por_id_de_sessao_alheia_some(mundo):
    m = mundo
    with _como(m, "a"):
        r = ferramentas.executar(
            "buscar_conteudo_das_aulas", {"turma": "1A", "sessao_ids": [m["s_b"]]}
        )
    assert r["ok"] is False


# --- O que a ferramenta cria tem dono; o que ela mexe precisa ser dele -------


def test_lembrete_criado_pelo_cup_ai_tem_dono_e_e_individual(mundo):
    m = mundo
    with _como(m, "a"):
        criado = ferramentas.executar("gerenciar_lembretes", {"acao": "criar", "texto": "do A"})
    with banco.get_connection() as conn:
        dono = conn.execute("SELECT professor_id FROM lembretes WHERE id = ?", (criado["lembrete_id"],)).fetchone()[0]
    assert dono == m["a"]
    with _como(m, "b"):
        lista = ferramentas.executar("gerenciar_lembretes", {"acao": "listar"})
        assert lista["lembretes"] == []
        mexer = ferramentas.executar(
            "gerenciar_lembretes", {"acao": "apagar", "lembrete_id": criado["lembrete_id"], "confirmado": True}
        )
    assert mexer["ok"] is False


def test_evento_criado_pelo_cup_ai_tem_dono_e_e_individual(mundo):
    m = mundo
    with _como(m, "a"):
        criado = ferramentas.executar(
            "gerenciar_agenda", {"acao": "criar", "data": "2026-10-05", "tipo": "nota", "titulo": "x"}
        )
    with banco.get_connection() as conn:
        dono = conn.execute("SELECT professor_id FROM agenda_eventos WHERE id = ?", (criado["evento_id"],)).fetchone()[0]
    assert dono == m["a"]
    with _como(m, "b"):
        lista = ferramentas.executar("gerenciar_agenda", {"acao": "listar", "inicio": "2026-10-01", "fim": "2026-10-31"})
        assert lista["eventos"] == []
        mexer = ferramentas.executar(
            "gerenciar_agenda", {"acao": "apagar", "evento_id": criado["evento_id"], "confirmado": True}
        )
    assert mexer["ok"] is False


def test_aula_criada_pelo_professor_no_cup_ai_tem_ele_de_dono(mundo):
    m = mundo
    with _como(m, "a"):
        r = ferramentas.executar(
            "adicionar_aulas",
            {"turma": "1A", "aulas": [{"dia_semana": "quarta", "hora_inicio": "10:00", "hora_fim": "11:00"}],
             "confirmado": True},
        )
    assert r["ok"] is True
    with banco.get_connection() as conn:
        dono = conn.execute("SELECT professor_id FROM aulas WHERE dia_semana = 3").fetchone()[0]
    assert dono == m["a"]


def test_plano_da_aula_de_outro_professor_e_recusado(mundo):
    m = mundo
    with _como(m, "a"):
        r = ferramentas.executar(
            "gerenciar_plano", {"acao": "ver", "aula_id": m["aula_b"], "data": "2026-09-29"}
        )
    assert r["ok"] is False


# --- Contexto do planejamento ------------------------------------------------


def _transcricoes(m):
    with banco.get_connection() as conn:
        for sessao, texto in ((m["s_a"], "fala do A"), (m["s_b"], "fala do B"), (m["s_auto"], "fala sem dono")):
            conn.execute(
                "INSERT INTO transcricoes (sessao_id, texto, modelo, gerada_em, expira_em, estado) "
                "VALUES (?, ?, 'teste', '2026-10-01 10:00:00', '2026-12-01 10:00:00', 'pronta')",
                (sessao, texto),
            )


def _trechos(r):
    return sorted(t["trecho"] for turma in r["turmas"] for t in turma["transcricao"])


def test_planejamento_do_professor_so_com_as_falas_dele(mundo):
    m = mundo
    _transcricoes(m)
    with _como(m, "a"):
        r = ferramentas.executar("preparar_planejamento", {"turma_ids": [m["t1"]], "tema": "Frações"})
    assert _trechos(r) == ["fala do A"]


def test_planejamento_do_admin_le_as_falas_da_turma(mundo):
    """Decisao do usuario (03/10/2026): o admin ve a transcricao de qualquer aula."""
    m = mundo
    _transcricoes(m)
    with _como(m, "admin"):
        r = ferramentas.executar("preparar_planejamento", {"turma_ids": [m["t1"]], "tema": "Frações"})
    # AULAS_DE_TRANSCRICAO = 2: as duas mais recentes da turma, de qualquer dono.
    assert _trechos(r) == ["fala do B", "fala sem dono"]


def test_planejamento_em_turma_alheia_e_recusado(mundo):
    m = mundo
    t9 = _segunda_turma()
    with _como(m, "a"):
        r = ferramentas.executar("preparar_planejamento", {"turma_ids": [t9], "tema": "Frações"})
        salvo = ferramentas.executar(
            "salvar_planos_de_aula", {"planos": [{"turma_id": t9, "tema": "x", "campos": {}}]}
        )
    assert r["ok"] is False
    assert salvo["ok"] is False


def test_lista_criada_pelo_cup_ai_tem_dono(mundo):
    from cupcam.questoes import repositorio

    m = mundo
    ids = [
        repositorio.gravar_questao({
            "vestibular": "enem", "ano": 2019, "numero": n, "area": "matematica",
            "materia": "Matemática", "enunciado": f"Questão {n}",
            "alternativas": [{"letra": l, "texto": l, "imagem_id": None} for l in "ABCD"],
            "gabarito": "C", "fonte_dataset": "enem.dev", "imagem_ids": [],
        })
        for n in (1, 2)
    ]
    with _como(m, "a"):
        r = ferramentas.executar("montar_lista_de_exercicios", {"titulo": "L", "questao_ids": ids})
    with banco.get_connection() as conn:
        dono = conn.execute("SELECT professor_id FROM listas_exercicios").fetchone()[0]
    assert r["ok"] is True and dono == m["a"]


# --- Rota de perguntar: o escopo chega ate' as ferramentas -------------------


def _conversa(m, quem):
    return m["c"].post("/ia/conversas", headers=m[f"h_{quem}"], json={"primeira_pergunta": "oi"}).json()["id"]


def test_perguntar_abre_o_escopo_pras_ferramentas(mundo, monkeypatch):
    import cupcam.web.api as api

    m = mundo
    vistas = {}

    def responder_falso(**_kwargs):
        vistas["nomes"] = {d["name"] for d in ferramentas.declaracoes()}
        return {"resposta": "ok", "acoes": []}

    monkeypatch.setattr(api.chat_ia, "chave_configurada", lambda: True)
    monkeypatch.setattr(api.chat_ia, "responder_na_conversa", responder_falso)
    cid = _conversa(m, "coord")
    resposta = m["c"].post(f"/ia/conversas/{cid}/perguntar", headers=m["h_coord"], data={"pergunta": "oi"})
    assert resposta.status_code == 200, resposta.text
    assert "consultar_historico" not in vistas["nomes"]
    assert "criar_turma" in vistas["nomes"]


def test_perguntar_com_transcricao_de_outro_professor_e_recusado(mundo, monkeypatch):
    import cupcam.web.api as api

    m = mundo
    _transcricoes(m)
    chamou = []
    monkeypatch.setattr(api.chat_ia, "chave_configurada", lambda: True)
    monkeypatch.setattr(api.chat_ia, "responder_na_conversa", lambda **k: chamou.append(k) or {"resposta": "", "acoes": []})
    cid = _conversa(m, "a")
    resposta = m["c"].post(
        f"/ia/conversas/{cid}/perguntar", headers=m["h_a"], data={"pergunta": "resuma", "sessao_ids": str(m["s_b"])}
    )
    assert resposta.status_code == 404
    assert chamou == []


def test_cup_ai_nao_cria_plano_apontando_pra_aula_de_outro_professor(mundo):
    m = mundo
    campos = {
        "objetivos": ["Explicar"],
        "metodologia": [{"etapa": "A", "minutos": 10, "descricao": "d"}],
        "recomendacoes": [{"texto": "Retome", "base": "onde_parou"}],
    }
    with _como(m, "a"):
        r = ferramentas.executar(
            "salvar_planos_de_aula",
            {"planos": [{"turma_id": m["t1"], "tema": "x", "campos": campos, "aula_id": m["aula_b"], "data": "2026-09-29"}]},
        )
    assert r["ok"] is False
    with banco.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM planos_de_aula").fetchone()[0] == 0
