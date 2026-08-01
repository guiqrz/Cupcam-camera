"""Testes da lista de modelos e da preferencia persistida."""

import json

import pytest

from cupcam.ia import modelos, preferencias


@pytest.fixture(autouse=True)
def _config_temporaria(tmp_path, monkeypatch):
    """Aponta a preferencia pra um arquivo descartavel."""
    caminho = tmp_path / "ia_config.json"
    monkeypatch.setattr(preferencias, "CAMINHO", str(caminho))
    monkeypatch.delenv("CUPCAM_MODELO_IA", raising=False)
    return caminho


def test_modelo_padrao_esta_na_lista():
    assert modelos.existe(modelos.MODELO_PADRAO)


def test_modelo_aposentado_nao_e_oferecido():
    """gemini-2.5-flash-lite devolve 404 em conta nova (verificado 01/08/2026)."""
    assert not modelos.existe("gemini-2.5-flash-lite")


def test_todo_modelo_tem_rotulo_e_descricao():
    for modelo in modelos.MODELOS:
        assert modelo["id"]
        assert modelo["rotulo"]
        assert modelo["descricao"]


def test_sem_arquivo_usa_o_padrao():
    assert preferencias.ler_modelo() == modelos.MODELO_PADRAO


def test_env_vale_quando_nao_ha_arquivo(monkeypatch):
    monkeypatch.setenv("CUPCAM_MODELO_IA", "gemini-3.5-flash")
    assert preferencias.ler_modelo() == "gemini-3.5-flash"


def test_env_desconhecido_cai_no_padrao(monkeypatch):
    monkeypatch.setenv("CUPCAM_MODELO_IA", "modelo-que-nao-existe")
    assert preferencias.ler_modelo() == modelos.MODELO_PADRAO


def test_arquivo_vence_o_env(_config_temporaria, monkeypatch):
    monkeypatch.setenv("CUPCAM_MODELO_IA", "gemini-3.5-flash")
    preferencias.gravar_modelo("gemini-3.1-flash-lite")
    assert preferencias.ler_modelo() == "gemini-3.1-flash-lite"


def test_arquivo_corrompido_cai_no_padrao(_config_temporaria):
    _config_temporaria.write_text("{ isto nao e json", encoding="utf-8")
    assert preferencias.ler_modelo() == modelos.MODELO_PADRAO


def test_modelo_desligado_no_arquivo_cai_no_padrao(_config_temporaria):
    _config_temporaria.write_text(
        json.dumps({"modelo": "gemini-2.5-flash-lite"}), encoding="utf-8"
    )
    assert preferencias.ler_modelo() == modelos.MODELO_PADRAO


def test_gravar_modelo_desconhecido_e_recusado():
    with pytest.raises(ValueError):
        preferencias.gravar_modelo("modelo-inventado")
