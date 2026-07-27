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


# --- cor da materia ----------------------------------------------------------


def _cor_gravada(id_materia):
    with get_connection() as conn:
        return conn.execute(
            "SELECT cor FROM materias WHERE id = ?", (id_materia,)
        ).fetchone()["cor"]


def test_cadastrar_materia_sem_cor_grava_null(banco_temporario):
    id_materia = materias.cadastrar_materia("Biologia")
    assert _cor_gravada(id_materia) is None


def test_cadastrar_materia_com_cor(banco_temporario):
    id_materia = materias.cadastrar_materia("Biologia", "verde")
    assert _cor_gravada(id_materia) == "verde"


def test_cadastrar_materia_cor_vazia_vira_null(banco_temporario):
    # O <select> do site manda "" na opcao "Sem cor" — nao pode virar '' no banco.
    id_materia = materias.cadastrar_materia("Biologia", "")
    assert _cor_gravada(id_materia) is None


def test_cadastrar_materia_cor_normaliza_caixa(banco_temporario):
    id_materia = materias.cadastrar_materia("Biologia", "  AZUL  ")
    assert _cor_gravada(id_materia) == "azul"


def test_cadastrar_materia_cor_fora_da_paleta_e_erro(banco_temporario):
    # Cor livre nao entra: o site nao saberia pintar, e abriria porta pra CSS
    # arbitrario numa tela que renderiza esse valor.
    with pytest.raises(ValueError):
        materias.cadastrar_materia("Biologia", "#ff0000")


def test_cadastrar_materia_cor_invalida_nao_cadastra_a_materia(banco_temporario):
    with pytest.raises(ValueError):
        materias.cadastrar_materia("Biologia", "dourado")
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM materias").fetchone()["n"] == 0


def test_editar_materia_define_a_cor(banco_temporario):
    id_materia = materias.cadastrar_materia("Biologia")
    materias.editar_materia(id_materia, "Biologia", "roxo")
    assert _cor_gravada(id_materia) == "roxo"


def test_editar_materia_troca_a_cor(banco_temporario):
    id_materia = materias.cadastrar_materia("Biologia", "azul")
    materias.editar_materia(id_materia, "Biologia", "rosa")
    assert _cor_gravada(id_materia) == "rosa"


def test_editar_materia_sem_cor_limpa_a_cor(banco_temporario):
    # Substituicao TOTAL, igual ao PUT de aula: omitir a cor APAGA a cor. Se
    # este teste passar a falhar, o contrato mudou e o site precisa saber.
    id_materia = materias.cadastrar_materia("Biologia", "azul")
    materias.editar_materia(id_materia, "Biologia")
    assert _cor_gravada(id_materia) is None


def test_editar_materia_cor_invalida_e_erro(banco_temporario):
    id_materia = materias.cadastrar_materia("Biologia", "azul")
    with pytest.raises(ValueError):
        materias.editar_materia(id_materia, "Biologia", "turquesa")
    # A cor anterior sobrevive: a validacao roda antes de qualquer UPDATE.
    assert _cor_gravada(id_materia) == "azul"
