"""Testes do desligamento da limitacao de energia do Windows (cupcam/prioridade_cpu.py)."""

import logging
import sys

import pytest

from cupcam import prioridade_cpu


def test_fora_do_windows_nao_faz_nada(monkeypatch):
    """A suite tambem roda em CI Linux: la' a funcao so' devolve False."""
    monkeypatch.setattr(prioridade_cpu.sys, "platform", "linux")

    assert prioridade_cpu.desligar_limitacao_de_energia() is False


@pytest.mark.skipif(sys.platform != "win32", reason="chamada real da kernel32")
def test_no_windows_a_chamada_real_funciona():
    """Chama a API de verdade: so' afeta o proprio processo do pytest, e e' o
    unico jeito de provar que os tipos do ctypes estao certos (com o tipo
    errado a chamada falhava com erro 6, handle invalido)."""
    assert prioridade_cpu.desligar_limitacao_de_energia() is True


def test_falha_da_api_vira_aviso_e_nao_excecao(monkeypatch, caplog):
    # Ver o mesmo cuidado em test_concorrencia.py: main() desliga a propagacao.
    monkeypatch.setattr(logging.getLogger("cupcam"), "propagate", True)
    monkeypatch.setattr(prioridade_cpu.sys, "platform", "win32")

    def dll_indisponivel(*args, **kwargs):
        raise OSError("kernel32 indisponivel (simulado)")

    monkeypatch.setattr(prioridade_cpu.ctypes, "WinDLL", dll_indisponivel, raising=False)

    assert prioridade_cpu.desligar_limitacao_de_energia() is False
    assert "limitacao de energia" in caplog.text
