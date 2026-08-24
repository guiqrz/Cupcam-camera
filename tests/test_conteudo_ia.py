"""Testes da geracao do registro de conteudo (cupcam/ia/conteudo.py).

O `enviar` e' injetado em todos os testes: eles rodam sem rede e sem chave.
ATENCAO — duble NAO valida contrato de API. Este modulo precisa ser exercitado
contra o Gemini real antes de a feature ser dada por pronta (ver Task 10 do
plano); o projeto ja perdeu um dia com bugs que so' apareceram contra a API
real, em 03/08 e de novo em 04/08/2026.
"""

import json

import pytest

import cupcam.ia.chat as chat
from cupcam.ia import conteudo as modulo_conteudo


@pytest.fixture(autouse=True)
def chave_no_ambiente(monkeypatch):
    """Chave falsa: o modulo checa que existe antes de montar o prompt."""
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")


def _enviar_devolvendo(texto):
    """Duble de _enviar_ao_gemini que devolve sempre o mesmo texto."""
    def enviar(prompt, modelo, chave, arquivos=None):
        return texto
    return enviar


def test_gerar_conteudo_desserializa_os_tres_campos():
    enviar = _enviar_devolvendo(
        json.dumps(
            {
                "topicos": ["mitose", "meiose"],
                "resumo": "Explicou as fases.",
                "ate_onde": "Parou na anáfase.",
            }
        )
    )

    resultado = modulo_conteudo.gerar_conteudo(
        transcricao="falei sobre mitose", enviar=enviar
    )

    assert resultado["topicos"] == ["mitose", "meiose"]
    assert resultado["resumo"] == "Explicou as fases."
    assert resultado["ate_onde"] == "Parou na anáfase."
    assert resultado["modelo"]


def test_gerar_conteudo_aceita_json_em_cerca_de_codigo():
    """O Gemini devolve ```json ...``` com frequencia, mesmo mandado nao devolver."""
    enviar = _enviar_devolvendo(
        '```json\n{"topicos": ["mitose"], "resumo": "ok", "ate_onde": ""}\n```'
    )

    resultado = modulo_conteudo.gerar_conteudo(transcricao="x", enviar=enviar)

    assert resultado["topicos"] == ["mitose"]
    assert resultado["resumo"] == "ok"


def test_gerar_conteudo_com_campo_faltando_devolve_vazio():
    """Campo ausente vira vazio; nao e' motivo pra perder o resto do registro."""
    enviar = _enviar_devolvendo(json.dumps({"resumo": "so o resumo veio"}))

    resultado = modulo_conteudo.gerar_conteudo(transcricao="x", enviar=enviar)

    assert resultado["topicos"] == []
    assert resultado["resumo"] == "so o resumo veio"
    assert resultado["ate_onde"] == ""


def test_gerar_conteudo_com_topicos_que_nao_sao_lista():
    """Modelo mandando string onde devia ser lista nao pode virar tópico por letra."""
    enviar = _enviar_devolvendo(
        json.dumps({"topicos": "mitose", "resumo": "ok", "ate_onde": ""})
    )

    resultado = modulo_conteudo.gerar_conteudo(transcricao="x", enviar=enviar)

    assert resultado["topicos"] == []


def test_gerar_conteudo_descarta_topico_que_nao_e_texto():
    enviar = _enviar_devolvendo(
        json.dumps({"topicos": ["mitose", 42, None, "meiose"], "resumo": "ok",
                    "ate_onde": ""})
    )

    resultado = modulo_conteudo.gerar_conteudo(transcricao="x", enviar=enviar)

    assert resultado["topicos"] == ["mitose", "meiose"]


def test_gerar_conteudo_com_json_invalido_levanta():
    enviar = _enviar_devolvendo("desculpe, não consegui processar essa aula")

    with pytest.raises(modulo_conteudo.ErroDeConteudo):
        modulo_conteudo.gerar_conteudo(transcricao="x", enviar=enviar)


def test_gerar_conteudo_sem_nenhuma_fonte_levanta():
    """Sem fonte o modelo inventaria a aula inteira — nem chamamos."""
    chamou = []

    def enviar(prompt, modelo, chave, arquivos=None):
        chamou.append(prompt)
        return "{}"

    with pytest.raises(modulo_conteudo.ErroDeConteudo):
        modulo_conteudo.gerar_conteudo(enviar=enviar)

    assert chamou == []


def test_gerar_conteudo_sem_chave_levanta(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(modulo_conteudo.ErroDeConteudo):
        modulo_conteudo.gerar_conteudo(transcricao="x", enviar=_enviar_devolvendo("{}"))


def test_gerar_conteudo_propaga_falha_da_rede_como_erro_de_conteudo():
    def enviar(prompt, modelo, chave, arquivos=None):
        raise RuntimeError("429 quota exceeded")

    with pytest.raises(modulo_conteudo.ErroDeConteudo) as excecao:
        modulo_conteudo.gerar_conteudo(transcricao="x", enviar=enviar)

    # A mensagem que sobe NAO pode repetir o erro da API — ela chega ao
    # navegador do professor, e o erro cru do SDK traz o response_json do
    # Google junto (OWASP A10:2025).
    #
    # Este teste afirmava `"429" in str(...)`: exigia o vazamento pra passar.
    # Invertido em 24/08/2026 junto com a correcao, igual ao que foi feito em
    # test_chat.py.
    assert "429" not in str(excecao.value)
    assert "quota" not in str(excecao.value)
    # A cadeia original fica preservada pra quem for depurar.
    assert isinstance(excecao.value.__cause__, RuntimeError)


def test_gerar_conteudo_preserva_topico_valido_apos_muitos_invalidos():
    """O limite de topicos conta os validos, nao os descartados.

    Se o filtro cortasse a lista em LIMITE_DE_TOPICOS antes de descartar os
    itens invalidos, 30 itens invalidos seguidos de um topico bom devolveria
    lista vazia — o bom seria jogado fora junto com o lixo.
    """
    topicos_brutos = [None] * modulo_conteudo.LIMITE_DE_TOPICOS + ["mitose"]
    enviar = _enviar_devolvendo(
        json.dumps({"topicos": topicos_brutos, "resumo": "ok", "ate_onde": ""})
    )

    resultado = modulo_conteudo.gerar_conteudo(transcricao="x", enviar=enviar)

    assert resultado["topicos"] == ["mitose"]


def test_gerar_conteudo_corta_campo_absurdamente_longo():
    enviar = _enviar_devolvendo(
        json.dumps({"topicos": [], "resumo": "a" * 50_000, "ate_onde": ""})
    )

    resultado = modulo_conteudo.gerar_conteudo(transcricao="x", enviar=enviar)

    assert len(resultado["resumo"]) <= modulo_conteudo.LIMITE_DE_TEXTO
