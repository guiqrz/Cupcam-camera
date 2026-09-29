"""Testes das 3 ferramentas do Cup AI pra lista de exercicios (Task 7, 27/09/2026).

Mesma trava do material pro aluno (ver cupcam/ia/ferramentas/material.py):
listar_assuntos e buscar_questoes NUNCA chamam IA, so' leem o banco de
questoes (cupcam/questoes/repositorio.py). montar_lista_de_exercicios so'
aceita id que buscar_questoes devolveu -- nunca escreve questao nova.
"""

import cupcam.ia.ferramentas as ferramentas
import cupcam.persistencia.banco as banco
from cupcam.questoes import listas, repositorio

# Chaves que QUALQUER saida destas 3 ferramentas pode ter. Nenhum dado de
# aluno (RA, nome, presenca, engajamento) pode aparecer aqui -- e' a trava
# mais dura do projeto (CLAUDE.md, secao Privacidade).
_CHAVES_PERMITIDAS = {
    "ok", "candidatas", "assuntos_sem_questao", "aviso", "lista_id", "titulo",
    "questoes", "numero", "id", "fonte", "materia", "assuntos", "trecho",
    "tem_imagem", "erro", "materias_validas",
}


def _questao(numero, ano=2019, vestibular="enem", enunciado="Texto da questão"):
    return {
        "vestibular": vestibular, "ano": ano, "numero": numero, "area": "matematica",
        "materia": None, "enunciado": enunciado,
        "alternativas": [{"letra": l, "texto": f"alt {l}", "imagem_id": None} for l in "ABCD"],
        "gabarito": "C", "fonte_dataset": "enem.dev", "imagem_ids": [],
    }


def _questao_etiquetada(numero, materia, assuntos, **kw):
    qid = repositorio.gravar_questao(_questao(numero, **kw))
    repositorio.gravar_etiquetas(qid, materia, assuntos)
    return qid


def _checar_chaves(dado):
    """Confere recursivamente que todo dict do resultado so' usa chaves permitidas."""
    if isinstance(dado, dict):
        extras = set(dado) - _CHAVES_PERMITIDAS
        assert not extras, f"chave nao permitida: {extras}"
        for valor in dado.values():
            _checar_chaves(valor)
    elif isinstance(dado, list):
        for item in dado:
            _checar_chaves(item)


# --- 1. buscar_questoes com banco vazio --------------------------------------

def test_buscar_questoes_com_banco_vazio_devolve_aviso(banco_temporario):
    resultado = ferramentas.executar(
        "buscar_questoes", {"assuntos": ["Probabilidade"]}
    )

    assert resultado["ok"] is True
    assert resultado["candidatas"] == []
    assert resultado["assuntos_sem_questao"] == ["Probabilidade"]
    assert resultado["aviso"] == "o banco de questões ainda não foi carregado."


# --- 2. com questoes etiquetadas ---------------------------------------------

def test_buscar_questoes_devolve_candidatas_e_assuntos_sem_questao(banco_temporario):
    a = _questao_etiquetada(1, "Matemática", ["Probabilidade"])
    b = _questao_etiquetada(2, "Matemática", ["Probabilidade", "Estatística"])
    _questao_etiquetada(3, "Matemática", ["Geometria plana"])

    resultado = ferramentas.executar(
        "buscar_questoes",
        {"assuntos": ["Probabilidade", "Logaritmo"], "materia": "Matemática"},
    )

    assert resultado["ok"] is True
    ids = {c["id"] for c in resultado["candidatas"]}
    assert ids == {a, b}
    assert resultado["assuntos_sem_questao"] == ["Logaritmo"]
    assert "aviso" not in resultado
    for candidata in resultado["candidatas"]:
        assert set(candidata) == {"id", "fonte", "materia", "assuntos", "trecho", "tem_imagem"}


# --- 3. quantidade acima do teto ---------------------------------------------

def test_buscar_questoes_quantidade_acima_do_teto_avisa_e_corta(banco_temporario):
    _questao_etiquetada(1, "Matemática", ["Probabilidade"])

    resultado = ferramentas.executar(
        "buscar_questoes", {"assuntos": ["Probabilidade"], "quantidade": 50}
    )

    assert resultado["ok"] is True
    assert resultado["aviso"] == "o máximo é 30 questões por lista; busquei 30."


# --- 4. montar recusa id inexistente e id repetido ---------------------------

def _total_de_listas():
    with banco.get_connection() as conn:
        return conn.execute("SELECT COUNT(*) AS n FROM listas_exercicios").fetchone()["n"]


def test_montar_com_id_inexistente_nao_grava(banco_temporario):
    resultado = ferramentas.executar(
        "montar_lista_de_exercicios",
        {"titulo": "Revisão", "questao_ids": [99999]},
    )

    assert resultado["ok"] is False
    assert "erro" in resultado
    assert _total_de_listas() == 0


def test_montar_com_id_repetido_nao_grava(banco_temporario):
    a = _questao_etiquetada(1, "Matemática", ["Probabilidade"])

    resultado = ferramentas.executar(
        "montar_lista_de_exercicios",
        {"titulo": "Revisão", "questao_ids": [a, a]},
    )

    assert resultado["ok"] is False
    assert "erro" in resultado
    assert _total_de_listas() == 0


# --- 5. montar valido ---------------------------------------------------------

def test_montar_valido_e_buscar_lista_devolvem_numeros_na_ordem(banco_temporario):
    a = _questao_etiquetada(1, "Matemática", ["Probabilidade"])
    b = _questao_etiquetada(2, "Matemática", ["Estatística"])

    resultado = ferramentas.executar(
        "montar_lista_de_exercicios",
        {"titulo": "Revisão de prova", "questao_ids": [b, a]},
    )

    assert resultado["ok"] is True
    assert resultado["titulo"] == "Revisão de prova"
    lista_id = resultado["lista_id"]

    lista = listas.buscar_lista(lista_id)
    assert lista["id"] == lista_id
    assert lista["titulo"] == "Revisão de prova"
    assert lista["conversa_id"] is None
    assert [(q["numero"], q["id"]) for q in lista["questoes"]] == [(1, b), (2, a)]


# --- 6. atualizar_questoes aceita lista vazia --------------------------------

def test_atualizar_questoes_aceita_lista_vazia(banco_temporario):
    a = _questao_etiquetada(1, "Matemática", ["Probabilidade"])
    lista_id = listas.criar_lista("Minha lista", [a])

    resultado = listas.atualizar_questoes(lista_id, [])

    assert resultado["questoes"] == []
    assert listas.buscar_lista(lista_id)["questoes"] == []


# --- 7. vincular_a_conversa ---------------------------------------------------

def test_vincular_a_conversa(banco_temporario):
    a = _questao_etiquetada(1, "Matemática", ["Probabilidade"])
    lista_id = listas.criar_lista("Minha lista", [a])

    assert listas.buscar_lista(lista_id)["conversa_id"] is None

    listas.vincular_a_conversa(lista_id, 42)

    assert listas.buscar_lista(lista_id)["conversa_id"] == 42


# --- 8. toda ferramenta declarada tem executor e vice-versa ------------------
# (ver tests/test_ferramentas.py::test_declaracoes_cobrem_as_ferramentas_executaveis
# -- ja' cobre as 3 ferramentas novas por iterar sobre EXECUTORES/declaracoes())


# --- 9. nenhum campo de aluno em nenhuma saida --------------------------------

def test_nenhuma_saida_tem_campo_de_aluno(banco_temporario):
    a = _questao_etiquetada(1, "Matemática", ["Probabilidade"])

    _checar_chaves(ferramentas.executar("listar_assuntos", {"materia": "Matemática"}))
    _checar_chaves(ferramentas.executar("listar_assuntos", {"materia": "Astrologia"}))
    _checar_chaves(ferramentas.executar("buscar_questoes", {"assuntos": ["Probabilidade"]}))
    _checar_chaves(ferramentas.executar("buscar_questoes", {}))
    _checar_chaves(
        ferramentas.executar(
            "montar_lista_de_exercicios", {"titulo": "X", "questao_ids": [a]}
        )
    )
    _checar_chaves(
        ferramentas.executar(
            "montar_lista_de_exercicios", {"titulo": "X", "questao_ids": [99999]}
        )
    )
