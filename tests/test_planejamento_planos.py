"""Persistencia dos planos de aula (29/09/2026)."""

import pytest

import cupcam.gestao.turmas as gestao_turmas
import cupcam.persistencia.banco as banco
from cupcam.persistencia.sincronizacao.tabelas import TABELAS_SO_DA_NUVEM
from cupcam.planejamento import campos, planos

_CAMPOS = {"objetivos": ["Explicar"], "metodologia": [{"etapa": "A", "minutos": 10, "descricao": "d"}]}


@pytest.fixture
def turma_com_terca(banco_temporario):
    turma_id = gestao_turmas.cadastrar_turma("1A", "sala_1A")
    with banco.get_connection() as conn:
        aula_id = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) VALUES (?, 2, '08:00', '09:40')",
            (turma_id,),
        ).lastrowid
    return turma_id, aula_id


def test_cria_e_busca_com_data_que_e_dia_da_aula(turma_com_terca):
    turma_id, aula_id = turma_com_terca
    criado = planos.criar_plano(turma_id, "Fotossíntese", _CAMPOS, aula_id=aula_id, data="2026-10-06")
    assert criado["aula_id"] == aula_id and criado["data"] == "2026-10-06"
    assert criado["avisos"] == []
    lido = planos.buscar_plano(criado["id"])
    assert lido["turma"] == "1A"
    assert lido["tema"] == "Fotossíntese"
    assert lido["campos"]["objetivos"] == ["Explicar"]


def test_data_que_nao_e_dia_da_aula_salva_sem_data_e_avisa(turma_com_terca):
    turma_id, aula_id = turma_com_terca
    criado = planos.criar_plano(turma_id, "X", _CAMPOS, aula_id=aula_id, data="2026-10-08")  # quinta
    assert criado["aula_id"] is None and criado["data"] is None
    assert any("não é dia de aula" in a for a in criado["avisos"])


def test_aula_de_outra_turma_salva_sem_data(turma_com_terca, banco_temporario):
    turma_id, aula_id = turma_com_terca
    outra = gestao_turmas.cadastrar_turma("1B", "sala_1B")
    criado = planos.criar_plano(outra, "X", _CAMPOS, aula_id=aula_id, data="2026-10-06")
    assert criado["aula_id"] is None and criado["avisos"]


def test_data_malformada_salva_sem_data(turma_com_terca):
    turma_id, aula_id = turma_com_terca
    criado = planos.criar_plano(turma_id, "X", _CAMPOS, aula_id=aula_id, data="6/10")
    assert criado["data"] is None and criado["avisos"]


def test_turma_inexistente_levanta(banco_temporario):
    with pytest.raises(planos.TurmaInexistenteError):
        planos.criar_plano(999, "X", _CAMPOS)


def test_campos_invalidos_levantam_e_nao_gravam(turma_com_terca):
    turma_id, _ = turma_com_terca
    with pytest.raises(campos.CamposInvalidosError):
        planos.criar_plano(turma_id, "X", {"conteudos": ["x"]})
    with banco.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM planos_de_aula").fetchone()[0] == 0


def test_tema_vazio_vira_padrao_e_longo_e_cortado(turma_com_terca):
    turma_id, _ = turma_com_terca
    assert planos.buscar_plano(planos.criar_plano(turma_id, "  ", _CAMPOS)["id"])["tema"] == "Plano de aula"
    assert len(planos.buscar_plano(planos.criar_plano(turma_id, "t" * 500, _CAMPOS)["id"])["tema"]) == 120


def test_vincular_a_conversa(turma_com_terca):
    turma_id, _ = turma_com_terca
    ids = [planos.criar_plano(turma_id, "X", _CAMPOS)["id"] for _ in range(2)]
    planos.vincular_a_conversa(ids, 55)
    assert all(planos.buscar_plano(i)["conversa_id"] == 55 for i in ids)


def test_buscar_inexistente_devolve_none(banco_temporario):
    assert planos.buscar_plano(123) is None


def test_tabela_so_da_nuvem():
    assert "planos_de_aula" in TABELAS_SO_DA_NUVEM


def test_migracao_e_a_ultima_e_idempotente_em_banco_antigo(banco_temporario):
    assert banco._MIGRACOES[24] is banco._migrar_planos_de_aula
    with banco.get_connection() as conn:
        conn.execute("DROP TABLE planos_de_aula")
        # Recria a mensagem sem a coluna, como num banco de antes de 29/09/2026
        # (o DROP COLUMN do SQLite se perde com o comentario do SCHEMA).
        conn.execute("DROP TABLE conversa_mensagens")
        conn.execute("CREATE TABLE conversa_mensagens (id INTEGER PRIMARY KEY, texto TEXT)")
        banco._migrar_planos_de_aula(conn)
        banco._migrar_planos_de_aula(conn)
        colunas = {l["name"] for l in conn.execute("PRAGMA table_info(conversa_mensagens)")}
        assert "plano_de_aula_ids" in colunas
        assert conn.execute("SELECT COUNT(*) FROM planos_de_aula").fetchone()[0] == 0


def test_so_a_data_resolve_a_aula_da_grade_naquele_dia(turma_com_terca):
    # Gemini real (01/10/2026), 2 de 2 vezes: mandou a data que
    # preparar_planejamento sugeriu e esqueceu o aula_id. O plano saia sem data
    # e o botao da agenda ficava desativado com a resposta dizendo a data.
    turma_id, aula_id = turma_com_terca
    criado = planos.criar_plano(turma_id, "X", _CAMPOS, data="2026-10-06")
    assert criado["aula_id"] == aula_id and criado["data"] == "2026-10-06"
    assert criado["avisos"] == []


def test_so_a_data_em_dia_sem_aula_salva_sem_data(turma_com_terca):
    turma_id, _ = turma_com_terca
    criado = planos.criar_plano(turma_id, "X", _CAMPOS, data="2026-10-08")  # quinta
    assert criado["aula_id"] is None and criado["data"] is None
    assert any("não é dia de aula" in a for a in criado["avisos"])


def test_so_a_data_com_duas_aulas_no_dia_pega_a_primeira(turma_com_terca):
    turma_id, aula_id = turma_com_terca
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) VALUES (?, 2, '10:00', '11:40')",
            (turma_id,),
        )
    assert planos.criar_plano(turma_id, "X", _CAMPOS, data="2026-10-06")["aula_id"] == aula_id
