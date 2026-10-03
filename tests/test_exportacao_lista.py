"""Testes da Task 9: lista e gabarito em PDF e Word, montados SO' do banco.

O texto do modelo nunca entra aqui -- as 3 questoes de teste sao gravadas
direto pelo repositorio, exatamente como o importador grava (mesmo padrao de
tests/test_questoes_repositorio.py e tests/test_rotas_listas.py). Uma delas
tem imagem no enunciado, outra tem imagem numa alternativa (Unicamp, so' 4
alternativas A-D) -- as duas excecoes que o controller pediu pra cobrir.
"""

import base64
import io
import re

import docx as docx_mod
import pytest
from fastapi.testclient import TestClient

import cupcam.web.api as api
from cupcam.exportacao import lista_exercicios as export_lista
from cupcam.questoes import listas, repositorio

from conftest import headers_de_admin

CHAVE_TESTE = "chave-de-teste"
HEADERS = {"X-API-Key": CHAVE_TESTE}

# PNG 1x1 embutida no teste -- exatamente a que o brief manda usar.
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQABh6FO1AAA"
    "AABJRU5ErkJggg=="
)


def _alternativas(letras, imagem_por_letra=None):
    imagem_por_letra = imagem_por_letra or {}
    return [
        {
            "letra": letra,
            "texto": None if letra in imagem_por_letra else f"alternativa {letra}",
            "imagem_id": imagem_por_letra.get(letra),
        }
        for letra in letras
    ]


def _gravar_3_questoes():
    """3 questoes no banco: ENEM 142 sem imagem, Fuvest com imagem no
    enunciado, Unicamp de 4 alternativas com imagem numa delas.

    Devolve a saida de `questoes_por_id`, ja' na ordem 1/2/3 -- a mesma forma
    que `gerar_lista_pdf`/`gerar_lista_docx` recebem.
    """
    q1_id = repositorio.gravar_questao(
        {
            "vestibular": "enem", "ano": 2019, "numero": 142, "area": "matematica",
            "materia": "Matemática", "enunciado": "Qual o valor de x na equação 2x = 4?",
            "alternativas": _alternativas("ABCDE"), "gabarito": "C",
            "fonte_dataset": "enem.dev", "imagem_ids": [],
        }
    )

    img_enunciado = repositorio.gravar_imagem(PNG_1X1, "image/png")
    q2_id = repositorio.gravar_questao(
        {
            "vestibular": "fuvest", "ano": 2023, "numero": 35, "area": "biologia",
            "materia": "Biologia",
            "enunciado": (
                f"Observe a figura a seguir.\n\n[[imagem:{img_enunciado}]]\n\n"
                "Com base nela, responda o que se pede."
            ),
            "alternativas": _alternativas("ABCDE"), "gabarito": "B",
            "fonte_dataset": "enem.dev", "imagem_ids": [img_enunciado],
        }
    )

    img_alternativa = repositorio.gravar_imagem(PNG_1X1, "image/png")
    q3_id = repositorio.gravar_questao(
        {
            "vestibular": "unicamp", "ano": 2021, "numero": 12, "area": "matematica",
            "materia": "Matemática", "enunciado": "Analise o gráfico de cada alternativa.",
            "alternativas": _alternativas("ABCD", imagem_por_letra={"D": img_alternativa}),
            "gabarito": "D", "fonte_dataset": "enem.dev", "imagem_ids": [img_alternativa],
        }
    )

    return repositorio.questoes_por_id([q1_id, q2_id, q3_id])


def _ler_texto_pdf(dados):
    pypdf = pytest.importorskip("pypdf")
    leitor = pypdf.PdfReader(io.BytesIO(dados))
    return "".join(pagina.extract_text() for pagina in leitor.pages)


# --- 1. PDF da lista: %PDF, fonte da questao e o cabecalho "Nome:" -----------


def test_pdf_da_lista_comeca_com_pdf_e_tem_fonte_e_cabecalho(banco_temporario):
    questoes = _gravar_3_questoes()
    dados = export_lista.gerar_lista_pdf("Lista de teste", questoes)

    assert dados.startswith(b"%PDF")
    texto = _ler_texto_pdf(dados)
    assert "ENEM 2019 · Questão 142" in texto
    assert "Nome:" in texto


# --- 2. Gabarito tem "1. C" ----------------------------------------------------


def test_gabarito_pdf_tem_a_letra_da_primeira_questao(banco_temporario):
    questoes = _gravar_3_questoes()
    dados = export_lista.gerar_gabarito_pdf("Lista de teste", questoes)
    texto = _ler_texto_pdf(dados)
    assert "1. C" in texto


# --- 3. DOCX: fonte de cada questao + 2 imagens --------------------------------


def test_docx_lista_tem_a_fonte_de_cada_questao_e_2_imagens(banco_temporario):
    questoes = _gravar_3_questoes()
    dados = export_lista.gerar_lista_docx("Lista de teste", questoes)

    documento = docx_mod.Document(io.BytesIO(dados))
    texto = "\n".join(p.text for p in documento.paragraphs)
    assert "ENEM 2019 · Questão 142" in texto
    assert "Fuvest 2023 · Questão 35" in texto
    assert "Unicamp 2021 · Questão 12" in texto
    assert len(documento.inline_shapes) == 2


# --- 4. Lista vazia -> ValueError ----------------------------------------------


def test_lista_vazia_levanta_value_error_nos_4_geradores(banco_temporario):
    for gerador in (
        export_lista.gerar_lista_pdf,
        export_lista.gerar_gabarito_pdf,
        export_lista.gerar_lista_docx,
        export_lista.gerar_gabarito_docx,
    ):
        with pytest.raises(ValueError):
            gerador("Lista vazia", [])


# --- 4b. Tamanho da imagem: ate' a largura util, nunca esticando ----------------
#
# Spec §8: "escala ATE' a largura util, proporcao mantida". Esticar tudo pra
# largura da pagina deixava um icone de 1px do tamanho da folha.


def _imagem(largura, altura, formato):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (largura, altura), (200, 30, 30)).save(buffer, format=formato)
    return buffer.getvalue()


def _questao_com_figura(bytes_da_figura, tipo):
    img = repositorio.gravar_imagem(bytes_da_figura, tipo)
    qid = repositorio.gravar_questao(
        {
            "vestibular": "enem", "ano": 2020, "numero": 1, "area": "matematica",
            "materia": "Matemática", "enunciado": f"Veja: [[imagem:{img}]]",
            "alternativas": _alternativas("ABCDE"), "gabarito": "A",
            "fonte_dataset": "enem.dev", "imagem_ids": [img],
        }
    )
    return repositorio.questoes_por_id([qid])


def _largura_da_unica_figura_cm(questoes):
    documento = docx_mod.Document(io.BytesIO(export_lista.gerar_lista_docx("T", questoes)))
    [figura] = documento.inline_shapes
    return figura.width.cm, figura.height.cm


def test_figura_pequena_nao_e_esticada(banco_temporario):
    # 96 px a 96 dpi = 1 polegada = 2,54 cm, bem menos que os 16 cm do teto.
    largura, altura = _largura_da_unica_figura_cm(
        _questao_com_figura(_imagem(96, 48, "PNG"), "image/png")
    )
    assert largura == pytest.approx(2.54, abs=0.05)
    assert altura == pytest.approx(1.27, abs=0.05)


def test_figura_larga_encolhe_ate_a_largura_util_mantendo_a_proporcao(banco_temporario):
    largura, altura = _largura_da_unica_figura_cm(
        _questao_com_figura(_imagem(2000, 1000, "PNG"), "image/png")
    )
    assert largura == pytest.approx(export_lista.LARGURA_MAXIMA_DA_IMAGEM_DOCX_CM, abs=0.05)
    assert largura / altura == pytest.approx(2.0, abs=0.01)


def test_figura_alta_encolhe_ate_a_altura_util(banco_temporario):
    _, altura = _largura_da_unica_figura_cm(
        _questao_com_figura(_imagem(300, 3000, "PNG"), "image/png")
    )
    assert altura <= export_lista.ALTURA_MAXIMA_DA_IMAGEM_DOCX_CM + 0.05


def test_gif_do_bluex_sai_no_pdf_e_no_word(banco_temporario):
    questoes = _questao_com_figura(_imagem(50, 50, "GIF"), "image/gif")

    assert export_lista.gerar_lista_pdf("T", questoes).startswith(b"%PDF")
    documento = docx_mod.Document(io.BytesIO(export_lista.gerar_lista_docx("T", questoes)))
    assert len(documento.inline_shapes) == 1


def test_imagem_ilegivel_levanta_value_error_em_vez_de_sumir(banco_temporario):
    questoes = _questao_com_figura(b"isto nao e imagem", "image/png")

    for gerador in (export_lista.gerar_lista_pdf, export_lista.gerar_lista_docx):
        with pytest.raises(ValueError, match="não foi possível abrir a imagem"):
            gerador("T", questoes)


# --- 5. Nenhum dado de aluno ----------------------------------------------------


def test_nenhum_texto_de_aluno_fora_do_cabecalho_nome(banco_temporario):
    questoes = _gravar_3_questoes()

    texto_pdf = _ler_texto_pdf(export_lista.gerar_lista_pdf("Lista de teste", questoes))
    dados_docx = export_lista.gerar_lista_docx("Lista de teste", questoes)
    documento = docx_mod.Document(io.BytesIO(dados_docx))
    texto_docx = "\n".join(p.text for p in documento.paragraphs)

    for texto in (texto_pdf, texto_docx):
        assert "Nome:" in texto
        for palavra in ("RA", "presença", "engajamento"):
            assert re.search(rf"\b{palavra}\b", texto) is None


# --- 6. Rota GET /listas/{id}/arquivo -------------------------------------------


@pytest.fixture
def cliente(banco_temporario, monkeypatch):
    monkeypatch.setattr(api, "API_KEY", CHAVE_TESTE)
    return TestClient(api.app, headers=headers_de_admin())


_TIPOS_ESPERADOS = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def test_rota_arquivo_200_nos_4_casos_com_content_type_certo(cliente):
    questoes = _gravar_3_questoes()
    lista_id = listas.criar_lista("Lista de teste", [q["id"] for q in questoes])

    for formato in ("pdf", "docx"):
        for parte in ("lista", "gabarito"):
            resposta = cliente.get(
                f"/listas/{lista_id}/arquivo",
                params={"formato": formato, "parte": parte},
                headers=HEADERS,
            )
            assert resposta.status_code == 200, (formato, parte, resposta.text)
            assert resposta.headers["content-type"] == _TIPOS_ESPERADOS[formato]
            assert "attachment" in resposta.headers["content-disposition"]


def test_rota_arquivo_formato_invalido_400(cliente):
    questoes = _gravar_3_questoes()
    lista_id = listas.criar_lista("Lista", [q["id"] for q in questoes])
    resposta = cliente.get(
        f"/listas/{lista_id}/arquivo",
        params={"formato": "xls", "parte": "lista"},
        headers=HEADERS,
    )
    assert resposta.status_code == 400


def test_rota_arquivo_parte_invalida_400(cliente):
    questoes = _gravar_3_questoes()
    lista_id = listas.criar_lista("Lista", [q["id"] for q in questoes])
    resposta = cliente.get(
        f"/listas/{lista_id}/arquivo",
        params={"formato": "pdf", "parte": "resumo"},
        headers=HEADERS,
    )
    assert resposta.status_code == 400


def test_rota_arquivo_lista_vazia_409(cliente):
    """Status proprio pra lista vazia: o 400 fica so' pra figura que nao abre,
    senao a tela afirmaria "lista vazia" pra uma imagem quebrada."""
    questoes = _gravar_3_questoes()
    lista_id = listas.criar_lista("Lista vazia", [questoes[0]["id"]])
    listas.atualizar_questoes(lista_id, [])

    resposta = cliente.get(
        f"/listas/{lista_id}/arquivo",
        params={"formato": "pdf", "parte": "lista"},
        headers=HEADERS,
    )
    assert resposta.status_code == 409


def test_rota_arquivo_imagem_ilegivel_400_e_nao_409(cliente):
    img = repositorio.gravar_imagem(b"isto nao e imagem", "image/png")
    qid = repositorio.gravar_questao(
        {
            "vestibular": "enem", "ano": 2021, "numero": 7, "area": "matematica",
            "materia": "Matemática", "enunciado": f"Veja [[imagem:{img}]]",
            "alternativas": _alternativas("ABCDE"), "gabarito": "A",
            "fonte_dataset": "enem.dev", "imagem_ids": [img],
        }
    )
    lista_id = listas.criar_lista("Com figura quebrada", [qid])

    resposta = cliente.get(
        f"/listas/{lista_id}/arquivo",
        params={"formato": "pdf", "parte": "lista"},
        headers=HEADERS,
    )
    assert resposta.status_code == 400


def test_rota_arquivo_lista_inexistente_404(cliente):
    resposta = cliente.get(
        "/listas/9999/arquivo",
        params={"formato": "pdf", "parte": "lista"},
        headers=HEADERS,
    )
    assert resposta.status_code == 404


def test_rota_arquivo_titulo_com_aspas_e_quebra_de_linha_no_disposition(cliente):
    questoes = _gravar_3_questoes()
    lista_id = listas.criar_lista('a"b\r\nc', [q["id"] for q in questoes])

    resposta = cliente.get(
        f"/listas/{lista_id}/arquivo",
        params={"formato": "pdf", "parte": "lista"},
        headers=HEADERS,
    )
    assert resposta.status_code == 200
    disposicao = resposta.headers["content-disposition"]
    assert "\r" not in disposicao and "\n" not in disposicao
    # sem aspas "soltas" alem do par que delimita o filename
    assert disposicao.count('"') == 2


def test_escape_de_markdown_do_enem_dev_nao_chega_no_arquivo(banco_temporario):
    qid = repositorio.gravar_questao(
        {
            "vestibular": "enem", "ano": 2022, "numero": 3, "area": "matematica",
            "materia": "Matemática", "enunciado": r"O intervalo \[0, 1\] e a nota \*",
            "alternativas": _alternativas("ABCDE"), "gabarito": "A",
            "fonte_dataset": "enem.dev", "imagem_ids": [],
        }
    )
    questoes = repositorio.questoes_por_id([qid])
    documento = docx_mod.Document(io.BytesIO(export_lista.gerar_lista_docx("T", questoes)))
    texto = "\n".join(p.text for p in documento.paragraphs)
    assert "[0, 1]" in texto and "\\" not in texto
    assert repositorio.trecho(questoes[0]["enunciado"]) == "O intervalo [0, 1] e a nota"
