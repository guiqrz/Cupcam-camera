"""Validacao dos campos do plano de aula (planejamento de aula, 29/09/2026)."""

import pytest

from cupcam.planejamento import campos


def _minimo(**extra):
    base = {
        "objetivos": ["Explicar a fotossíntese"],
        "metodologia": [{"etapa": "Retomada", "minutos": 5, "descricao": "Pergunta inicial"}],
    }
    base.update(extra)
    return base


def test_campos_validos_passam_normalizados():
    limpos, descartadas = campos.validar_campos(_minimo(
        habilidades_bncc=[{"codigo": "EM13CNT202", "descricao": "Analisar..."}],
        conteudos=["Clorofila"], recursos=["Quadro"], avaliacao="Pergunta de saída",
        recomendacoes=[{"texto": "Retome a clorofila", "base": "onde_parou"}],
    ))
    assert descartadas == 0
    assert limpos["habilidades_bncc"] == [{"codigo": "EM13CNT202", "descricao": "Analisar..."}]
    assert limpos["recomendacoes"] == [{"texto": "Retome a clorofila", "base": "onde_parou"}]
    assert set(limpos) == {
        "objetivos", "habilidades_bncc", "conteudos", "metodologia",
        "recursos", "avaliacao", "recomendacoes",
    }


@pytest.mark.parametrize("codigo", [
    "EF09CI07", "EF15LP01", "EF69AR03", "EM13CNT202", "EM13CHS101", "EM13LGG303",
    "EM13MAT101", "EM13LP01", " em13cnt202 ",
])
def test_bncc_em_formato_oficial_e_aceita(codigo):
    limpos, descartadas = campos.validar_campos(_minimo(
        habilidades_bncc=[{"codigo": codigo, "descricao": "x"}]))
    assert descartadas == 0
    assert limpos["habilidades_bncc"][0]["codigo"] == codigo.strip().upper()


@pytest.mark.parametrize("codigo", [
    "EM13XYZ", "EF9CI07", "BNCC-1", "", "EM13CNT2020", 42,
    # Formato certo, area inventada: o Gemini real gerou EM13BIO303 em 01/10/2026.
    "EM13BIO303", "EF09BI07", "EM13LP001",
])
def test_bncc_fora_do_formato_e_descartada_e_contada(codigo):
    limpos, descartadas = campos.validar_campos(_minimo(
        habilidades_bncc=[{"codigo": codigo, "descricao": "x"}]))
    assert limpos["habilidades_bncc"] == []
    assert descartadas == 1


def test_tipos_errados_viram_vazio_sem_excecao():
    limpos, _ = campos.validar_campos(_minimo(
        conteudos="não é lista", recursos=[1, None, "Projetor"], avaliacao=["lista"],
        recomendacoes=[{"texto": "ok", "base": "inventada"}, "solto"],
    ))
    assert limpos["conteudos"] == []
    assert limpos["recursos"] == ["Projetor"]
    assert limpos["avaliacao"] == ""
    assert limpos["recomendacoes"] == []


def test_minutos_invalidos_viram_none_e_etapa_sem_texto_sai():
    limpos, _ = campos.validar_campos({
        "objetivos": ["x"],
        "metodologia": [
            {"etapa": "A", "minutos": "10 min", "descricao": "d"},
            {"etapa": "B", "minutos": 0, "descricao": "d"},
            {"etapa": "C", "minutos": 300, "descricao": "d"},
            {"etapa": "D", "minutos": True, "descricao": "d"},
            {"etapa": "", "minutos": 5, "descricao": ""},
        ],
    })
    assert [e["minutos"] for e in limpos["metodologia"]] == [None, None, None, None]


def test_tetos_de_tamanho():
    limpos, _ = campos.validar_campos(_minimo(
        objetivos=[f"obj {i}" for i in range(20)],
        avaliacao="a" * 5000,
    ))
    assert len(limpos["objetivos"]) == 8
    assert len(limpos["avaliacao"]) == 2000


def test_plano_sem_objetivos_e_sem_metodologia_e_recusado():
    with pytest.raises(campos.CamposInvalidosError):
        campos.validar_campos({"conteudos": ["x"]})
    with pytest.raises(campos.CamposInvalidosError):
        campos.validar_campos("não é dict")


def test_minutos_totais_soma_so_os_validos():
    limpos, _ = campos.validar_campos({"metodologia": [
        {"etapa": "A", "minutos": 10, "descricao": "d"},
        {"etapa": "B", "minutos": None, "descricao": "d"},
        {"etapa": "C", "minutos": 25, "descricao": "d"},
    ]})
    assert campos.minutos_totais(limpos) == 35
