"""Modos de operacao da camera: as regras de cupcam/modos.py e o canal de comando."""

import json

import pytest

from cupcam import modos
from cupcam.web import comando_modo


# --- cupcam/modos.py ---------------------------------------------------------


def test_padrao_e_aula():
    """Toda captura sobe em Aula — modo e' estado do momento, nao preferencia."""
    assert modos.PADRAO == modos.AULA


def test_todo_modo_tem_rotulo_e_resumo():
    """O site monta os cartoes a partir daqui; um modo sem texto quebraria a tela."""
    for modo in modos.MODOS:
        assert modos.DESCRICOES[modo]["rotulo"]
        assert modos.DESCRICOES[modo]["resumo"]


def test_so_o_modo_aula_grava_engajamento():
    """Descanso e Prova nao medem atencao: 'desatento' nao significaria nada ali.

    Lousa tambem nao: ali a camera esta olhando pro quadro, nao pra turma.
    """
    assert modos.grava_engajamento(modos.AULA) is True
    assert modos.grava_engajamento(modos.DESCANSO) is False
    assert modos.grava_engajamento(modos.PROVA) is False
    assert modos.grava_engajamento(modos.LOUSA) is False


def test_celular_e_detectado_em_aula_e_prova():
    """Na prova o celular e' justamente o que importa; no descanso nao ha o que vigiar."""
    assert modos.detecta_celular(modos.AULA) is True
    assert modos.detecta_celular(modos.PROVA) is True
    assert modos.detecta_celular(modos.DESCANSO) is False
    assert modos.detecta_celular(modos.LOUSA) is False


def test_lousa_desliga_as_medicoes_de_comportamento():
    """O modo Lousa e' o unico cujo alvo nao e' a turma, e' o quadro.

    Requisito do usuario: "desliga as outras medicoes e so' le a lousa". Este
    teste trava as duas metades disso num lugar so', pra a intencao nao se
    perder entre os dois testes acima se um deles for editado.

    O que ele NAO afirma: que a presenca para. Nenhum modo desliga deteccao de
    pessoas, reconhecimento facial ou chamada (ver a docstring de modos.py), e
    o engajamento ja gravado da aula continua no banco — o modo muda o que se
    grava DAQUI pra frente, nunca apaga o que passou.
    """
    assert modos.grava_engajamento(modos.LOUSA) is False
    assert modos.detecta_celular(modos.LOUSA) is False


def test_todo_modo_tem_cor_da_paleta():
    """Cor e' id de paleta, nunca valor CSS: o site resolve o tom em cada tema.

    Os ids sao os mesmos de CORES_MATERIA pra o projeto ter um vocabulario de
    cor so' — uma cor inventada aqui nao teria tom definido no frontend e o
    cartao ativo ficaria sem destaque.
    """
    from cupcam.gestao.materias import CORES_MATERIA

    for modo in modos.MODOS:
        assert modos.CORES[modo] in CORES_MATERIA


def test_cada_modo_tem_uma_cor_propria():
    """Duas cores iguais tirariam do cartao ativo a funcao de dizer o que vale."""
    cores = [modos.CORES[modo] for modo in modos.MODOS]

    assert len(set(cores)) == len(cores)


@pytest.mark.parametrize("lixo", ["", "AULA", "ferias", None, 7])
def test_normalizar_cai_no_padrao(lixo):
    """Modo vindo de fora (arquivo, env) nunca pode derrubar a captura."""
    assert modos.normalizar(lixo) == modos.PADRAO


def test_normalizar_preserva_modo_valido():
    assert modos.normalizar(modos.PROVA) == modos.PROVA


# --- canal de comando (API escreve, main le) ---------------------------------


def test_ler_modo_sem_arquivo_devolve_padrao(tmp_path):
    assert comando_modo.ler_modo(str(tmp_path / "nao_existe.json")) == modos.PADRAO


def test_escrever_e_ler_de_volta(tmp_path):
    caminho = str(tmp_path / "modo.json")
    comando_modo.escrever_modo(modos.DESCANSO, caminho)
    assert comando_modo.ler_modo(caminho) == modos.DESCANSO


def test_escrever_modo_invalido_levanta(tmp_path):
    """Vindo da API, modo desconhecido e' requisicao malformada — merece 4xx,
    nao virar 'aula' em silencio."""
    caminho = str(tmp_path / "modo.json")
    with pytest.raises(ValueError):
        comando_modo.escrever_modo("ferias", caminho)


def test_ler_json_corrompido_devolve_padrao(tmp_path):
    """Um comando ilegivel nunca pode parar a aula: cai no modo normal."""
    caminho = tmp_path / "modo.json"
    caminho.write_text("{quebrado", encoding="utf-8")
    assert comando_modo.ler_modo(str(caminho)) == modos.PADRAO


def test_ler_modo_desconhecido_no_arquivo_devolve_padrao(tmp_path):
    caminho = tmp_path / "modo.json"
    caminho.write_text(json.dumps({"modo": "ferias"}), encoding="utf-8")
    assert comando_modo.ler_modo(str(caminho)) == modos.PADRAO


def test_ler_json_que_nao_e_objeto_devolve_padrao(tmp_path):
    caminho = tmp_path / "modo.json"
    caminho.write_text(json.dumps(["descanso"]), encoding="utf-8")
    assert comando_modo.ler_modo(str(caminho)) == modos.PADRAO


def test_limpar_modo_e_idempotente(tmp_path):
    """Ligar limpa o comando; chamar sem arquivo nenhum nao pode estourar."""
    caminho = str(tmp_path / "modo.json")
    comando_modo.escrever_modo(modos.PROVA, caminho)
    comando_modo.limpar_modo(caminho)
    comando_modo.limpar_modo(caminho)
    assert comando_modo.ler_modo(caminho) == modos.PADRAO


def test_escrever_nao_deixa_arquivo_temporario(tmp_path):
    """Escrita atomica: o .tmp e' renomeado, nunca fica pra tras."""
    caminho = tmp_path / "modo.json"
    comando_modo.escrever_modo(modos.DESCANSO, str(caminho))
    assert not (tmp_path / "modo.json.tmp").exists()


def test_ler_modo_pedido_sem_arquivo_devolve_none(tmp_path):
    """None = "o professor nao pediu nada", diferente de "pediu Aula".

    Sem essa distincao, a camera ligada em Descanso pela tela era jogada de
    volta pra Aula no primeiro ciclo: Ligar apaga o arquivo de comando, e o
    ler_modo() antigo lia essa ausencia como um pedido explicito de Aula.
    """
    assert comando_modo.ler_modo_pedido(str(tmp_path / "nao_existe.json")) is None


def test_ler_modo_pedido_com_arquivo_devolve_o_modo(tmp_path):
    caminho = str(tmp_path / "modo.json")
    comando_modo.escrever_modo(modos.DESCANSO, caminho)

    assert comando_modo.ler_modo_pedido(caminho) == modos.DESCANSO


def test_ler_modo_pedido_com_arquivo_corrompido_devolve_none(tmp_path):
    """Comando ilegivel nao pode virar troca de modo: no pior caso a captura
    segue no modo em que ja estava."""
    caminho = tmp_path / "modo.json"
    caminho.write_text("{lixo", encoding="utf-8")

    assert comando_modo.ler_modo_pedido(str(caminho)) is None


def test_ler_modo_pedido_com_modo_desconhecido_devolve_none(tmp_path):
    caminho = tmp_path / "modo.json"
    caminho.write_text('{"modo": "inventado"}', encoding="utf-8")

    assert comando_modo.ler_modo_pedido(str(caminho)) is None
