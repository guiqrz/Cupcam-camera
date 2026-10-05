"""Coordenacao: grade com professor e agenda da escola (subprojetos B+C, 03/10/2026).

Fixture `mundo` no conftest.
"""

from cupcam.persistencia import banco


def _dono(aula_id):
    with banco.get_connection() as conn:
        return conn.execute("SELECT professor_id FROM aulas WHERE id = ?", (aula_id,)).fetchone()[0]


def _ids_da_semana(cliente, headers):
    dias = cliente.get("/visao-geral/semana", headers=headers).json()
    return {a["id"] for dia in dias for a in dia["aulas"]}


AULA_NOVA = {"dia_semana": 3, "hora_inicio": "09:00", "hora_fim": "10:00"}


def test_coordenacao_atribui_aula_e_ela_aparece_so_pro_professor(mundo):
    m = mundo
    r = m["c"].post(
        f"/admin/turmas/{m['t1']}/aulas", headers=m["h_coord"], json={**AULA_NOVA, "professor_id": m["a"]}
    )
    assert r.status_code == 201
    nova = r.json()["id"]
    assert _dono(nova) == m["a"]
    assert nova in _ids_da_semana(m["c"], m["h_a"])
    assert nova not in _ids_da_semana(m["c"], m["h_b"])


def test_aula_criada_pela_coordenacao_sem_professor_fica_sem_dono(mundo):
    m = mundo
    r = m["c"].post(f"/admin/turmas/{m['t1']}/aulas", headers=m["h_coord"], json=AULA_NOVA)
    assert _dono(r.json()["id"]) is None


def test_professor_invalido_e_422(mundo):
    m = mundo
    for alvo in (m["coord"], 9999):
        r = m["c"].post(
            f"/admin/turmas/{m['t1']}/aulas", headers=m["h_coord"], json={**AULA_NOVA, "professor_id": alvo}
        )
        assert r.status_code == 422
        assert r.json()["detail"] == "professor invalido."


def test_professor_desativado_e_422(mundo):
    m = mundo
    with banco.get_connection() as conn:
        conn.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (m["b"],))
    r = m["c"].post(
        f"/admin/turmas/{m['t1']}/aulas", headers=m["h_admin"], json={**AULA_NOVA, "professor_id": m["b"]}
    )
    assert r.status_code == 422


def test_professor_cria_aula_e_vira_dono_mesmo_mandando_outro(mundo):
    m = mundo
    r = m["c"].post(
        f"/admin/turmas/{m['t1']}/aulas", headers=m["h_a"], json={**AULA_NOVA, "professor_id": m["b"]}
    )
    assert r.status_code == 201
    assert _dono(r.json()["id"]) == m["a"]


def test_professor_edita_propria_aula_sem_trocar_dono(mundo):
    m = mundo
    r = m["c"].put(
        f"/admin/aulas/{m['aula_a']}",
        headers=m["h_a"],
        json={"dia_semana": 1, "hora_inicio": "07:10", "hora_fim": "08:00", "professor_id": m["b"]},
    )
    assert r.status_code == 200
    assert _dono(m["aula_a"]) == m["a"]


def test_professor_nao_edita_nem_apaga_aula_de_outro(mundo):
    m = mundo
    corpo = {"dia_semana": 2, "hora_inicio": "07:00", "hora_fim": "08:00"}
    assert m["c"].put(f"/admin/aulas/{m['aula_b']}", headers=m["h_a"], json=corpo).status_code == 404
    assert m["c"].delete(f"/admin/aulas/{m['aula_b']}", headers=m["h_a"]).status_code == 404
    assert m["c"].put(f"/admin/aulas/{m['aula_b']}/plano", headers=m["h_a"], json={"texto": "x"}).status_code == 404


def test_coordenacao_troca_o_dono_e_editar_sem_professor_mantem(mundo):
    m = mundo
    horario = {"dia_semana": 1, "hora_inicio": "07:00", "hora_fim": "08:00"}
    r = m["c"].put(f"/admin/aulas/{m['aula_a']}", headers=m["h_coord"], json={**horario, "professor_id": m["b"]})
    assert r.status_code == 200
    assert _dono(m["aula_a"]) == m["b"]
    # PUT sem o campo professor_id nao mexe no dono.
    m["c"].put(f"/admin/aulas/{m['aula_a']}", headers=m["h_coord"], json=horario)
    assert _dono(m["aula_a"]) == m["b"]
    # professor_id null explicito tira o dono.
    m["c"].put(f"/admin/aulas/{m['aula_a']}", headers=m["h_coord"], json={**horario, "professor_id": None})
    assert _dono(m["aula_a"]) is None


def test_coordenacao_nao_mexe_no_conteudo_da_aula(mundo):
    m = mundo
    assert m["c"].put(f"/admin/aulas/{m['aula_a']}/plano", headers=m["h_coord"], json={"texto": "x"}).status_code == 403


def test_professor_nao_entra_na_coordenacao(mundo):
    m = mundo
    c, h = m["c"], m["h_a"]
    assert c.get("/admin/visao", headers=h).status_code == 403
    assert c.get("/admin/panorama", headers=h).status_code == 403
    assert c.get("/coordenacao/agenda", headers=h).status_code == 403
    assert c.get("/coordenacao/professores", headers=h).status_code == 403
    assert c.post("/admin/turmas", headers=h, json={"nome": "X", "sala_id": "s"}).status_code == 403
    assert c.post("/admin/materias", headers=h, json={"nome": "Y"}).status_code == 403
    assert c.delete(f"/admin/turmas/{m['t1']}", headers=h).status_code == 403


def test_grade_da_coordenacao_traz_o_professor(mundo):
    m = mundo
    with banco.get_connection() as conn:
        conn.execute("UPDATE usuarios SET nome = 'Ana' WHERE id = ?", (m["a"],))
    grade = m["c"].get(f"/admin/turmas/{m['t1']}/aulas", headers=m["h_coord"]).json()
    por_id = {a["id"]: a for a in grade}
    assert por_id[m["aula_a"]]["professor_id"] == m["a"]
    assert por_id[m["aula_a"]]["professor"] == "Ana"
    assert por_id[m["aula_b"]]["professor"] == "b@x.com"  # sem nome: cai pro email


def test_grade_vista_pelo_professor_so_as_aulas_dele(mundo):
    m = mundo
    grade = m["c"].get(f"/admin/turmas/{m['t1']}/aulas", headers=m["h_a"]).json()
    assert [a["id"] for a in grade] == [m["aula_a"]]


def test_agenda_da_coordenacao_so_horario_e_filtros(mundo):
    m = mundo
    corpo = m["c"].get("/coordenacao/agenda", headers=m["h_coord"]).json()
    assert {a["id"] for a in corpo["aulas"]} == {m["aula_a"], m["aula_b"]}
    assert set(corpo["aulas"][0]) == {
        "id", "turma_id", "turma", "materia_id", "materia", "cor",
        "professor_id", "professor", "dia_semana", "hora_inicio", "hora_fim",
    }
    so_a = m["c"].get(f"/coordenacao/agenda?professor_id={m['a']}", headers=m["h_coord"]).json()
    assert [a["id"] for a in so_a["aulas"]] == [m["aula_a"]]
    with banco.get_connection() as conn:
        t2 = conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('2B','s2')").lastrowid
    so_t2 = m["c"].get(f"/coordenacao/agenda?turma_id={t2}", headers=m["h_coord"]).json()
    assert so_t2["aulas"] == []


def test_lista_de_professores_so_ativos_professor_ou_admin(mundo):
    m = mundo
    with banco.get_connection() as conn:
        conn.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (m["b"],))
    professores = m["c"].get("/coordenacao/professores", headers=m["h_coord"]).json()
    assert {p["id"] for p in professores} == {m["a"], m["admin"]}
    assert set(professores[0]) == {"id", "nome", "papel"}


def test_professor_nao_cria_aula_em_turma_onde_nao_da_aula(mundo):
    """Criar aula numa turma alheia daria a ele os alunos e as fichas dela.

    Acesso a turma nova so' vem pela coordenacao (achado da revisao de seguranca).
    """
    m = mundo
    with banco.get_connection() as conn:
        t9 = conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('9Z','s9')").lastrowid
    r = m["c"].post(f"/admin/turmas/{t9}/aulas", headers=m["h_a"], json=AULA_NOVA)
    assert r.status_code == 404
    with banco.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM aulas WHERE turma_id = ?", (t9,)).fetchone()[0] == 0
    assert m["c"].get(f"/admin/turmas/{t9}/fichas", headers=m["h_a"]).status_code == 404


def test_grade_da_coordenacao_nao_traz_o_conteudo_do_professor(mundo):
    """Plano e anexo sao preparacao do professor: a coordenacao ve so' o horario."""
    m = mundo
    m["c"].put(f"/admin/aulas/{m['aula_a']}/plano", headers=m["h_a"], json={"texto": "começar pelo experimento"})
    grade = m["c"].get(f"/admin/turmas/{m['t1']}/aulas", headers=m["h_coord"]).json()
    for aula in grade:
        assert not any(campo.startswith(("plano", "anexo", "tem_anexo")) for campo in aula), aula
    # O admin continua vendo tudo (a agenda dele usa esses campos).
    grade_admin = m["c"].get(f"/admin/turmas/{m['t1']}/aulas", headers=m["h_admin"]).json()
    assert "começar pelo experimento" in [a["plano"] for a in grade_admin]
