"""Geracao do roteiro da aula no Gemini (cupcam/ia/roteiro.py), sem rede.

O `enviar` e' injetado: duble NAO valida contrato de API. A Task 8 roda contra
o Gemini real antes de dar a feature por pronta.
"""

import json

import pytest

from cupcam.ia import conteudo as modulo_conteudo
from cupcam.ia import roteiro as modulo_roteiro

PLANO = {
    "turma": "1A", "tema": "Mutações", "data": "2026-10-06",
    "campos": {
        "objetivos": ["Explicar mutação"], "conteudos": ["Mutação pontual"],
        "metodologia": [{"etapa": "Início", "minutos": 10, "descricao": "Retomada"}],
        "recomendacoes": [{"texto": "Retome metilação", "base": "onde_parou"}],
    },
}
CONTEXTO = {
    "onde_parou": [{"data": "2026-09-30", "topicos": ["metilação"], "ate_onde": "metilação"}],
    "aulas_sem_registro": [], "engajamento": [],
    "transcricao": [{"data": "2026-09-30", "trecho": "FRASE-SENTINELA-DA-AULA"}],
    "aviso_transcricao": "uso interno: não copie trechos para o plano",
}
_OK = json.dumps({"abertura": "Oi", "blocos": [{"topicos": ["Mutação"]}], "fechamento": "Até"})


class _ErroDoGemini(Exception):
    def __init__(self, code):
        super().__init__(f"erro {code}")
        self.code = code


@pytest.fixture(autouse=True)
def chave_no_ambiente(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    monkeypatch.setattr(modulo_conteudo.preferencias, "ler_modelo", lambda: "gemini-3.5-flash-lite")


def test_gera_e_valida_travado_no_plano():
    prompts = []
    def enviar(prompt, modelo, chave, arquivos=None):
        prompts.append(prompt)
        return _OK
    r = modulo_roteiro.gerar_roteiro(PLANO, CONTEXTO, enviar=enviar, dormir=lambda s: None)
    assert r["conteudo"]["blocos"][0]["etapa"] == "Início"
    assert r["conteudo"]["blocos"][0]["minutos"] == 10
    assert r["modelo"] == "gemini-3.5-flash-lite"
    # O contexto chega ao modelo (e' insumo), com o aviso de nao copiar.
    assert "FRASE-SENTINELA-DA-AULA" in prompts[0]
    assert "não copie" in prompts[0]


def test_aceita_json_em_cerca_de_codigo():
    r = modulo_roteiro.gerar_roteiro(PLANO, CONTEXTO, enviar=lambda *a, **k: f"```json\n{_OK}\n```")
    assert r["conteudo"]["abertura"] == "Oi"


def test_sobrecarga_cai_na_reserva():
    chamadas = []
    respostas = [_ErroDoGemini(503)] * 3 + [_OK]
    def enviar(prompt, modelo, chave, arquivos=None):
        chamadas.append(modelo)
        r = respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    r = modulo_roteiro.gerar_roteiro(PLANO, CONTEXTO, enviar=enviar, dormir=lambda s: None)
    assert r["modelo"] == modulo_conteudo.MODELO_DE_RESERVA


def test_sobrecarga_que_nao_passa_e_transitoria():
    def enviar(*a, **k):
        raise _ErroDoGemini(503)
    with pytest.raises(modulo_roteiro.ErroDeRoteiro) as erro:
        modulo_roteiro.gerar_roteiro(PLANO, CONTEXTO, enviar=enviar, dormir=lambda s: None)
    assert erro.value.transitorio is True


def test_resposta_nao_json_nao_e_transitoria():
    with pytest.raises(modulo_roteiro.ErroDeRoteiro) as erro:
        modulo_roteiro.gerar_roteiro(PLANO, CONTEXTO, enviar=lambda *a, **k: "não sou json")
    assert erro.value.transitorio is False


def test_resposta_vazia_nao_e_transitoria():
    with pytest.raises(modulo_roteiro.ErroDeRoteiro) as erro:
        modulo_roteiro.gerar_roteiro(PLANO, CONTEXTO, enviar=lambda *a, **k: json.dumps({"blocos": [{}]}))
    assert erro.value.transitorio is False


def test_sem_chave_levanta(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(modulo_roteiro.ErroDeRoteiro):
        modulo_roteiro.gerar_roteiro(PLANO, CONTEXTO, enviar=lambda *a, **k: _OK)


def test_prompt_sem_contexto_funciona():
    r = modulo_roteiro.gerar_roteiro(PLANO, None, enviar=lambda *a, **k: _OK)
    assert r["conteudo"]["fechamento"] == "Até"


def test_prompt_exige_um_bloco_por_etapa_mesmo_a_de_fechamento():
    # Gemini real (01/10/2026): plano com etapa "Fechamento" -> o modelo jogou
    # o conteudo dela no campo `fechamento` e devolveu um bloco a menos.
    from cupcam.ia.prompt import montar_prompt_do_roteiro
    plano = {**PLANO, "campos": {**PLANO["campos"], "metodologia": [
        {"etapa": "Início", "minutos": 10, "descricao": "d"},
        {"etapa": "Fechamento", "minutos": 10, "descricao": "d"},
    ]}}
    prompt = montar_prompt_do_roteiro(plano, None)
    assert "EXATAMENTE 2 blocos" in prompt
    assert "inclusive a etapa chamada Fechamento" in prompt
