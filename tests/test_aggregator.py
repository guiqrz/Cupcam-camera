import pytest

from cupcam.analytics.aggregator import Agregador


def test_nao_libera_resultado_antes_do_intervalo_de_atualizacao(relogio):
    agregador = Agregador()
    agregador.adicionar(["atento"])
    assert agregador.calcular_se_pronto() is None


def test_calcula_percentuais_apos_intervalo_de_atualizacao(relogio):
    agregador = Agregador()
    agregador.adicionar(["atento", "desatento"])

    relogio["agora"] = 1.0
    resultado = agregador.calcular_se_pronto()

    assert resultado["total_amostras"] == 2
    assert resultado["frames_processados"] == 1
    assert resultado["percentuais"]["atento"] == 0.5
    assert resultado["percentuais"]["desatento"] == 0.5


def test_janela_deslizante_acumula_multiplos_frames(relogio):
    agregador = Agregador()
    agregador.adicionar(["atento", "desatento"])

    relogio["agora"] = 1.5
    agregador.adicionar(["atento"])

    relogio["agora"] = 2.0
    resultado = agregador.calcular_se_pronto()

    assert resultado["total_amostras"] == 3
    assert resultado["frames_processados"] == 2
    assert resultado["percentuais"]["atento"] == pytest.approx(2 / 3)


def test_amostras_expiram_apos_a_janela_de_5_segundos(relogio):
    agregador = Agregador()
    agregador.adicionar(["atento"])

    relogio["agora"] = 7.0
    resultado = agregador.calcular_se_pronto()

    assert resultado == {
        "total_amostras": 0,
        "frames_processados": 0,
        "media_pessoas_por_frame": 0.0,
        "percentuais": {},
    }


def test_recupera_normalmente_apos_janela_vazia(relogio):
    agregador = Agregador()
    agregador.adicionar(["atento"])

    relogio["agora"] = 7.0
    agregador.calcular_se_pronto()

    agregador.adicionar(["usando_celular"])
    relogio["agora"] = 8.0
    resultado = agregador.calcular_se_pronto()

    assert resultado["total_amostras"] == 1
    assert resultado["percentuais"]["usando_celular"] == 1.0
