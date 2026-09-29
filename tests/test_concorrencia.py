"""Testes do trabalhador em segundo plano (cupcam/concorrencia.py).

Os testes com thread usam Event pra controlar QUANDO a funcao termina, em vez
de sleep: assim nao dependem da velocidade da maquina nem ficam intermitentes.
"""

import logging
import threading
import time

import pytest

from cupcam.concorrencia import TrabalhadorEmSegundoPlano


def _esperar_resultado(trabalhador, prazo=5.0):
    """Coleta repetidamente ate chegar algo (ou estourar o prazo)."""
    limite = time.monotonic() + prazo
    while time.monotonic() < limite:
        resultado = trabalhador.coletar()
        if resultado is not None:
            return resultado
        time.sleep(0.005)
    raise AssertionError("o trabalhador nao entregou resultado no prazo")


# --- Modo sincrono (o que os testes do main usam) -----------------------------


def test_sincrono_roda_na_hora_e_entrega_no_coletar():
    trabalhador = TrabalhadorEmSegundoPlano(lambda a, b: a + b, "soma", em_thread=False)

    assert trabalhador.enviar(2, 3) is True
    assert trabalhador.coletar() == 5


def test_sincrono_propaga_a_excecao_pra_quem_chamou():
    """Mesmo comportamento do codigo antigo: o try por frame do main e' que
    trata, e o teste de 'falha isolada nao derruba a sessao' continua valendo."""

    def quebrar():
        raise RuntimeError("pose quebrou (simulado)")

    trabalhador = TrabalhadorEmSegundoPlano(quebrar, "pose", em_thread=False)

    with pytest.raises(RuntimeError, match="pose quebrou"):
        trabalhador.enviar()


def test_sincrono_encerrar_nao_faz_nada():
    trabalhador = TrabalhadorEmSegundoPlano(lambda: 1, "x", em_thread=False)
    trabalhador.encerrar()  # nao pode estourar


# --- Coletar ------------------------------------------------------------------


def test_coletar_sem_nada_pronto_devolve_none():
    trabalhador = TrabalhadorEmSegundoPlano(lambda: 1, "x", em_thread=False)
    assert trabalhador.coletar() is None


def test_resultado_e_consumido_na_coleta():
    """A mesma leitura de pose nunca pode entrar duas vezes no agregador."""
    trabalhador = TrabalhadorEmSegundoPlano(lambda: "leitura", "pose", em_thread=False)
    trabalhador.enviar()

    assert trabalhador.coletar() == "leitura"
    assert trabalhador.coletar() is None


# --- Modo em thread -------------------------------------------------------------


def test_thread_entrega_o_resultado():
    trabalhador = TrabalhadorEmSegundoPlano(lambda x: x * 2, "dobro")
    try:
        assert trabalhador.enviar(21) is True
        assert _esperar_resultado(trabalhador) == 42
    finally:
        trabalhador.encerrar()


def test_thread_roda_fora_da_thread_de_quem_envia():
    trabalhador = TrabalhadorEmSegundoPlano(lambda: threading.get_ident(), "ident")
    try:
        trabalhador.enviar()
        assert _esperar_resultado(trabalhador) != threading.get_ident()
    finally:
        trabalhador.encerrar()


def test_ocupado_recusa_pedido_novo_em_vez_de_enfileirar():
    """O coracao do desenho: fila acumularia atraso e a analise ficaria cada vez
    mais velha em relacao ao video."""
    liberar = threading.Event()
    comecou = threading.Event()
    recebidos = []

    def lento(valor):
        recebidos.append(valor)
        comecou.set()
        liberar.wait(5)
        return valor

    trabalhador = TrabalhadorEmSegundoPlano(lento, "lento")
    try:
        assert trabalhador.enviar("primeiro") is True
        assert comecou.wait(5)
        assert trabalhador.ocupado is True

        assert trabalhador.enviar("segundo") is False

        liberar.set()
        assert _esperar_resultado(trabalhador) == "primeiro"
        assert recebidos == ["primeiro"]
    finally:
        liberar.set()
        trabalhador.encerrar()


def test_aceita_de_novo_depois_de_terminar():
    trabalhador = TrabalhadorEmSegundoPlano(lambda x: x, "eco")
    try:
        trabalhador.enviar(1)
        assert _esperar_resultado(trabalhador) == 1
        assert trabalhador.enviar(2) is True
        assert _esperar_resultado(trabalhador) == 2
    finally:
        trabalhador.encerrar()


def test_excecao_na_thread_nao_mata_o_trabalhador(caplog, monkeypatch):
    """Uma falha isolada nao pode parar a pose/chamada pro resto da aula."""
    # main._configurar_logging() desliga a propagacao do logger "cupcam"; se
    # outro teste rodou main() antes, o caplog (que escuta na raiz) ficaria surdo.
    monkeypatch.setattr(logging.getLogger("cupcam"), "propagate", True)
    chamadas = []

    def as_vezes_quebra(valor):
        chamadas.append(valor)
        if valor == "ruim":
            raise ValueError("frame estranho (simulado)")
        return valor

    trabalhador = TrabalhadorEmSegundoPlano(as_vezes_quebra, "pose")
    try:
        trabalhador.enviar("ruim")
        limite = time.monotonic() + 5
        while trabalhador.ocupado and time.monotonic() < limite:
            time.sleep(0.005)
        assert trabalhador.coletar() is None
        assert "frame estranho" in caplog.text

        assert trabalhador.enviar("bom") is True
        assert _esperar_resultado(trabalhador) == "bom"
    finally:
        trabalhador.encerrar()


def test_encerrar_espera_o_pedido_em_andamento_e_guarda_o_resultado():
    """E' o que deixa o main registrar um aluno reconhecido no ultimo segundo."""
    comecou = threading.Event()

    def devagar():
        comecou.set()
        time.sleep(0.2)
        return "reconhecido no fim"

    trabalhador = TrabalhadorEmSegundoPlano(devagar, "rosto")
    trabalhador.enviar()
    assert comecou.wait(5)

    trabalhador.encerrar()

    assert trabalhador.coletar() == "reconhecido no fim"


def test_depois_de_encerrar_recusa_pedidos():
    trabalhador = TrabalhadorEmSegundoPlano(lambda: 1, "x")
    trabalhador.encerrar()

    assert trabalhador.enviar() is False


def test_encerrar_para_a_thread():
    trabalhador = TrabalhadorEmSegundoPlano(lambda: 1, "pose-teste-encerrar")
    trabalhador.encerrar()

    assert not any(t.name == "pose-teste-encerrar" and t.is_alive() for t in threading.enumerate())
