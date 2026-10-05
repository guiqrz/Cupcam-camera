import threading

from cupcam.ia_visao.grupo import GrupoDeTrabalhadores


def _grupo_que_segura(tamanho):
    """Grupo em thread cuja funcao so' termina quando o teste libera."""
    liberar = threading.Event()
    comecou = threading.Semaphore(0)

    def funcao(valor):
        comecou.release()
        liberar.wait(timeout=5)
        return valor

    return GrupoDeTrabalhadores(funcao, "teste", tamanho), liberar, comecou


def test_aceita_ate_o_tamanho_e_recusa_quando_todos_estao_ocupados():
    grupo, liberar, comecou = _grupo_que_segura(2)
    try:
        assert grupo.enviar(1) is True
        assert grupo.enviar(2) is True
        assert comecou.acquire(timeout=2) and comecou.acquire(timeout=2)
        assert grupo.ocupado is True
        assert grupo.enviar(3) is False
    finally:
        liberar.set()
        grupo.encerrar(espera_maxima=2)


def test_coletar_entrega_cada_resultado_uma_vez():
    grupo, liberar, comecou = _grupo_que_segura(2)
    grupo.enviar("a")
    grupo.enviar("b")
    assert comecou.acquire(timeout=2) and comecou.acquire(timeout=2)
    liberar.set()
    grupo.encerrar(espera_maxima=2)  # espera as duas terminarem
    coletados = []
    while (resultado := grupo.coletar()) is not None:
        coletados.append(resultado)
    assert sorted(coletados) == ["a", "b"]
    assert grupo.coletar() is None


def test_um_trabalhador_preso_nao_impede_o_proximo_envio():
    # O caso que motivou o grupo: uma chamada presa no timeout de 10 s nao pode
    # segurar a foto seguinte.
    presa = threading.Event()

    def funcao(valor):
        if valor == "lenta":
            presa.wait(timeout=5)
        return valor

    grupo = GrupoDeTrabalhadores(funcao, "teste", 2)
    try:
        assert grupo.enviar("lenta") is True
        assert grupo.enviar("rapida") is True
        for _ in range(200):
            resultado = grupo.coletar()
            if resultado is not None:
                break
            threading.Event().wait(0.01)
        assert resultado == "rapida"
    finally:
        presa.set()
        grupo.encerrar(espera_maxima=2)


def test_modo_sincrono_roda_na_hora():
    grupo = GrupoDeTrabalhadores(lambda v: v * 2, "teste", 4, em_thread=False)
    assert grupo.enviar(21) is True
    assert grupo.coletar() == 42
    assert grupo.ocupado is False
