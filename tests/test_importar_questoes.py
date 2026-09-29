"""Testes do importador (tools/importar_questoes.py).

Tudo aqui usa `baixar_json`/`baixar_bytes`/`dormir`/`perguntar_ao_modelo`
INJETADOS -- nenhum teste bate na rede de verdade nem no Gemini real. Isso e'
verificado a parte, com poucas dezenas de questoes (ver o relatorio da task).
"""

import json
import urllib.error

import pytest

import tools.importar_questoes as importar_questoes
from cupcam.persistencia.banco import get_connection
from cupcam.questoes import repositorio


def _item(n, ano=2019):
    return {
        "index": n, "year": ano, "discipline": "matematica", "context": "Enunciado",
        "files": [], "alternativesIntroduction": "", "correctAlternative": "A",
        "alternatives": [{"letter": l, "text": l, "file": None} for l in "ABCDE"],
    }


def _item_com_imagem(n, url, ano=2019):
    item = _item(n, ano)
    item["files"] = [url]
    return item


def _imagens_orfas():
    """Conta linhas de questao_imagens sem questao_id -- o que apagar_imagens deve zerar."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS c FROM questao_imagens WHERE questao_id IS NULL"
        ).fetchone()["c"]


# --- 1: paginacao + idempotencia ------------------------------------------------

def test_importa_paginas_e_e_idempotente(banco_temporario):
    paginas = {
        0: {"metadata": {"hasMore": True}, "questions": [_item(1), _item(2)]},
        50: {"metadata": {"hasMore": False}, "questions": [_item(3)]},
    }

    def baixar_json(url):
        offset = int(url.split("offset=")[1].split("&")[0])
        return paginas[offset], {}

    r = importar_questoes.importar_enem(
        baixar_json, lambda url: (b"", {}), anos=[2019], dormir=lambda s: None
    )
    assert r.importadas == 3
    r2 = importar_questoes.importar_enem(
        baixar_json, lambda url: (b"", {}), anos=[2019], dormir=lambda s: None
    )
    assert (r2.importadas, r2.ja_existiam) == (0, 3)
    assert repositorio.existe_questao("enem", 2019, 3)


# --- 2: imagem que falha no download / questao descartada depois: sem orfa ------

def test_descarte_por_imagem_que_falhou_no_download_nao_deixa_orfa(banco_temporario):
    item = _item_com_imagem(10, "https://enem.dev/quebrada.png")

    def baixar_json(url):
        return {"metadata": {"hasMore": False}, "questions": [item]}, {}

    def baixar_bytes(url):
        raise OSError("falhou")

    r = importar_questoes.importar_enem(
        baixar_json, baixar_bytes, anos=[2019], dormir=lambda s: None
    )
    assert r.importadas == 0
    assert r.descartes["imagem nao baixada"] == 1
    assert r.imagens == 0
    assert not repositorio.existe_questao("enem", 2019, 10)
    assert _imagens_orfas() == 0


def test_imagem_gravada_e_apagada_quando_a_conversao_descarta_depois(banco_temporario):
    """A imagem baixa OK, mas a questao e' descartada DEPOIS (sem gabarito):

    a imagem que ja' foi gravada nao pode sobrar sem dono no banco.
    """
    item = _item_com_imagem(11, "https://enem.dev/ok.png")
    item["correctAlternative"] = None  # forca "sem gabarito" DEPOIS do download

    def baixar_json(url):
        return {"metadata": {"hasMore": False}, "questions": [item]}, {}

    def baixar_bytes(url):
        return b"bytes-da-imagem", {}

    r = importar_questoes.importar_enem(
        baixar_json, baixar_bytes, anos=[2019], dormir=lambda s: None
    )
    assert r.descartes["sem gabarito"] == 1
    assert r.imagens == 0
    assert not repositorio.existe_questao("enem", 2019, 11)
    assert _imagens_orfas() == 0


# --- 3: espera quando o limite do enem.dev zera ---------------------------------

def test_espera_quando_ratelimit_remaining_zero(banco_temporario):
    chamadas_de_dormir = []

    paginas = {0: {"metadata": {"hasMore": False}, "questions": [_item(20)]}}
    cabecalhos_por_offset = {0: {"X-Ratelimit-Remaining": "0", "X-Ratelimit-Reset": "1500"}}

    def baixar_json(url):
        offset = int(url.split("offset=")[1].split("&")[0])
        return paginas[offset], cabecalhos_por_offset[offset]

    r = importar_questoes.importar_enem(
        baixar_json, lambda url: (b"", {}), anos=[2019],
        dormir=lambda s: chamadas_de_dormir.append(s),
    )
    assert r.importadas == 1
    assert chamadas_de_dormir == [1.5]  # 1500ms -> 1.5s


# --- 4: BLUEX ---------------------------------------------------------------------

PNG_1X1 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQABh6FO1AAAAABJRU5ErkJggg=="


def _linha_bluex(id_, imagens=(), subject=("mathematics",)):
    return {
        "id": id_, "number": id_,
        "question": "Enunciado da questao BLUEX",
        "alternatives": ["a) primeira", "b) segunda", "c) terceira", "d) quarta", "e) quinta"],
        "associated_images": list(imagens), "answer": "B",
        "has_associated_images": bool(imagens),
        "alternatives_type": "string", "subject": list(subject),
    }


def _resposta_bluex(rows, num_rows_total):
    return {"rows": [{"row": r} for r in rows], "num_rows_total": num_rows_total}


def test_bluex_importa_linha_valida_com_imagem(banco_temporario):
    linha = _linha_bluex("USP_2020_5", imagens=[PNG_1X1])

    def baixar_json(url):
        return _resposta_bluex([linha], 1), {}

    r = importar_questoes.importar_bluex(baixar_json, lambda url: (b"", {}), dormir=lambda s: None)
    assert r.importadas == 1
    assert r.ja_existiam == 0
    assert r.imagens == 1
    assert repositorio.existe_questao("fuvest", 2020, 5)

    # Rodar de novo e' idempotente e nao baixa/grava imagem de novo.
    r2 = importar_questoes.importar_bluex(baixar_json, lambda url: (b"", {}), dormir=lambda s: None)
    assert (r2.importadas, r2.ja_existiam, r2.imagens) == (0, 1, 0)


def test_bluex_unicamp_day2_conta_como_descarte(banco_temporario):
    linha = _linha_bluex("UNICAMP_2021_47_day2")

    def baixar_json(url):
        return _resposta_bluex([linha], 1), {}

    r = importar_questoes.importar_bluex(baixar_json, lambda url: (b"", {}), dormir=lambda s: None)
    assert r.importadas == 0
    assert r.descartes["numero repetido na origem"] == 1


def test_bluex_base64_invalido_nao_grava_imagem_nenhuma(banco_temporario):
    linha = _linha_bluex("USP_2020_6", imagens=["isto nao e base64 valido!!"])

    def baixar_json(url):
        return _resposta_bluex([linha], 1), {}

    r = importar_questoes.importar_bluex(baixar_json, lambda url: (b"", {}), dormir=lambda s: None)
    assert r.importadas == 0
    assert r.descartes["imagem quebrada"] == 1
    assert r.imagens == 0
    assert not repositorio.existe_questao("fuvest", 2020, 6)
    assert _imagens_orfas() == 0
    # Nada foi gravado: a tabela de imagens continua vazia.
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM questao_imagens").fetchone()["c"] == 0


# --- R13: retry em erro transitorio (5xx/timeout/rede), alem do 429 --------------

def _502(url):
    return urllib.error.HTTPError(url, 502, "Bad Gateway", None, None)


def test_bluex_tenta_de_novo_em_502_ate_suceder(banco_temporario):
    """Achado real do controlador: o datasets-server devolveu 502 numa checagem

    ao vivo. 502 duas vezes, sucesso na terceira -- a importacao completa e
    `dormir` foi chamado duas vezes (esperas crescentes 2s, 4s).
    """
    linha = _linha_bluex("USP_2020_7")
    chamadas = {"n": 0}
    esperas = []

    def baixar_json(url):
        chamadas["n"] += 1
        if chamadas["n"] <= 2:
            raise _502(url)
        return _resposta_bluex([linha], 1), {}

    r = importar_questoes.importar_bluex(baixar_json, lambda url: (b"", {}), dormir=esperas.append)

    assert r.importadas == 1
    assert repositorio.existe_questao("fuvest", 2020, 7)
    assert esperas == [2, 4]


def test_enem_pagina_tenta_de_novo_em_502_ate_suceder(banco_temporario):
    chamadas = {"n": 0}
    esperas = []

    def baixar_json(url):
        chamadas["n"] += 1
        if chamadas["n"] <= 2:
            raise _502(url)
        return {"metadata": {"hasMore": False}, "questions": [_item(60)]}, {}

    r = importar_questoes.importar_enem(
        baixar_json, lambda url: (b"", {}), anos=[2019], dormir=esperas.append
    )
    assert r.importadas == 1
    assert esperas == [2, 4]


def test_enem_imagem_tenta_de_novo_em_erro_de_rede_transitorio(banco_temporario):
    """R13 tambem se aplica ao download de BYTES (imagem), nao so' de JSON."""
    item = _item_com_imagem(61, "https://enem.dev/ok.png")
    chamadas = {"n": 0}
    esperas = []

    def baixar_json(url):
        return {"metadata": {"hasMore": False}, "questions": [item]}, {}

    def baixar_bytes(url):
        chamadas["n"] += 1
        if chamadas["n"] == 1:
            raise OSError("timeout de conexao")
        return b"bytes-da-imagem", {}

    r = importar_questoes.importar_enem(
        baixar_json, baixar_bytes, anos=[2019], dormir=esperas.append
    )
    assert r.importadas == 1
    assert r.imagens == 1
    assert esperas == [2]


def test_bluex_erro_nao_transitorio_nao_tenta_de_novo(banco_temporario):
    """404 (ou qualquer 4xx que nao seja 429) nao e' transitorio: sobe na hora,

    sem gastar retentativa -- tentar de novo nao muda o resultado.
    """
    chamadas = {"n": 0}

    def baixar_json(url):
        chamadas["n"] += 1
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)

    with pytest.raises(urllib.error.HTTPError):
        importar_questoes.importar_bluex(baixar_json, lambda url: (b"", {}), dormir=lambda s: None)
    assert chamadas["n"] == 1


def test_bluex_desiste_apos_retentativas_mas_o_que_ja_importou_fica(banco_temporario):
    """Erro persistente PARA a rodada (mensagem clara, o erro original sobe) --

    mas como a importacao e' idempotente, o que ja' foi gravado antes da
    falha continua no banco.
    """
    linha = _linha_bluex("USP_2020_9")

    def baixar_json_ok(url):
        return _resposta_bluex([linha], 1), {}

    r1 = importar_questoes.importar_bluex(baixar_json_ok, lambda url: (b"", {}), dormir=lambda s: None)
    assert r1.importadas == 1

    def baixar_json_sempre_502(url):
        raise _502(url)

    with pytest.raises(urllib.error.HTTPError):
        importar_questoes.importar_bluex(
            baixar_json_sempre_502, lambda url: (b"", {}), dormir=lambda s: None
        )

    assert repositorio.existe_questao("fuvest", 2020, 9)


# --- 5: etiquetagem -------------------------------------------------------------

def _questao_para_etiquetar(numero):
    return {
        "vestibular": "enem", "ano": 2019, "numero": numero, "area": "matematica",
        "materia": None, "enunciado": f"Questao numero {numero}",
        "alternativas": [{"letra": l, "texto": l, "imagem_id": None} for l in "ABCDE"],
        "gabarito": "A", "fonte_dataset": "enem.dev", "imagem_ids": [],
    }


def test_etiquetar_grava_e_para_no_lote_sem_nada_valido(banco_temporario):
    ids = [repositorio.gravar_questao(_questao_para_etiquetar(n)) for n in range(1, 6)]

    respostas = []

    def perguntar_ao_modelo(prompt):
        respostas.append(prompt)
        if len(respostas) == 1:
            # So' etiqueta as duas primeiras questoes do lote.
            a, b = ids[0], ids[1]
            return json.dumps({
                str(a): {"materia": "Matemática", "assuntos": ["Probabilidade"]},
                str(b): {"materia": "Matemática", "assuntos": ["Estatística"]},
            })
        # No segundo lote (as 3 restantes) o modelo nao devolve nada aproveitavel.
        return "desculpe, nao consigo classificar isso"

    total = importar_questoes.etiquetar(perguntar_ao_modelo)

    assert total == 2
    assert len(respostas) == 2  # parou apos o lote vazio, nao ficou em loop
    assert repositorio.total_etiquetadas() == 2
    restantes = repositorio.questoes_sem_etiqueta(10)
    assert {q["id"] for q in restantes} == set(ids[2:])


def test_etiquetar_respeita_limite_de_questoes(banco_temporario):
    ids = [repositorio.gravar_questao(_questao_para_etiquetar(n)) for n in range(1, 4)]

    def perguntar_ao_modelo(prompt):
        # O 1o lote, com limite=2, pede so' 2 questoes -- etiqueta as que vierem.
        dados = {
            str(ids[0]): {"materia": "Matemática", "assuntos": ["Probabilidade"]},
            str(ids[1]): {"materia": "Matemática", "assuntos": ["Probabilidade"]},
        }
        return json.dumps(dados)

    total = importar_questoes.etiquetar(perguntar_ao_modelo, limite=2)
    assert total == 2
    assert repositorio.total_etiquetadas() == 2


# --- CLI: o comando da publicacao (`--fonte todas`) importa ENEM 2009-2023 -----


def test_sem_anos_o_enem_vai_de_2009_a_2023(banco_temporario, monkeypatch):
    """Spec §6: ENEM 2009-2023. O comando da publicacao nao passa --anos, e
    antes disso ele era recusado com "--anos e' obrigatorio"."""
    chamadas = {}

    def importar_enem_falso(baixar_json, baixar_bytes, anos, limite=None):
        chamadas["anos"] = list(anos)
        return importar_questoes.Relatorio()

    monkeypatch.setattr(importar_questoes, "importar_enem", importar_enem_falso)
    monkeypatch.setattr(importar_questoes, "_confirmar_destino", lambda sim: None)

    importar_questoes.main(["--fonte", "enem", "--sem-etiquetar", "--sim"])

    assert chamadas["anos"] == list(range(2009, 2024))


# --- Gemini fora do ar na etiquetagem (503 real em 29/09/2026) -----------------


class _ErroDoGemini(Exception):
    def __init__(self, code):
        super().__init__(f"{code} UNAVAILABLE")
        self.code = code


def test_modelo_tenta_de_novo_em_503_e_depois_responde():
    tentativas = []
    esperas = []

    def chamar():
        tentativas.append(1)
        if len(tentativas) < 3:
            raise _ErroDoGemini(503)
        return "ok"

    assert importar_questoes._com_retentativas_do_modelo(chamar, dormir=esperas.append) == "ok"
    assert esperas == [5, 10]


def test_modelo_fora_de_vez_vira_modelo_indisponivel():
    def chamar():
        raise _ErroDoGemini(503)

    with pytest.raises(importar_questoes.ModeloIndisponivel):
        importar_questoes._com_retentativas_do_modelo(chamar, dormir=lambda s: None)


def test_erro_do_modelo_que_nao_e_transitorio_sobe_na_hora():
    esperas = []

    def chamar():
        raise _ErroDoGemini(400)

    with pytest.raises(_ErroDoGemini):
        importar_questoes._com_retentativas_do_modelo(chamar, dormir=esperas.append)
    assert esperas == []


def test_etiquetar_para_limpo_quando_o_modelo_fica_indisponivel(banco_temporario):
    for n in range(1, 4):
        repositorio.gravar_questao({
            "vestibular": "enem", "ano": 2019, "numero": n, "area": "matematica",
            "materia": None, "enunciado": "Uma urna tem bolas",
            "alternativas": [{"letra": l, "texto": l, "imagem_id": None} for l in "ABCDE"],
            "gabarito": "A", "fonte_dataset": "enem.dev", "imagem_ids": [],
        })

    def fora_do_ar(prompt):
        raise importar_questoes.ModeloIndisponivel("503")

    assert importar_questoes.etiquetar(fora_do_ar) == 0
    assert len(repositorio.questoes_sem_etiqueta(10)) == 3
