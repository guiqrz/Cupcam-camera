"""Ferramentas do plano de aula no Cup AI (29/09/2026)."""

import cupcam.gestao.turmas as gestao_turmas
import cupcam.persistencia.banco as _banco
from cupcam.ia import ferramentas
from cupcam.planejamento import planos

_CAMPOS = {"objetivos": ["Explicar"], "metodologia": [{"etapa": "A", "minutos": 10, "descricao": "d"}]}


def _turma(nome="1A"):
    return gestao_turmas.cadastrar_turma(nome, f"sala_{nome}")


def test_preparar_devolve_uma_entrada_por_turma_e_erro_da_inexistente(banco):
    a, b = _turma("1A"), _turma("1B")
    r = ferramentas.executar("preparar_planejamento", {"turma_ids": [a, b, 999], "tema": "Fotossíntese"})
    assert r["ok"] is True
    assert [t["turma"] for t in r["turmas"]] == ["1A", "1B"]
    assert r["erros"] == ["turma 999 não existe."]
    assert r["tema"] == "Fotossíntese"


def test_preparar_sem_turma_ou_sem_tema_pede(banco):
    assert ferramentas.executar("preparar_planejamento", {"turma_ids": [], "tema": "X"})["ok"] is False
    assert ferramentas.executar("preparar_planejamento", {"turma_ids": [_turma()], "tema": " "})["ok"] is False


def test_salvar_cria_um_plano_por_turma(banco):
    a, b = _turma("1A"), _turma("1B")
    r = ferramentas.executar("salvar_planos_de_aula", {"planos": [
        {"turma_id": a, "tema": "Foto", "campos": _CAMPOS},
        {"turma_id": b, "tema": "Foto", "campos": _CAMPOS},
    ]})
    assert r["ok"] is True and len(r["plano_ids"]) == 2
    assert planos.buscar_plano(r["plano_ids"][1])["turma"] == "1B"


def test_salvar_um_invalido_nao_derruba_os_outros(banco):
    a = _turma("1A")
    r = ferramentas.executar("salvar_planos_de_aula", {"planos": [
        {"turma_id": a, "tema": "Foto", "campos": _CAMPOS},
        {"turma_id": 999, "tema": "Foto", "campos": _CAMPOS},
        {"turma_id": a, "tema": "Foto", "campos": {"conteudos": ["x"]}},
    ]})
    assert r["ok"] is True and len(r["plano_ids"]) == 1
    assert len(r["erros"]) == 2


def test_salvar_nada_valido_e_ok_false(banco):
    r = ferramentas.executar("salvar_planos_de_aula", {"planos": [{"turma_id": 999, "tema": "X", "campos": _CAMPOS}]})
    assert r["ok"] is False and r["erros"]


def test_salvar_nao_grava_transcricao(banco):
    a = _turma("1A")
    sentinela = "FRASE-SENTINELA-DA-TRANSCRICAO"
    r = ferramentas.executar("salvar_planos_de_aula", {"planos": [{
        "turma_id": a, "tema": "Foto", "campos": _CAMPOS, "transcricao": sentinela,
    }]})
    with _banco.get_connection() as conn:
        linha = conn.execute("SELECT * FROM planos_de_aula WHERE id = ?", (r["plano_ids"][0],)).fetchone()
    assert sentinela not in repr(dict(linha))


def test_declaracoes_existem():
    nomes = {d["name"] for d in ferramentas.declaracoes()}
    assert {"preparar_planejamento", "salvar_planos_de_aula"} <= nomes


def test_salvar_com_ids_de_tipo_errado_nao_derruba_a_resposta(banco):
    # O modelo pode mandar objeto/lista no lugar do id; sem a guarda, o SQLite
    # levantava InterfaceError e a pergunta inteira do professor dava 500.
    a = _turma("1A")
    r = ferramentas.executar("salvar_planos_de_aula", {"planos": [
        {"turma_id": {"id": a}, "tema": "Foto", "campos": _CAMPOS},
        {"turma_id": a, "aula_id": [1], "data": "2026-10-06", "tema": "Foto", "campos": _CAMPOS},
    ]})
    assert r["ok"] is True and len(r["plano_ids"]) == 1
    assert len(r["erros"]) == 1
    assert planos.buscar_plano(r["plano_ids"][0])["aula_id"] is None
