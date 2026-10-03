"""Cada dado tem dono (subprojetos B+C, 03/10/2026). Fixture `mundo` no conftest."""

import pytest

from cupcam.persistencia import banco

CHAVE = {"X-API-Key": "chave-de-teste"}

# --- Sessoes: Chamada, Relatorio, transcricao -------------------------------

ROTAS_DE_SESSAO_GET = [
    "relatorio", "chamada", "chamada/tempo", "tempo", "lousas", "transcricao",
    "conteudo", "diario", "audio",
]


@pytest.mark.parametrize("sufixo", ROTAS_DE_SESSAO_GET)
def test_professor_nao_abre_sessao_de_outro(mundo, sufixo):
    m = mundo
    assert m["c"].get(f"/sessoes/{m['s_b']}/{sufixo}", headers=m["h_a"]).status_code == 404
    assert m["c"].get(f"/sessoes/{m['s_a']}/{sufixo}", headers=m["h_a"]).status_code not in (401, 403)


@pytest.mark.parametrize("sufixo", ROTAS_DE_SESSAO_GET)
def test_coordenacao_nao_entra_em_sessao(mundo, sufixo):
    m = mundo
    assert m["c"].get(f"/sessoes/{m['s_a']}/{sufixo}", headers=m["h_coord"]).status_code == 403


def test_escritas_da_sessao_de_outro_sao_404(mundo):
    m = mundo
    c, h = m["c"], m["h_a"]
    s = m["s_b"]
    assert c.post(f"/sessoes/{s}/chamada/r1/confirmar", headers=h, json={"presente": True}).status_code == 404
    assert c.put(f"/sessoes/{s}/conteudo", headers=h, json={"topicos": ["x"]}).status_code == 404
    assert c.post(f"/sessoes/{s}/conteudo/gerar", headers=h).status_code == 404
    assert c.post(f"/sessoes/{s}/chat", headers=h, json={"pergunta": "oi"}).status_code == 404
    assert c.post(f"/sessoes/{s}/transcricao/reprocessar", headers=h).status_code == 404
    assert c.delete(f"/sessoes/{s}/audio", headers=h).status_code == 404
    assert c.post(f"/sessoes/{s}/resumo-aluno", headers=h, json={"formato": "resumo"}).status_code == 404


def test_sem_sessao_e_401(mundo):
    resposta = mundo["c"].get(f"/sessoes/{mundo['s_a']}/relatorio", headers=CHAVE)
    assert resposta.status_code == 401
    assert resposta.json()["detail"] == "sessao invalida ou expirada."


def test_sessao_do_modo_automatico_so_admin(mundo):
    m = mundo
    assert m["c"].get(f"/sessoes/{m['s_auto']}/relatorio", headers=m["h_admin"]).status_code == 200
    assert m["c"].get(f"/sessoes/{m['s_auto']}/relatorio", headers=m["h_a"]).status_code == 404


def test_admin_ve_relatorio_mas_nao_transcricao_de_outro_professor(mundo):
    m = mundo
    c = m["c"]
    assert c.get(f"/sessoes/{m['s_b']}/relatorio", headers=m["h_admin"]).status_code == 200
    barrada = c.get(f"/sessoes/{m['s_b']}/transcricao", headers=m["h_admin"])
    assert barrada.json()["detail"] == f"sessao {m['s_b']} nao encontrada"
    assert c.get(f"/sessoes/{m['s_b']}/audio", headers=m["h_admin"]).json()["detail"] == (
        f"sessao {m['s_b']} nao encontrada"
    )
    # Sessao sem dono passa pela guarda; o 404 que sobra e' o da propria rota.
    liberada = c.get(f"/sessoes/{m['s_auto']}/transcricao", headers=m["h_admin"])
    assert liberada.json()["detail"] == f"sessao {m['s_auto']} nao tem transcricao"


def test_sessao_de_outro_responde_igual_a_inexistente(mundo):
    """404 com o mesmo texto: nao confirmar que o id existe."""
    m = mundo
    alheia = m["c"].get(f"/sessoes/{m['s_b']}/relatorio", headers=m["h_a"]).json()["detail"]
    assert alheia == f"sessao {m['s_b']} nao encontrada"


# --- Inicio, Minhas aulas, turmas -------------------------------------------


def _ids_da_semana(resposta):
    return sorted(a["id"] for dia in resposta.json() for a in dia["aulas"])


def test_turmas_do_professor_e_todas(mundo):
    m = mundo
    with banco.get_connection() as conn:
        conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('9Z','s9')")

    def nomes(resposta):
        return sorted(t["nome"] for t in resposta.json())

    assert nomes(m["c"].get("/turmas", headers=m["h_a"])) == ["1A"]
    assert nomes(m["c"].get("/turmas?todas=1", headers=m["h_a"])) == ["1A", "9Z"]
    assert nomes(m["c"].get("/turmas", headers=m["h_admin"])) == ["1A", "9Z"]
    assert nomes(m["c"].get("/turmas", headers=m["h_coord"])) == ["1A", "9Z"]


def test_semana_do_professor_so_as_aulas_dele(mundo):
    m = mundo
    assert _ids_da_semana(m["c"].get("/visao-geral/semana", headers=m["h_a"])) == [m["aula_a"]]
    assert _ids_da_semana(m["c"].get("/visao-geral/semana", headers=m["h_admin"])) == sorted(
        [m["aula_a"], m["aula_b"]]
    )
    assert _ids_da_semana(m["c"].get(f"/turmas/{m['t1']}/semana", headers=m["h_b"])) == [m["aula_b"]]


def test_mes_do_professor_so_as_aulas_dele(mundo):
    m = mundo
    corpo = m["c"].get("/visao-geral/mes", headers=m["h_a"]).json()
    ids = {a["id"] for semana in corpo["semanas"] for dia in semana["dias"] for a in dia["aulas"]}
    assert ids == {m["aula_a"]}


def test_numeros_do_professor(mundo):
    m = mundo
    numeros = m["c"].get("/visao-geral/numeros", headers=m["h_a"]).json()
    assert numeros["total_aulas"] == 1  # so' a sessao da aula dele
    assert numeros["total_turmas"] == 1
    admin = m["c"].get("/visao-geral/numeros", headers=m["h_admin"]).json()
    assert admin["total_aulas"] == 3


def test_aulas_da_turma_so_sessoes_dele(mundo):
    m = mundo
    corpo = m["c"].get(f"/turmas/{m['t1']}/aulas", headers=m["h_a"]).json()
    assert [a["sessao_id"] for a in corpo["aulas"]] == [m["s_a"]]
    admin = m["c"].get(f"/turmas/{m['t1']}/aulas", headers=m["h_admin"]).json()
    assert sorted(a["sessao_id"] for a in admin["aulas"]) == sorted([m["s_a"], m["s_b"], m["s_auto"]])


def test_estatisticas_da_turma_so_sessoes_dele(mundo):
    m = mundo
    corpo = m["c"].get(f"/turmas/{m['t1']}/estatisticas", headers=m["h_b"]).json()
    assert corpo["aulas_monitoradas"] == 1
    admin = m["c"].get(f"/turmas/{m['t1']}/estatisticas", headers=m["h_admin"]).json()
    assert admin["aulas_monitoradas"] == 3


def test_professor_sem_aula_na_turma_recebe_404(mundo):
    m = mundo
    with banco.get_connection() as conn:
        t9 = conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('9Z','s9')").lastrowid
    for sufixo in ("semana", "aulas", "estatisticas", "tempo", "continuidade"):
        resposta = m["c"].get(f"/turmas/{t9}/{sufixo}", headers=m["h_a"])
        assert resposta.status_code == 404, sufixo
        assert resposta.json()["detail"] == f"turma {t9} nao encontrada"


def test_coordenacao_nao_ve_inicio_nem_turma_de_professor(mundo):
    m = mundo
    rotas = [
        "/visao-geral", "/visao-geral/numeros", "/visao-geral/semana", "/visao-geral/mes",
        "/semana", f"/turmas/{m['t1']}/aulas", f"/turmas/{m['t1']}/estatisticas",
    ]
    for rota in rotas:
        assert m["c"].get(rota, headers=m["h_coord"]).status_code == 403, rota
