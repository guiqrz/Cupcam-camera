"""Validacao do roteiro da aula (01/10/2026)."""

import pytest

from cupcam.planejamento import roteiro

METODOLOGIA = [
    {"etapa": "Início", "minutos": 10, "descricao": "d"},
    {"etapa": "Desenvolvimento", "minutos": 25, "descricao": "d"},
]


def _bloco(**extra):
    base = {"topicos": ["Mutação"], "falas": ["Hoje a gente vê mutação."]}
    base.update(extra)
    return base


def test_blocos_herdam_etapa_e_minutos_do_plano():
    limpo = roteiro.validar_roteiro({
        "abertura": "Oi turma",
        "blocos": [_bloco(etapa="Inventada", minutos=99), _bloco()],
        "fechamento": "Até",
    }, METODOLOGIA)
    assert [(b["etapa"], b["minutos"]) for b in limpo["blocos"]] == [("Início", 10), ("Desenvolvimento", 25)]
    assert limpo["abertura"] == "Oi turma" and limpo["fechamento"] == "Até"


def test_blocos_a_mais_descartados_e_faltantes_vazios():
    limpo = roteiro.validar_roteiro({"blocos": [_bloco()]}, METODOLOGIA)
    assert len(limpo["blocos"]) == 2
    assert limpo["blocos"][1]["topicos"] == [] and limpo["blocos"][1]["falas"] == []
    tres = roteiro.validar_roteiro({"blocos": [_bloco(), _bloco(), _bloco()]}, METODOLOGIA)
    assert len(tres["blocos"]) == 2


def test_blocos_de_tipo_errado_viram_vazios():
    limpo = roteiro.validar_roteiro({"abertura": "a", "blocos": {"x": 1}}, METODOLOGIA)
    assert [b["topicos"] for b in limpo["blocos"]] == [[], []]
    limpo = roteiro.validar_roteiro({"abertura": "a", "blocos": ["solto", None]}, METODOLOGIA)
    assert all(not roteiro.bloco_tem_conteudo(b) for b in limpo["blocos"])


def test_perguntas_e_duvidas_validadas():
    limpo = roteiro.validar_roteiro({"blocos": [_bloco(
        perguntas=[{"pergunta": "O que é?", "resposta_esperada": "Troca"}, {"pergunta": "", "resposta_esperada": "x"}, "solta"],
        duvidas_provaveis=[{"duvida": "Toda é ruim?"}, {"como_responder": "sem duvida"}],
    )]}, METODOLOGIA)
    bloco = limpo["blocos"][0]
    assert bloco["perguntas"] == [{"pergunta": "O que é?", "resposta_esperada": "Troca"}]
    assert bloco["duvidas_provaveis"] == [{"duvida": "Toda é ruim?", "como_responder": ""}]


def test_tetos():
    limpo = roteiro.validar_roteiro({"blocos": [_bloco(
        exemplos=[f"ex {i}" for i in range(20)], falas=["f" * 5000],
    )]}, METODOLOGIA)
    assert len(limpo["blocos"][0]["exemplos"]) == 8
    assert len(limpo["blocos"][0]["falas"][0]) == 2000


def test_tudo_vazio_e_recusado():
    with pytest.raises(roteiro.RoteiroVazioError):
        roteiro.validar_roteiro({"blocos": [{}, {}]}, METODOLOGIA)
    with pytest.raises(roteiro.RoteiroVazioError):
        roteiro.validar_roteiro("não é dict", METODOLOGIA)


def test_so_abertura_ja_basta():
    limpo = roteiro.validar_roteiro({"abertura": "Oi"}, METODOLOGIA)
    assert limpo["abertura"] == "Oi" and len(limpo["blocos"]) == 2
