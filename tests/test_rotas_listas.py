"""Testes da Task 8: lista ligada a' mensagem + rotas /listas.

Cobre 3 frentes: cupcam/ia/conversas.py (adicionar_mensagem/buscar_conversa/
historico_para_prompt com lista_exercicios_id), as rotas GET/PATCH /listas/{id}
em cupcam/web/api.py, e a rota /ia/conversas/{id}/perguntar ligando os dois --
a ULTIMA acao montar_lista_de_exercicios com ok grava o lista_id na mensagem
do assistente e vincula a lista a' conversa.
"""

import pytest
from fastapi.testclient import TestClient

import cupcam.persistencia.banco as banco
import cupcam.web.api as api
from cupcam.ia import conversas
from cupcam.questoes import listas, repositorio

from conftest import headers_de_admin

CHAVE_TESTE = "chave-de-teste"
HEADERS = {"X-API-Key": CHAVE_TESTE}


@pytest.fixture
def cliente(banco_temporario, monkeypatch):
    monkeypatch.setattr(api, "API_KEY", CHAVE_TESTE)
    return TestClient(api.app, headers=headers_de_admin())


def _questao(numero, ano=2019, vestibular="enem"):
    return {
        "vestibular": vestibular, "ano": ano, "numero": numero, "area": "matematica",
        "materia": "Matemática", "enunciado": f"Texto da questão {numero}",
        "alternativas": [{"letra": l, "texto": f"alt {l}", "imagem_id": None} for l in "ABCD"],
        "gabarito": "C", "fonte_dataset": "enem.dev", "imagem_ids": [],
    }


def _criar_3_questoes():
    """3 questoes gravadas no banco, devolve os ids na ordem de criacao."""
    return [repositorio.gravar_questao(_questao(n)) for n in (1, 2, 3)]


def _criar_lista_com_3(titulo="Lista de teste"):
    ids = _criar_3_questoes()
    lista_id = listas.criar_lista(titulo, ids)
    return lista_id, ids


# --- 1. GET /listas/{id} ------------------------------------------------------


def test_get_lista_existente_200(cliente):
    lista_id, ids = _criar_lista_com_3()

    resposta = cliente.get(f"/listas/{lista_id}", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["id"] == lista_id
    assert [q["id"] for q in corpo["questoes"]] == ids


def test_get_lista_inexistente_404(cliente):
    resposta = cliente.get("/listas/9999", headers=HEADERS)
    assert resposta.status_code == 404


# --- 2. PATCH removendo 1 -----------------------------------------------------


def test_patch_removendo_1_cai_de_3_para_2(cliente):
    lista_id, ids = _criar_lista_com_3()
    restantes = ids[:2]

    resposta = cliente.patch(
        f"/listas/{lista_id}", json={"questao_ids": restantes}, headers=HEADERS
    )

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert len(corpo["questoes"]) == 2
    assert [q["id"] for q in corpo["questoes"]] == restantes


# --- 3. PATCH com id novo -> 422 ----------------------------------------------


def test_patch_com_id_novo_da_422(cliente):
    lista_id, ids = _criar_lista_com_3()
    # id que nao esta' na lista (nem existe no banco) -- a rota tem que barrar
    # ANTES de chamar atualizar_questoes, que so' aceita remover/reordenar.
    id_novo = max(ids) + 1000

    resposta = cliente.patch(
        f"/listas/{lista_id}", json={"questao_ids": ids + [id_novo]}, headers=HEADERS
    )

    assert resposta.status_code == 422
    assert "só é possível remover ou reordenar" in resposta.json()["detail"]


# --- 4. PATCH vazio -----------------------------------------------------------


def test_patch_vazio_devolve_questoes_vazia(cliente):
    lista_id, ids = _criar_lista_com_3()

    resposta = cliente.patch(
        f"/listas/{lista_id}", json={"questao_ids": []}, headers=HEADERS
    )

    assert resposta.status_code == 200
    assert resposta.json()["questoes"] == []


def test_patch_lista_inexistente_404(cliente):
    resposta = cliente.patch(
        "/listas/9999", json={"questao_ids": []}, headers=HEADERS
    )
    assert resposta.status_code == 404


# --- 5. adicionar_mensagem + buscar_conversa com lista_exercicios_id --------


def test_adicionar_mensagem_com_lista_e_buscar_conversa_devolve_o_campo(banco_temporario):
    conversa_id = conversas.criar_conversa("monte uma lista")
    lista_id, _ = _criar_lista_com_3()

    conversas.adicionar_mensagem(
        conversa_id, "assistente", "prontinho", lista_exercicios_id=lista_id
    )
    # mensagem sem lista continua funcionando (parametro tem default None).
    conversas.adicionar_mensagem(conversa_id, "professor", "obrigado")

    conversa = conversas.buscar_conversa(conversa_id)
    mensagens = conversa["mensagens"]
    assert mensagens[0]["lista_exercicios_id"] == lista_id
    assert mensagens[1]["lista_exercicios_id"] is None


# --- 6. historico_para_prompt com o bloco da lista ---------------------------


def test_historico_para_prompt_acrescenta_bloco_da_lista_atual(banco_temporario):
    conversa_id = conversas.criar_conversa("monte uma lista")
    lista_id, ids = _criar_lista_com_3()

    conversas.adicionar_mensagem(conversa_id, "professor", "monte uma lista")
    conversas.adicionar_mensagem(
        conversa_id, "assistente", "prontinho", lista_exercicios_id=lista_id
    )

    historico = conversas.historico_para_prompt(conversa_id)
    mensagem_da_ia = next(m for m in historico if m["papel"] == "assistente")

    assert "[Lista de exercícios montada:" in mensagem_da_ia["texto"]
    assert "1) ENEM 2019 · Questão 1 (id" in mensagem_da_ia["texto"]
    assert "3) ENEM 2019 · Questão 3 (id" in mensagem_da_ia["texto"]

    # o bloco reflete o estado ATUAL da lista, nao o de quando foi criada: se o
    # professor tirou uma questao pelo X do cartao, o modelo precisa saber.
    listas.atualizar_questoes(lista_id, ids[:2])
    historico_depois = conversas.historico_para_prompt(conversa_id)
    mensagem_depois = next(m for m in historico_depois if m["papel"] == "assistente")
    assert "3) ENEM 2019 · Questão 3" not in mensagem_depois["texto"]
    assert mensagem_depois["texto"].count("(id") == 2


# --- 7. /ia/conversas/{id}/perguntar liga a lista a' mensagem e a' conversa -


def test_perguntar_grava_lista_id_na_mensagem_e_vincula_a_conversa(cliente, monkeypatch):
    ids = _criar_3_questoes()
    lista_id = listas.criar_lista("Lista montada pelo Cup AI", ids)

    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    monkeypatch.setattr(
        "cupcam.web.api.chat_ia.responder_na_conversa",
        lambda **kwargs: {
            "resposta": "ok",
            "modelo": "x",
            "acoes": [
                {
                    "ferramenta": "montar_lista_de_exercicios",
                    "resultado": {"ok": True, "lista_id": lista_id},
                }
            ],
        },
    )

    criada = cliente.post(
        "/ia/conversas", json={"primeira_pergunta": "monte uma lista"}, headers=HEADERS
    ).json()

    resposta = cliente.post(
        f"/ia/conversas/{criada['id']}/perguntar",
        data={"pergunta": "monte uma lista de 3 questoes de matematica"},
        headers=HEADERS,
    )
    assert resposta.status_code == 200

    conversa = cliente.get(f"/ia/conversas/{criada['id']}", headers=HEADERS).json()
    mensagem_do_assistente = next(
        m for m in conversa["mensagens"] if m["papel"] == "assistente"
    )
    assert mensagem_do_assistente["lista_exercicios_id"] == lista_id

    lista = cliente.get(f"/listas/{lista_id}", headers=HEADERS).json()
    assert lista["conversa_id"] == criada["id"]


def test_historico_usa_uma_conexao_so_com_varias_listas(banco_temporario, monkeypatch):
    """Cada lista na janela custava 2 conexoes a mais no Turso, a cada pergunta."""
    from cupcam.ia import conversas as ia_conversas
    from cupcam.persistencia import banco
    from cupcam.questoes import listas, repositorio

    qid = repositorio.gravar_questao({
        "vestibular": "enem", "ano": 2019, "numero": 1, "area": "matematica",
        "materia": "Matemática", "enunciado": "x",
        "alternativas": [{"letra": l, "texto": l, "imagem_id": None} for l in "ABCDE"],
        "gabarito": "A", "fonte_dataset": "enem.dev", "imagem_ids": [],
    })
    conversa = ia_conversas.criar_conversa("oi")
    for _ in range(3):
        lista = listas.criar_lista("L", [qid])
        ia_conversas.adicionar_mensagem(conversa, "assistente", "ok", lista_exercicios_id=lista)

    aberturas = []
    original = banco._conexao_nova
    monkeypatch.setattr(banco, "_conexao_nova", lambda: aberturas.append(1) or original())

    historico = ia_conversas.historico_para_prompt(conversa)

    assert len(historico) == 3
    assert len(aberturas) == 1
