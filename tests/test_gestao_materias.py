import pytest

import cupcam.gestao.materias as materias
from cupcam.persistencia.banco import get_connection


def test_cadastrar_materia_devolve_id(banco_temporario):
    id_materia = materias.cadastrar_materia("Biologia")
    assert isinstance(id_materia, int)
    with get_connection() as conn:
        linha = conn.execute("SELECT nome FROM materias WHERE id = ?", (id_materia,)).fetchone()
    assert linha["nome"] == "Biologia"


def test_cadastrar_materia_nome_vazio_e_erro(banco_temporario):
    with pytest.raises(ValueError):
        materias.cadastrar_materia("   ")


def test_cadastrar_materia_duplicada_e_erro(banco_temporario):
    materias.cadastrar_materia("Biologia")
    with pytest.raises(ValueError):
        materias.cadastrar_materia("Biologia")


def test_cadastrar_materia_duplicada_e_erro_case_insensitive(banco_temporario):
    materias.cadastrar_materia("Biologia")
    with pytest.raises(ValueError):
        materias.cadastrar_materia("biologia")


def test_cadastrar_materia_duplicada_e_erro_com_acento(banco_temporario):
    # "QUIMICA" -> "quimica" dobra so' com LOWER() do SQL (ASCII), mas o Q
    # maiusculo acentuado (Í) so' vira minusculo (í) corretamente com
    # .casefold() do Python — este caso testa exatamente essa lacuna.
    materias.cadastrar_materia("QUÍMICA")
    with pytest.raises(ValueError):
        materias.cadastrar_materia("química")


def test_editar_materia(banco_temporario):
    id_materia = materias.cadastrar_materia("Biolgia")
    materias.editar_materia(id_materia, "Biologia")
    with get_connection() as conn:
        assert conn.execute("SELECT nome FROM materias WHERE id = ?", (id_materia,)).fetchone()["nome"] == "Biologia"


def test_editar_materia_inexistente_e_erro(banco_temporario):
    with pytest.raises(ValueError):
        materias.editar_materia(999, "Fantasma")


def test_editar_materia_para_nome_de_outra_materia_e_erro(banco_temporario):
    materias.cadastrar_materia("Biologia")
    id_quimica = materias.cadastrar_materia("Quimica")
    with pytest.raises(ValueError):
        materias.editar_materia(id_quimica, "Biologia")


def test_editar_materia_para_o_proprio_nome_atual_funciona(banco_temporario):
    id_materia = materias.cadastrar_materia("Biologia")
    nome = materias.editar_materia(id_materia, "Biologia")
    assert nome == "Biologia"


def test_editar_materia_para_nome_de_outra_materia_e_erro_com_acento(banco_temporario):
    materias.cadastrar_materia("QUÍMICA")
    id_historia = materias.cadastrar_materia("Historia")
    with pytest.raises(ValueError):
        materias.editar_materia(id_historia, "química")


def test_deletar_materia(banco_temporario):
    id_materia = materias.cadastrar_materia("Historia")
    nome = materias.deletar_materia(id_materia)
    assert nome == "Historia"
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM materias").fetchone()["n"] == 0


def test_deletar_materia_em_uso_e_bloqueada(banco_temporario):
    id_materia = materias.cadastrar_materia("Quimica")
    with get_connection() as conn:
        conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('32TB', 'sala_32A')")
        conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim, materia_id) "
            "VALUES (1, 3, '09:00', '09:45', ?)",
            (id_materia,),
        )
    with pytest.raises(materias.MateriaEmUso):
        materias.deletar_materia(id_materia)
