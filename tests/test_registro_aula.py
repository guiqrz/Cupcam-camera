"""Testes do orquestrador do registro de conteudo (cupcam/ia/registro_aula.py).

Decide a fonte (transcricao, lousa, as duas, nenhuma), chama a geracao e grava.
O `gerar` e' injetado: estes testes nao falam com o Gemini.
"""

import pytest

import cupcam.persistencia.banco as banco
from cupcam.ia import conteudo as modulo_conteudo
from cupcam.ia import registro_aula


def _montar_sessao(sala_id="sala_1"):
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('3A', ?)", (sala_id,)
        ).lastrowid
        sessao_id = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em) "
            "VALUES (?, datetime('now', 'localtime'))",
            (turma_id,),
        ).lastrowid
    return turma_id, sessao_id


def _gerar_fixo(resultado=None, registrar_chamadas=None):
    """Duble de gerar_conteudo. Guarda os argumentos recebidos, se pedido."""
    def gerar(**kwargs):
        if registrar_chamadas is not None:
            registrar_chamadas.append(kwargs)
        return resultado or {
            "topicos": ["mitose"],
            "resumo": "resumo gerado",
            "ate_onde": "anafase",
            "modelo": "gemini-2.5-flash",
        }
    return gerar


def test_grava_com_fonte_transcricao(banco_temporario):
    _, sessao_id = _montar_sessao()
    banco.gravar_transcricao(sessao_id, "falei sobre mitose", "parakeet", 60, [])

    registro_aula.registrar_conteudo_da_sessao(sessao_id, gerar=_gerar_fixo())

    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["fonte"] == banco.FONTE_TRANSCRICAO
    assert guardado["resumo"] == "resumo gerado"


def test_grava_com_fonte_lousa_quando_nao_ha_audio(banco_temporario):
    _, sessao_id = _montar_sessao()
    lousa_id = banco.registrar_lousa(sessao_id, b"jpeg-falso")
    banco.concluir_lousa(lousa_id, "MITOSE: prófase", "gemini-2.5-flash")

    registro_aula.registrar_conteudo_da_sessao(sessao_id, gerar=_gerar_fixo())

    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["fonte"] == banco.FONTE_LOUSA


def test_grava_com_as_duas_fontes(banco_temporario):
    _, sessao_id = _montar_sessao()
    banco.gravar_transcricao(sessao_id, "falei sobre mitose", "parakeet", 60, [])
    lousa_id = banco.registrar_lousa(sessao_id, b"jpeg-falso")
    banco.concluir_lousa(lousa_id, "MITOSE: prófase", "gemini-2.5-flash")

    chamadas = []
    registro_aula.registrar_conteudo_da_sessao(
        sessao_id, gerar=_gerar_fixo(registrar_chamadas=chamadas)
    )

    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["fonte"] == banco.FONTE_TRANSCRICAO_E_LOUSA
    assert "falei sobre mitose" in chamadas[0]["transcricao"]
    assert "MITOSE" in chamadas[0]["texto_da_lousa"]


def test_junta_varias_lousas_em_ordem(banco_temporario):
    """As lousas contam a evolucao do quadro: a segunda continua a primeira."""
    _, sessao_id = _montar_sessao()
    for texto in ("primeiro quadro", "segundo quadro"):
        lousa_id = banco.registrar_lousa(sessao_id, b"jpeg-falso")
        banco.concluir_lousa(lousa_id, texto, "gemini-2.5-flash")

    chamadas = []
    registro_aula.registrar_conteudo_da_sessao(
        sessao_id, gerar=_gerar_fixo(registrar_chamadas=chamadas)
    )

    enviado = chamadas[0]["texto_da_lousa"]
    assert enviado.index("primeiro quadro") < enviado.index("segundo quadro")


def test_ignora_lousa_que_ainda_nao_foi_lida(banco_temporario):
    """Lousa em 'lendo' ou 'falhou' nao tem texto — nao pode virar fonte."""
    _, sessao_id = _montar_sessao()
    banco.registrar_lousa(sessao_id, b"jpeg-falso")  # fica em 'lendo'

    registro_aula.registrar_conteudo_da_sessao(sessao_id, gerar=_gerar_fixo())

    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["fonte"] == banco.FONTE_NENHUMA


def test_sem_fonte_grava_linha_vazia_sem_chamar_o_modelo(banco_temporario):
    """A aula existe no historico mesmo sem material nenhum."""
    _, sessao_id = _montar_sessao()
    chamadas = []

    registro_aula.registrar_conteudo_da_sessao(
        sessao_id, gerar=_gerar_fixo(registrar_chamadas=chamadas)
    )

    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["fonte"] == banco.FONTE_NENHUMA
    assert guardado["resumo"] == ""
    assert guardado["topicos"] == []
    assert chamadas == []


def test_falha_do_modelo_grava_linha_vazia(banco_temporario):
    """Cota estourada nao pode fazer a aula sumir do historico."""
    _, sessao_id = _montar_sessao()
    banco.gravar_transcricao(sessao_id, "falei sobre mitose", "parakeet", 60, [])

    def gerar_que_falha(**kwargs):
        raise modulo_conteudo.ErroDeConteudo("429 quota exceeded")

    registro_aula.registrar_conteudo_da_sessao(sessao_id, gerar=gerar_que_falha)

    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["fonte"] == banco.FONTE_NENHUMA
    assert guardado["resumo"] == ""


def test_nao_toca_no_registro_que_o_professor_editou(banco_temporario):
    _, sessao_id = _montar_sessao()
    banco.gravar_transcricao(sessao_id, "falei sobre mitose", "parakeet", 60, [])
    banco.registrar_conteudo(sessao_id, ["x"], "da IA", "", banco.FONTE_TRANSCRICAO)
    banco.editar_conteudo(sessao_id, ["mitose"], "do professor", "telofase")

    registro_aula.registrar_conteudo_da_sessao(sessao_id, gerar=_gerar_fixo())

    assert banco.buscar_conteudo_da_sessao(sessao_id)["resumo"] == "do professor"


def test_sessao_inexistente_nao_estoura(banco_temporario):
    """Quem chama esta no finally do encerramento: excecao aqui derrubaria a
    liberacao da camera."""
    assert registro_aula.registrar_conteudo_da_sessao(9999, gerar=_gerar_fixo()) is None
