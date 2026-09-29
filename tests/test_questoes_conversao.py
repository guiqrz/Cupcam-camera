import base64
import copy

import pytest

from cupcam.questoes import conversao

ENEM = {
    "index": 142, "year": 2019, "discipline": "matematica",
    "context": "**Texto** veja o gráfico\n\n![](https://enem.dev/2019/questions/142/a.png)",
    "files": ["https://enem.dev/2019/questions/142/a.png"],
    "alternativesIntroduction": "O valor é",
    "correctAlternative": "C",
    "alternatives": [
        {"letter": "A", "text": "1", "file": None}, {"letter": "B", "text": "2", "file": None},
        {"letter": "C", "text": "", "file": "https://enem.dev/2019/questions/142/c.png"},
        {"letter": "D", "text": "4", "file": None}, {"letter": "E", "text": "5", "file": None},
    ],
}
IMAGENS = {"https://enem.dev/2019/questions/142/a.png": 7, "https://enem.dev/2019/questions/142/c.png": 8}


def test_urls_do_enem_sem_repetir():
    assert conversao.urls_de_imagem_do_enem(ENEM) == list(IMAGENS)


def test_converter_enem_troca_imagem_por_marcador_e_guarda_imagem_da_alternativa():
    q = conversao.converter_enem(ENEM, IMAGENS)
    assert (q["vestibular"], q["ano"], q["numero"], q["gabarito"]) == ("enem", 2019, 142, "C")
    assert "[[imagem:7]]" in q["enunciado"] and "https://" not in q["enunciado"]
    assert q["enunciado"].endswith("O valor é")
    assert q["alternativas"][2] == {"letra": "C", "texto": "", "imagem_id": 8}
    assert sorted(q["imagem_ids"]) == [7, 8]


@pytest.mark.parametrize("mexer, motivo", [
    (lambda i: i.update(correctAlternative=None), "sem gabarito"),
    (lambda i: i["alternatives"].pop(), "alternativa faltando"),
    (lambda i: i.update(context="![](https://enem.dev/broken-image.svg)"), "imagem quebrada"),
])
def test_descartes_do_enem(mexer, motivo):
    item = copy.deepcopy(ENEM)
    mexer(item)
    with pytest.raises(conversao.Descarte) as erro:
        conversao.converter_enem(item, IMAGENS)
    assert erro.value.motivo == motivo


def test_imagem_que_nao_baixou_descarta():
    with pytest.raises(conversao.Descarte) as erro:
        conversao.converter_enem(ENEM, {})
    assert erro.value.motivo == "imagem nao baixada"


BLUEX = {
    "id": "USP_2023_35", "number": "35", "question": "TEXTO PARA AS QUESTÕES\nFrom French...",
    "alternatives": "['a) primeira', 'b) segunda', 'c) terceira', 'd) quarta', 'e) quinta']",
    "associated_images": "[]", "answer": "B", "has_associated_images": "False",
    "alternatives_type": "string", "subject": "['english']",
}


def test_converter_bluex():
    q = conversao.converter_bluex(BLUEX, {})
    assert (q["vestibular"], q["ano"], q["numero"], q["gabarito"]) == ("fuvest", 2023, 35, "B")
    assert q["materia"] == "Inglês" and q["fonte_dataset"] == "bluex"
    assert [a["texto"] for a in q["alternativas"]] == ["primeira", "segunda", "terceira", "quarta", "quinta"]


def test_bluex_unicamp_e_alternativa_em_imagem():
    q = conversao.converter_bluex({**BLUEX, "id": "UNICAMP_2021_12", "number": "12"}, {})
    assert q["vestibular"] == "unicamp" and q["ano"] == 2021
    with pytest.raises(conversao.Descarte) as erro:
        conversao.converter_bluex({**BLUEX, "alternatives_type": "images"}, {})
    assert erro.value.motivo == "formato desconhecido"


# --- Achados da checagem em formato REAL contra o datasets-server (29/09/2026) ---
#
# 1) `alternatives`, `associated_images` e `subject` chegam como LISTA de verdade
#    pela API (config=default, split=questions), nao como string repr de lista.
#    A fixture acima (com string) continua valendo porque `_lista_python` aceita
#    os dois formatos -- e a API pode mudar isso de novo sem aviso.
# 2) `has_associated_images` chega como bool de verdade (True/False), nao como
#    string "True"/"False".
# 3) As imagens do BLUEX NAO vem por URL: `associated_images`, quando existe,
#    e' uma lista de string com os BYTES da imagem em base64, direto na linha
#    do dataset (confirmado nas 566 linhas com imagem, das 1422 no total).
#    `imagens_do_bluex` decodifica esses bytes (mesma fonte, so' embutida) e
#    `urls_de_imagem_do_bluex` devolve uma chave sintetica por imagem pro
#    importador ligar a imagem gravada de volta a' questao.
# 4) Alguns ids da Unicamp 2021 repetem numero entre dois dias de prova
#    (`..._day1` e `..._day2` = questoes DIFERENTES, mesma chave no banco).
#    `_day1`/sem sufixo converte normal; `_day2` em diante descarta.

PNG_1X1 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQABh6FO1AAAAABJRU5ErkJggg=="

BLUEX_REAL = {
    "id": "USP_2021_58", "number": 58,
    "question": "As astronomers gaze into the depths of space...",
    "alternatives": [
        "a) verificar se sua composicao se assemelha a do Sol.",
        "b) selecionar galaxias compostas por estrelas padrao.",
        "c) calcular niveis de radiacao estelar e de energia gravitacional.",
        "d) medir a densidade e grau de opacidade de neutrons.",
        "e) testar a circulacao atmosferica em torno dos astros.",
    ],
    "associated_images": [], "answer": "A", "has_associated_images": False,
    "alternatives_type": "string", "subject": ["english"],
}


def test_converter_bluex_aceita_lista_de_verdade_e_bool_de_verdade():
    q = conversao.converter_bluex(BLUEX_REAL, {})
    assert (q["vestibular"], q["ano"], q["numero"], q["gabarito"]) == ("fuvest", 2021, 58, "A")
    assert q["materia"] == "Inglês"
    assert q["alternativas"][0]["texto"] == "verificar se sua composicao se assemelha a do Sol."


def test_urls_de_imagem_do_bluex_devolve_chave_sintetica_por_imagem():
    linha = {**BLUEX_REAL, "id": "USP_2021_58", "has_associated_images": True,
             "associated_images": [PNG_1X1]}
    assert conversao.urls_de_imagem_do_bluex(linha) == ["bluex:USP_2021_58:0"]


def test_imagens_do_bluex_decodifica_base64_e_reconhece_o_png():
    linha = {**BLUEX_REAL, "id": "USP_2021_58", "has_associated_images": True,
             "associated_images": [PNG_1X1]}
    imagens = conversao.imagens_do_bluex(linha)
    assert len(imagens) == 1
    chave, dados, mime = imagens[0]
    assert chave == "bluex:USP_2021_58:0"
    assert dados == base64.b64decode(PNG_1X1)
    assert mime == "image/png"


def test_converter_bluex_com_imagem_ligada_poe_marcador_no_enunciado():
    linha = {**BLUEX_REAL, "id": "USP_2021_58", "has_associated_images": True,
             "associated_images": [PNG_1X1]}
    q = conversao.converter_bluex(linha, {"bluex:USP_2021_58:0": 99})
    assert "[[imagem:99]]" in q["enunciado"]
    assert q["imagem_ids"] == [99]


def test_bluex_com_imagem_nao_baixada_descarta():
    linha = {**BLUEX_REAL, "id": "USP_2021_58", "has_associated_images": True,
             "associated_images": [PNG_1X1]}
    with pytest.raises(conversao.Descarte) as erro:
        conversao.converter_bluex(linha, {})
    assert erro.value.motivo == "imagem nao baixada"


def test_imagem_do_bluex_com_base64_lixo_descarta_por_imagem_quebrada():
    linha = {**BLUEX_REAL, "id": "USP_2021_58", "has_associated_images": True,
             "associated_images": ["isto nao e base64 valido!!"]}
    with pytest.raises(conversao.Descarte) as erro:
        conversao.imagens_do_bluex(linha)
    assert erro.value.motivo == "imagem quebrada"


def test_imagens_do_bluex_aceita_base64_com_espaco_e_quebra_de_linha():
    # `validate=True` rejeita ate' whitespace por sinal invalido -- mas base64
    # em MIME (RFC 2045) costuma vir quebrado de 76 em 76 colunas. Tirar o
    # espaco/quebra ANTES de validar e' o que evita descartar imagem BOA.
    quebrado = " " + PNG_1X1[:20] + "\n" + PNG_1X1[20:] + " "
    linha = {**BLUEX_REAL, "id": "USP_2021_58", "has_associated_images": True,
             "associated_images": [quebrado]}
    imagens = conversao.imagens_do_bluex(linha)
    assert len(imagens) == 1
    assert imagens[0][1] == base64.b64decode(PNG_1X1)
    assert imagens[0][2] == "image/png"


def test_bluex_sem_id_descarta_formato_desconhecido_em_vez_de_keyerror():
    linha = {**BLUEX_REAL, "id": None, "has_associated_images": True,
             "associated_images": [PNG_1X1]}
    with pytest.raises(conversao.Descarte) as erro:
        conversao.urls_de_imagem_do_bluex(linha)
    assert erro.value.motivo == "formato desconhecido"
    with pytest.raises(conversao.Descarte) as erro:
        conversao.imagens_do_bluex(linha)
    assert erro.value.motivo == "formato desconhecido"


def test_bluex_day2_descarta_numero_repetido_e_day1_converte_normal():
    dia1 = conversao.converter_bluex({**BLUEX_REAL, "id": "UNICAMP_2021_47_day1"}, {})
    assert (dia1["vestibular"], dia1["ano"], dia1["numero"]) == ("unicamp", 2021, 47)

    with pytest.raises(conversao.Descarte) as erro:
        conversao.converter_bluex({**BLUEX_REAL, "id": "UNICAMP_2021_47_day2"}, {})
    assert erro.value.motivo == "numero repetido na origem"


# --- R12 (achado real 29/09/2026): Unicamp tem 4 alternativas (A-D), nao 5 ---

BLUEX_UNICAMP_4ALT = {
    "id": "UNICAMP_2021_10", "number": 10,
    "question": "Enunciado Unicamp com 4 alternativas.",
    "alternatives": ["a) primeira", "b) segunda", "c) terceira", "d) quarta"],
    "associated_images": [], "answer": "B", "has_associated_images": False,
    "alternatives_type": "string", "subject": ["mathematics"],
}


def test_converter_bluex_unicamp_com_4_alternativas_usa_letras_a_d():
    q = conversao.converter_bluex(BLUEX_UNICAMP_4ALT, {})
    assert [a["letra"] for a in q["alternativas"]] == ["A", "B", "C", "D"]
    assert q["gabarito"] == "B"


def test_converter_bluex_4_alternativas_com_gabarito_e_fica_sem_gabarito():
    # "E" nunca foi oferecida numa questao de 4 alternativas -- nao pode
    # passar como gabarito valido so' por estar na lista fixa de letras.
    linha = {**BLUEX_UNICAMP_4ALT, "answer": "E"}
    with pytest.raises(conversao.Descarte) as erro:
        conversao.converter_bluex(linha, {})
    assert erro.value.motivo == "sem gabarito"


def test_converter_bluex_3_alternativas_descarta_alternativa_faltando():
    linha = {**BLUEX_UNICAMP_4ALT, "alternatives": BLUEX_UNICAMP_4ALT["alternatives"][:3]}
    with pytest.raises(conversao.Descarte) as erro:
        conversao.converter_bluex(linha, {})
    assert erro.value.motivo == "alternativa faltando"


# --- chave_bluex: usada por tools/importar_questoes.py pra checar idempotencia
# ANTES de baixar/gravar imagem (sem repetir o parsing do id de converter_bluex).

def test_chave_bluex_usp_e_unicamp():
    assert conversao.chave_bluex({"id": "USP_2023_35"}) == ("fuvest", 2023, 35)
    assert conversao.chave_bluex({"id": "UNICAMP_2021_47"}) == ("unicamp", 2021, 47)
    assert conversao.chave_bluex({"id": "UNICAMP_2021_47_day1"}) == ("unicamp", 2021, 47)


def test_chave_bluex_day2_em_diante_devolve_none():
    # Day 2+ nunca deve casar com uma questao ja' existente pela chave --
    # converter_bluex e' quem decide que ela e' "numero repetido na origem".
    assert conversao.chave_bluex({"id": "UNICAMP_2021_47_day2"}) is None


def test_chave_bluex_id_invalido_ou_ausente_devolve_none():
    assert conversao.chave_bluex({"id": "algo-fora-do-padrao"}) is None
    assert conversao.chave_bluex({"id": None}) is None
    assert conversao.chave_bluex({}) is None


# --- "[IMAGE N]" do BLUEX: a figura entra NO LUGAR dela (revisao final 29/09) --


def _linha_com_imagens(pergunta, alternativas=None, n_imagens=1):
    return {
        **BLUEX_REAL, "id": "USP_2021_58", "has_associated_images": True,
        "question": pergunta,
        "alternatives": alternativas or BLUEX_REAL["alternatives"],
        "associated_images": [PNG_1X1] * n_imagens,
    }


def _mapa(n):
    return {f"bluex:USP_2021_58:{i}": 100 + i for i in range(n)}


def test_marcador_do_bluex_no_meio_do_texto_vira_a_figura_no_mesmo_lugar():
    q = conversao.converter_bluex(
        _linha_com_imagens("Observe a figura.\n\n[IMAGE 0]\n\nConsidere o grafico acima."),
        _mapa(1),
    )
    assert q["enunciado"] == "Observe a figura.\n\n[[imagem:100]]\n\nConsidere o grafico acima."
    assert "[IMAGE" not in q["enunciado"]


def test_marcador_na_alternativa_vira_a_figura_da_alternativa():
    alternativas = ["a) [IMAGE 1]", "b) segunda", "c) terceira", "d) quarta", "e) quinta"]
    q = conversao.converter_bluex(
        _linha_com_imagens("Qual grafico? [IMAGE 0]", alternativas, n_imagens=2), _mapa(2)
    )
    assert q["alternativas"][0] == {"letra": "A", "texto": "", "imagem_id": 101}
    assert "[[imagem:100]]" in q["enunciado"]
    assert "[[imagem:101]]" not in q["enunciado"]  # ja' esta' na alternativa


def test_figura_sem_marcador_continua_no_fim_do_enunciado():
    q = conversao.converter_bluex(
        _linha_com_imagens("Texto que nao cita a figura.", n_imagens=1), _mapa(1)
    )
    assert q["enunciado"].endswith("[[imagem:100]]")


def test_marcador_que_aponta_pra_imagem_inexistente_descarta():
    with pytest.raises(conversao.Descarte) as erro:
        conversao.converter_bluex(_linha_com_imagens("Veja [IMAGE 3]"), _mapa(1))
    assert erro.value.motivo == "imagem nao baixada"
