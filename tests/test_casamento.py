"""Testes do casamento de caixas por sobreposicao (cupcam/vision/casamento.py).

O que eles protegem: com a pose e o rosto chegando alguns frames atrasados, o
rotulo e o RA de uma pessoa nunca podem ir parar na caixa de OUTRA pessoa.
"""

import pytest

from cupcam.vision.casamento import herdar_por_sobreposicao, sobreposicao


def test_caixas_iguais_tem_sobreposicao_total():
    assert sobreposicao((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0


def test_caixas_separadas_nao_se_sobrepoem():
    assert sobreposicao((0, 0, 10, 10), (20, 0, 30, 10)) == 0.0


def test_caixas_so_encostando_nao_se_sobrepoem():
    """Borda com borda nao e' area em comum — sem isso, dois alunos lado a lado
    trocariam rotulo."""
    assert sobreposicao((0, 0, 10, 10), (10, 0, 20, 10)) == 0.0


def test_meia_caixa_deslocada():
    # comum 5x10=50, uniao 100+100-50=150
    assert sobreposicao((0, 0, 10, 10), (5, 0, 15, 10)) == pytest.approx(50 / 150)


def test_caixa_degenerada_nao_divide_por_zero():
    assert sobreposicao((0, 0, 0, 0), (0, 0, 0, 0)) == 0.0


def test_ordem_trocada_pelo_yolo_nao_troca_os_rotulos():
    """O caso que motivou o modulo: o YOLO devolve as mesmas pessoas em outra
    ordem. Casar pelo indice pintaria o rotulo de uma na outra."""
    antigas = [(0, 0, 100, 200), (300, 0, 400, 200)]
    atuais = [(302, 3, 401, 202), (2, 1, 101, 199)]

    assert herdar_por_sobreposicao(atuais, antigas, ["atento", "desatento"]) == [
        "desatento",
        "atento",
    ]


def test_pessoa_nova_fica_sem_valor():
    antigas = [(0, 0, 100, 200)]
    atuais = [(0, 0, 100, 200), (300, 0, 400, 200)]

    assert herdar_por_sobreposicao(atuais, antigas, ["atento"]) == ["atento", None]


def test_pessoa_que_saiu_nao_deixa_valor_sobrando():
    antigas = [(0, 0, 100, 200), (300, 0, 400, 200)]
    atuais = [(300, 0, 400, 200)]

    assert herdar_por_sobreposicao(atuais, antigas, ["atento", "desatento"]) == ["desatento"]


def test_sobreposicao_pequena_demais_nao_herda():
    """Movimento grande entre dois ciclos: melhor sem rotulo que com um chute."""
    antigas = [(0, 0, 100, 100)]
    atuais = [(80, 80, 180, 180)]  # IoU ~0.02

    assert herdar_por_sobreposicao(atuais, antigas, ["atento"]) == [None]


def test_um_valor_nunca_vai_pra_duas_caixas():
    """Uma caixa antiga grande sobreposta a duas atuais: so' a mais parecida herda."""
    antigas = [(0, 0, 100, 100)]
    atuais = [(0, 0, 90, 100), (10, 0, 100, 100)]

    herdados = herdar_por_sobreposicao(atuais, antigas, ["atento"])

    assert herdados.count("atento") == 1
    assert herdados.count(None) == 1


def test_menos_valores_que_caixas_de_origem_nao_quebra():
    """O classificador pode devolver menos rotulos que caixas (pose falhou)."""
    antigas = [(0, 0, 10, 10), (20, 0, 30, 10)]

    assert herdar_por_sobreposicao(antigas, antigas, ["atento"]) == ["atento", None]


def test_sem_leitura_anterior_tudo_fica_none():
    assert herdar_por_sobreposicao([(0, 0, 10, 10)], [], []) == [None]


def test_sem_caixas_atuais_devolve_lista_vazia():
    assert herdar_por_sobreposicao([], [(0, 0, 10, 10)], ["atento"]) == []


def test_valor_pode_ser_qualquer_objeto():
    """O main usa o mesmo casamento pro dict de reconhecimento facial."""
    detalhe = {"ra": "32TB-01", "similaridade": 0.9, "ra_candidato": "32TB-01"}

    assert herdar_por_sobreposicao([(0, 0, 10, 10)], [(0, 0, 10, 10)], [detalhe]) == [detalhe]
