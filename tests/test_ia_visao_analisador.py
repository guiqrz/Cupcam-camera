import json
from pathlib import Path

import numpy as np
import pytest

import cupcam.ia_visao.analisador as analisador_mod
from cupcam.ia_visao.analisador import (
    analisar,
    classificar_erro,
    criar_analisador,
    escolher_caixas,
    interpretar_resposta,
    recortar,
)
from cupcam.ia_visao.veredito import (
    ERRO_FALHA,
    ERRO_INDISPONIVEL,
    ERRO_LIMITE,
    ERRO_RESPOSTA_INVALIDA,
    ERRO_TIMEOUT,
)


def _frame():
    return np.full((480, 640, 3), 128, dtype=np.uint8)


def _resposta(*acoes):
    return json.dumps(
        [{"pessoa": i + 1, "acao": a, "atento": a != "dormindo", "motivo": "x"} for i, a in enumerate(acoes)]
    )


class GeradorFalso:
    def __init__(self, texto=None, erro=None):
        self.texto = texto
        self.erro = erro
        self.chamadas = []  # (prompt, quantidade de recortes)

    def __call__(self, prompt, recortes):
        self.chamadas.append((prompt, len(recortes)))
        if self.erro is not None:
            raise self.erro
        return self.texto, 1300, 60


class ErroComCodigo(Exception):
    def __init__(self, code):
        super().__init__(f"erro {code}")
        self.code = code


class ReadTimeout(Exception):
    pass


def test_escolhe_as_maiores_em_ordem_da_esquerda():
    pequena, grande, media = (500, 0, 510, 10), (0, 0, 300, 300), (300, 0, 400, 100)
    assert escolher_caixas([pequena, grande, media], maximo=2) == [grande, media]


def test_recorte_limitado_ao_frame_e_caixa_vazia_vira_none():
    recortes = recortar(_frame(), [(-20, -20, 50, 50), (700, 10, 800, 90), (10, 10, 60, 60)])
    assert recortes[0][:2] == b"\xff\xd8"  # JPEG, recortado dentro do frame
    assert recortes[1] is None  # inteira fora do frame
    assert recortes[2][:2] == b"\xff\xd8"


def test_resposta_normal_vira_itens_alinhados():
    itens = interpretar_resposta(_resposta("escrevendo", "dormindo"), 2)
    assert itens[0] == {"acao": "escrevendo", "atento": True, "motivo": "x"}
    assert itens[1]["acao"] == "dormindo" and itens[1]["atento"] is False


def test_menos_itens_que_recortes_completa_com_none():
    assert interpretar_resposta(_resposta("lendo"), 3)[1:] == (None, None)


def test_acao_fora_da_lista_vira_none_so_naquela_pessoa():
    texto = json.dumps([{"acao": "pulando", "atento": True}, {"acao": "lendo", "atento": True}])
    itens = interpretar_resposta(texto, 2)
    assert itens[0] is None and itens[1]["acao"] == "lendo"


def test_motivo_longo_e_cortado():
    texto = json.dumps([{"acao": "lendo", "atento": True, "motivo": "a" * 500}])
    assert len(interpretar_resposta(texto, 1)[0]["motivo"]) == 80


@pytest.mark.parametrize("texto", ['{"pessoas": []}', "nao e json", "null"])
def test_formato_errado_levanta_para_quem_chama_tratar(texto):
    with pytest.raises((ValueError, TypeError)):
        interpretar_resposta(texto, 1)


@pytest.mark.parametrize(
    "erro, esperado",
    [
        (ErroComCodigo(429), ERRO_LIMITE),
        (ErroComCodigo(503), ERRO_INDISPONIVEL),
        (ErroComCodigo(504), ERRO_INDISPONIVEL),
        (ReadTimeout(), ERRO_TIMEOUT),
        (ErroComCodigo(400), ERRO_FALHA),
        (RuntimeError("?"), ERRO_FALHA),
    ],
)
def test_classifica_erro(erro, esperado):
    assert classificar_erro(erro) == esperado


def test_analisar_devolve_veredito_com_hora_da_foto_e_tokens():
    gerar = GeradorFalso(_resposta("escrevendo"))
    veredito = analisar(_frame(), [(10, 10, 100, 200)], 1234.5, gerar)
    assert veredito.erro is None
    assert veredito.hora_da_foto == 1234.5
    assert veredito.caixas == ((10, 10, 100, 200),)
    assert veredito.itens[0]["acao"] == "escrevendo"
    assert (veredito.tokens_entrada, veredito.tokens_saida) == (1300, 60)
    prompt, quantidade = gerar.chamadas[0]
    assert quantidade == 1 and "1 recortes" in prompt and "__N__" not in prompt


def test_analisar_nunca_levanta_quando_a_chamada_falha():
    veredito = analisar(_frame(), [(10, 10, 100, 200)], 1.0, GeradorFalso(erro=ErroComCodigo(503)))
    assert veredito.erro == ERRO_INDISPONIVEL and veredito.itens == ()


def test_analisar_resposta_invalida():
    veredito = analisar(_frame(), [(10, 10, 100, 200)], 1.0, GeradorFalso('{"pessoas": []}'))
    assert veredito.erro == ERRO_RESPOSTA_INVALIDA


def test_mais_de_12_pessoas_envia_so_12():
    caixas = [(i * 40, 0, i * 40 + 30, 100) for i in range(15)]
    gerar = GeradorFalso(_resposta(*["lendo"] * 12))
    veredito = analisar(_frame(), caixas, 1.0, gerar)
    assert gerar.chamadas[0][1] == 12 and len(veredito.caixas) == 12


def test_sem_caixa_valida_nao_chama_o_gemini():
    gerar = GeradorFalso(_resposta())
    veredito = analisar(_frame(), [(900, 900, 950, 950)], 1.0, gerar)
    assert gerar.chamadas == [] and veredito.caixas == ()


def test_nenhuma_imagem_vai_para_o_disco(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        analisador_mod.cv2, "imwrite", lambda *a, **k: pytest.fail("imagem gravada em disco")
    )
    analisar(_frame(), [(10, 10, 100, 200)], 1.0, GeradorFalso(_resposta("lendo")))
    assert list(Path(tmp_path).rglob("*")) == []


def test_sem_chave_nao_cria_analisador(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert criar_analisador() is None


def test_com_chave_cria_gemini_sem_retry_e_com_timeout(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", " chave-de-teste ")
    recebido = {}

    def gerador_falso(chave, **_):
        recebido["chave"] = chave
        return GeradorFalso(_resposta("lendo"))

    monkeypatch.setattr(analisador_mod, "criar_gerador_gemini", gerador_falso)
    funcao = criar_analisador()
    assert recebido["chave"] == "chave-de-teste"
    assert funcao(_frame(), [(10, 10, 100, 200)], 1.0).itens[0]["acao"] == "lendo"


def test_cliente_gemini_configurado_sem_retry(monkeypatch):
    from google.genai import types

    capturado = {}

    class ClienteFalso:
        def __init__(self, api_key, http_options):
            capturado["opcoes"] = http_options

    monkeypatch.setattr("google.genai.Client", ClienteFalso)
    analisador_mod.criar_gerador_gemini("chave")
    opcoes = capturado["opcoes"]
    assert isinstance(opcoes, types.HttpOptions)
    assert opcoes.timeout == 10000
    assert opcoes.retry_options.attempts == 1
