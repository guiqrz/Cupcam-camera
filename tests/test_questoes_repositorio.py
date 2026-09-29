import pytest

from cupcam.questoes import repositorio


def _questao(numero, ano=2019, vestibular="enem", enunciado="Texto da questão", imagens=()):
    return {
        "vestibular": vestibular, "ano": ano, "numero": numero, "area": "matematica",
        "materia": None, "enunciado": enunciado,
        "alternativas": [{"letra": l, "texto": f"alt {l}", "imagem_id": None} for l in "ABCDE"],
        "gabarito": "C", "fonte_dataset": "enem.dev", "imagem_ids": list(imagens),
    }


def test_gravar_e_idempotente(banco_temporario):
    assert isinstance(repositorio.gravar_questao(_questao(1)), int)
    assert repositorio.gravar_questao(_questao(1)) is None
    assert repositorio.existe_questao("enem", 2019, 1)


def test_imagem_fica_ligada_a_questao(banco_temporario):
    img = repositorio.gravar_imagem(b"\x89PNG...", "image/png")
    qid = repositorio.gravar_questao(_questao(2, enunciado=f"Veja [[imagem:{img}]]", imagens=[img]))
    [q] = repositorio.questoes_por_id([qid])
    assert q["imagem_ids"] == [img]
    assert repositorio.imagem(img) == {"bytes": b"\x89PNG...", "tipo": "image/png"}


def test_sem_etiqueta_fica_fora_da_busca(banco_temporario):
    repositorio.gravar_questao(_questao(3))
    assert repositorio.buscar_candidatas(["Probabilidade"])["candidatas"] == []
    assert repositorio.total_etiquetadas() == 0


def test_busca_por_assunto_materia_ano_vestibular_e_exclusao(banco_temporario):
    a = repositorio.gravar_questao(_questao(10, ano=2015))
    b = repositorio.gravar_questao(_questao(11, ano=2021))
    c = repositorio.gravar_questao(_questao(12, ano=2021, vestibular="fuvest"))
    repositorio.gravar_etiquetas(a, "Matemática", ["Probabilidade"])
    repositorio.gravar_etiquetas(b, "Matemática", ["Probabilidade", "Estatística"])
    repositorio.gravar_etiquetas(c, "Matemática", ["Geometria plana"])

    r = repositorio.buscar_candidatas(["probabilidade", "estatistica"], materia="matematica")
    assert [x["id"] for x in r["candidatas"]] == [b, a]  # mais assuntos em comum primeiro
    assert r["assuntos_sem_questao"] == []
    assert r["candidatas"][0]["fonte"] == "ENEM 2021 · Questão 11"

    assert [x["id"] for x in repositorio.buscar_candidatas(["Probabilidade"], ano_de=2020)["candidatas"]] == [b]
    assert [x["id"] for x in repositorio.buscar_candidatas(["Probabilidade"], excluir_ids=[b])["candidatas"]] == [a]
    assert repositorio.buscar_candidatas(["Geometria plana"], vestibulares=["enem"])["candidatas"] == []


def test_assunto_sem_questao_e_declarado(banco_temporario):
    a = repositorio.gravar_questao(_questao(20))
    repositorio.gravar_etiquetas(a, "Matemática", ["Probabilidade"])
    r = repositorio.buscar_candidatas(["Probabilidade", "Logaritmo"], materia="Matemática")
    assert r["assuntos_sem_questao"] == ["Logaritmo"]


def test_gravar_etiquetas_recusa_nome_fora_da_lista(banco_temporario):
    a = repositorio.gravar_questao(_questao(30))
    with pytest.raises(ValueError):
        repositorio.gravar_etiquetas(a, "Matemática", ["Astrologia"])


def test_apagar_imagens_remove_do_banco(banco_temporario):
    a = repositorio.gravar_imagem(b"img-a", "image/png")
    b = repositorio.gravar_imagem(b"img-b", "image/png")
    c = repositorio.gravar_imagem(b"img-c", "image/png")

    repositorio.apagar_imagens([a, b])

    assert repositorio.imagem(a) is None
    assert repositorio.imagem(b) is None
    assert repositorio.imagem(c) == {"bytes": b"img-c", "tipo": "image/png"}


def test_apagar_imagens_com_lista_vazia_nao_faz_nada(banco_temporario):
    img = repositorio.gravar_imagem(b"img", "image/png")
    repositorio.apagar_imagens([])
    assert repositorio.imagem(img) == {"bytes": b"img", "tipo": "image/png"}


def test_trecho_tira_marcadores_e_corta_em_280():
    texto = "Início [[imagem:4]] **negrito** " + "x" * 400
    saida = repositorio.trecho(texto)
    assert "[[imagem" not in saida and "**" not in saida
    assert len(saida) <= 280 and saida.endswith("…")


def test_questoes_por_id_mantem_a_ordem_e_ignora_inexistentes(banco_temporario):
    a = repositorio.gravar_questao(_questao(40))
    b = repositorio.gravar_questao(_questao(41))
    assert [q["id"] for q in repositorio.questoes_por_id([b, 9999, a])] == [b, a]


def test_busca_aplica_filtros_aos_assuntos_sem_questao(banco_temporario):
    # ENEM com Probabilidade, Fuvest com Geometria plana
    a = repositorio.gravar_questao(_questao(50, ano=2021))
    b = repositorio.gravar_questao(_questao(51, ano=2021, vestibular="fuvest"))
    repositorio.gravar_etiquetas(a, "Matemática", ["Probabilidade"])
    repositorio.gravar_etiquetas(b, "Matemática", ["Geometria plana"])

    # Busca Geometria plana apenas em ENEM => nao encontra, e declara o assunto como sem questao
    r = repositorio.buscar_candidatas(["Geometria plana"], vestibulares=["enem"])
    assert r["candidatas"] == []
    assert r["assuntos_sem_questao"] == ["Geometria plana"]


def test_excluir_ids_coloca_assunto_em_sem_questao(banco_temporario):
    # Unica questao com Probabilidade, depois exclui ela
    a = repositorio.gravar_questao(_questao(60))
    repositorio.gravar_etiquetas(a, "Matemática", ["Probabilidade"])

    r = repositorio.buscar_candidatas(["Probabilidade"])
    assert len(r["candidatas"]) == 1
    assert r["assuntos_sem_questao"] == []

    # Agora exclui a unica questao
    r = repositorio.buscar_candidatas(["Probabilidade"], excluir_ids=[a])
    assert r["candidatas"] == []
    assert r["assuntos_sem_questao"] == ["Probabilidade"]
