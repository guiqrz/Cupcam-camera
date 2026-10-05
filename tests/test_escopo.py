"""Quem ve o que (subprojetos B+C, 03/10/2026): cupcam/gestao/escopo.py."""

import pytest

from cupcam.gestao import escopo as esc
from cupcam.gestao import usuarios
from cupcam.persistencia import banco


@pytest.fixture
def cenario(banco_temporario):
    banco.inicializar_banco()
    admin = usuarios.criar_usuario("adm@x.com", "senha1", "admin")
    coord = usuarios.criar_usuario("coo@x.com", "senha1", "coordenacao")
    prof_a = usuarios.criar_usuario("a@x.com", "senha1", "professor")
    prof_b = usuarios.criar_usuario("b@x.com", "senha1", "professor")
    with banco.get_connection() as conn:
        t1 = conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('1A','s1')").lastrowid
        t2 = conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('2B','s2')").lastrowid
        aula_a = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim, professor_id) "
            "VALUES (?, 1, '07:00', '08:00', ?)",
            (t1, prof_a),
        ).lastrowid
        aula_sem = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) "
            "VALUES (?, 2, '07:00', '08:00')",
            (t2,),
        ).lastrowid
        s_a = conn.execute(
            "INSERT INTO sessoes (turma_id, aula_id, iniciada_em) VALUES (?, ?, '2026-10-01T07:00:00')",
            (t1, aula_a),
        ).lastrowid
        s_b = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, professor_id) VALUES (?, '2026-10-01T09:00:00', ?)",
            (t1, prof_b),
        ).lastrowid
        s_auto = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em) VALUES (?, '2026-10-01T10:00:00')", (t2,)
        ).lastrowid
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES ('r1','Ana',?)", (t1,))
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES ('r2','Bia',?)", (t2,))
    E = esc.Escopo
    return dict(
        admin=E(admin, "admin"), coord=E(coord, "coordenacao"),
        a=E(prof_a, "professor"), b=E(prof_b, "professor"),
        t1=t1, t2=t2, aula_a=aula_a, aula_sem=aula_sem, s_a=s_a, s_b=s_b, s_auto=s_auto,
    )


def test_sessao_dono_pela_aula_pela_coluna_e_sem_dono(cenario):
    c = cenario
    assert esc.pode_ver_sessao(c["a"], c["s_a"])  # dono herdado da aula
    assert not esc.pode_ver_sessao(c["b"], c["s_a"])
    assert esc.pode_ver_sessao(c["b"], c["s_b"])  # dono pela coluna
    assert not esc.pode_ver_sessao(c["a"], c["s_auto"])  # sem dono: so' admin
    assert esc.pode_ver_sessao(c["admin"], c["s_auto"])
    assert esc.pode_ver_sessao(c["admin"], c["s_b"])
    assert not esc.pode_ver_sessao(c["coord"], c["s_a"])  # coordenacao nunca
    assert not esc.pode_ver_sessao(c["admin"], 9999)


def test_transcricao_admin_ve_todas_coordenacao_nenhuma(cenario):
    """Decisao do usuario (03/10/2026): o admin ve a transcricao de qualquer aula."""
    c = cenario
    assert esc.pode_ver_transcricao(c["admin"], c["s_auto"])
    assert esc.pode_ver_transcricao(c["admin"], c["s_b"])
    assert not esc.pode_ver_transcricao(c["admin"], 9999)
    assert esc.pode_ver_transcricao(c["b"], c["s_b"])
    assert not esc.pode_ver_transcricao(c["a"], c["s_b"])
    assert not esc.pode_ver_transcricao(c["coord"], c["s_auto"])


def test_turma_e_aluno_visiveis_pro_professor_so_onde_da_aula(cenario):
    c = cenario
    assert esc.pode_ver_turma(c["a"], c["t1"])
    assert not esc.pode_ver_turma(c["a"], c["t2"])
    assert esc.pode_ver_turma(c["coord"], c["t2"])
    assert esc.pode_ver_turma(c["admin"], c["t2"])
    assert not esc.pode_ver_turma(c["admin"], 9999)
    assert esc.pode_ver_aluno(c["a"], "r1")
    assert not esc.pode_ver_aluno(c["a"], "r2")
    assert esc.pode_ver_aluno(c["coord"], "r2")
    assert not esc.pode_ver_aluno(c["admin"], "inexistente")


def test_aula_ver_e_editar(cenario):
    c = cenario
    assert esc.pode_ver_aula(c["a"], c["aula_a"])
    assert esc.pode_editar_aula(c["a"], c["aula_a"])
    assert not esc.pode_ver_aula(c["b"], c["aula_a"])
    assert not esc.pode_ver_aula(c["a"], c["aula_sem"])
    assert esc.pode_editar_aula(c["coord"], c["aula_sem"])
    assert esc.pode_editar_aula(c["admin"], c["aula_a"])
    assert not esc.pode_ver_aula(c["admin"], 9999)


def test_turmas_do_professor(cenario):
    c = cenario
    assert esc.turmas_do_professor(c["a"].usuario_id) == [c["t1"]]
    assert esc.turmas_do_professor(c["b"].usuario_id) == []


def test_filtro_do_criador(cenario):
    c = cenario
    assert esc.filtro_do_criador(c["a"]) == ("professor_id = ?", (c["a"].usuario_id,))
    assert esc.filtro_do_criador(c["coord"]) == ("professor_id = ?", (c["coord"].usuario_id,))
    assert esc.filtro_do_criador(c["admin"], "e.professor_id") == (
        "(e.professor_id = ? OR e.professor_id IS NULL)",
        (c["admin"].usuario_id,),
    )


def test_professor_filtrado(cenario):
    c = cenario
    assert c["a"].professor_filtrado == c["a"].usuario_id
    assert c["admin"].professor_filtrado is None


def test_contexto(cenario):
    assert esc.escopo_atual() is None
    with esc.usando(cenario["a"]):
        assert esc.escopo_atual() == cenario["a"]
    assert esc.escopo_atual() is None
