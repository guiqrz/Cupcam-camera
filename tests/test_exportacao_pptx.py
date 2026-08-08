"""Testes do gerador de .pptx.

Le o arquivo gerado DE VOLTA com o proprio python-pptx: um teste que so'
conferisse "tem bytes" passaria com um arquivo quebrado.
"""

import io

import pytest
from pptx import Presentation
from pypdf import PdfReader

from cupcam.exportacao.pdf import gerar_pdf
from cupcam.exportacao.pptx import gerar_pptx


def _abrir(bytes_do_arquivo):
    return Presentation(io.BytesIO(bytes_do_arquivo))


def _textos_do_slide(slide):
    return [f.text_frame.text for f in slide.shapes if f.has_text_frame]


def _todo_o_texto_do_pptx(bytes_do_arquivo):
    apresentacao = _abrir(bytes_do_arquivo)
    return " ".join(
        " ".join(_textos_do_slide(s)) for s in apresentacao.slides
    )


def _todo_o_texto_do_pdf(bytes_do_arquivo):
    leitor = PdfReader(io.BytesIO(bytes_do_arquivo))
    return "".join(pagina.extract_text() for pagina in leitor.pages)


def test_gera_arquivo_que_o_pptx_consegue_abrir():
    apresentacao = _abrir(gerar_pptx("# Aula\n- ponto", "Material"))
    assert len(apresentacao.slides) >= 1


def test_primeiro_slide_e_capa_com_o_titulo():
    apresentacao = _abrir(gerar_pptx("# Aula 1\n- ponto", "Revisão de Biologia"))
    assert "Revisão de Biologia" in " ".join(_textos_do_slide(apresentacao.slides[0]))


def test_titulo_abre_slide_novo():
    texto = "# Primeira\n- a\n# Segunda\n- b"
    apresentacao = _abrir(gerar_pptx(texto, "M"))
    # capa + 2 slides de conteudo
    assert len(apresentacao.slides) == 3


def test_separador_tambem_abre_slide_novo():
    """O modelo usa '---' pra dividir secoes do material real."""
    texto = "Primeira parte\n---\nSegunda parte"
    apresentacao = _abrir(gerar_pptx(texto, "M"))
    assert len(apresentacao.slides) == 3


def test_slide_muito_cheio_continua_em_outro():
    texto = "# Longa\n" + "\n".join(f"- item {n}" for n in range(25))
    apresentacao = _abrir(gerar_pptx(texto, "M"))
    titulos = [" ".join(_textos_do_slide(s)) for s in apresentacao.slides]
    assert any("(cont.)" in t for t in titulos)


def test_sem_titulo_nenhum_ainda_quebra_em_varios_slides():
    """Material sem '#' nao pode virar um slide unico e infinito."""
    texto = "\n".join(f"linha {n}" for n in range(30))
    apresentacao = _abrir(gerar_pptx(texto, "M"))
    assert len(apresentacao.slides) > 2


def test_acento_e_travessao_sobrevivem():
    """Compara CODEPOINTS: o console do Windows nao imprime acento e mentiria."""
    frase = "Revisão de fotossíntese — composição química"
    apresentacao = _abrir(gerar_pptx(f"# Aula\n- {frase}", "M"))
    todo_o_texto = " ".join(
        " ".join(_textos_do_slide(s)) for s in apresentacao.slides
    )
    assert [ord(c) for c in frase] == [
        ord(c) for c in todo_o_texto[todo_o_texto.index("Revis") :][: len(frase)]
    ]


def test_asterisco_de_negrito_nunca_chega_no_slide():
    apresentacao = _abrir(gerar_pptx("# T\n- muito **importante**", "M"))
    todo_o_texto = " ".join(
        " ".join(_textos_do_slide(s)) for s in apresentacao.slides
    )
    assert "**" not in todo_o_texto
    assert "importante" in todo_o_texto


def test_texto_vazio_levanta_erro():
    with pytest.raises(ValueError):
        gerar_pptx("   ", "M")


def test_secao_que_termina_exatamente_no_teto_nao_gera_slide_vazio():
    """Nenhum slide "(cont.)" vazio quando a secao estoura no multiplo do teto.

    Reproducao: 10 itens (multiplo do teto 10) + outro titulo. Sem o fix,
    gera 4 slides (capa, A, "A (cont.)" vazio, B). Com fix, 3 slides.

    Esperado: capa + A + B = 3 slides
    Bugado: capa + A + A (cont.) vazio + B = 4 slides
    """
    texto = "# A\n" + "\n".join(f"- x{n}" for n in range(10)) + "\n# B\n- y"
    apresentacao = _abrir(gerar_pptx(texto, "M"))

    # 3 slides: capa, secao A (10 blocos, atinge teto), e secao B
    assert len(apresentacao.slides) == 3, (
        f"Esperados 3 slides, obtive {len(apresentacao.slides)}. "
        f"Pode estar gerando slide vazio quando blocos caem no teto com titulo."
    )


def test_material_sem_titulo_no_teto_de_6_nao_gera_slide_vazio():
    """Sem titulo, teto e' 6. Se 6 blocos + separador, nao vira slide vazio.

    Reproducao: 6 paragrafos + separador. Sem o fix, poderia deixar slide
    vazio com titulo None quando 6 blocos caem exatamente no teto.

    Esperado: capa + "primeira parte" (6 linhas) + "proxima secao" = 3 slides
    Bugado: capa + "primeira parte" (6 linhas) + "None" vazio + "proxima secao" = 4 slides
    """
    texto = "\n".join(f"linha {n}" for n in range(6)) + "\n---\nproxima secao"
    apresentacao = _abrir(gerar_pptx(texto, "M"))

    # 3 slides: capa, primeira parte (6 blocos, atinge teto), e proxima secao
    assert len(apresentacao.slides) == 3, (
        f"Esperados 3 slides, obtive {len(apresentacao.slides)}. "
        f"Pode estar gerando slide vazio quando blocos caem no teto sem titulo."
    )


def test_titulo_sem_corpo_aparece_no_slide():
    """BLOQUEADOR: titulo sem bullet embaixo e' a forma natural de escrever um
    aviso curto (ex. "aula sem registro" da ferramenta buscar_conteudo_das_aulas).

    Reproducao real: material com um titulo de aviso no fim, sem nenhum bullet
    ou paragrafo embaixo dele. O bug antigo (`if atuais:` puro) descartava esse
    slide inteiro — o aviso desaparecia do .pptx sem erro e sem rastro,
    enquanto o PDF (que escreve Titulo incondicionalmente) continuava certo.
    """
    texto = (
        "# Material de estudo\n"
        "## Aula de 06/08\n"
        "- heranca genetica\n"
        "- dominancia completa\n"
        "\n"
        "## Obs: as aulas de 07/08 e 08/08 nao tem registro"
    )
    todo_o_texto = _todo_o_texto_do_pptx(gerar_pptx(texto, "M"))
    assert "Obs: as aulas de 07/08 e 08/08 nao tem registro" in todo_o_texto


def test_pptx_e_pdf_carregam_o_mesmo_conteudo():
    """Trava contra a divergencia entre formatos: qualquer trecho significativo
    que exista num tem que existir no outro. E' este teste que impede o bug do
    titulo sem corpo (ou qualquer bug parecido) de voltar sem ser notado —
    testes que so' contam slides/paginas nao pegam perda de CONTEUDO.
    """
    texto = (
        "# Material de estudo\n"
        "## Aula de 06/08\n"
        "- heranca genetica\n"
        "- dominancia completa\n"
        "\n"
        "## Obs: as aulas de 07/08 e 08/08 nao tem registro"
    )
    texto_pptx = _todo_o_texto_do_pptx(gerar_pptx(texto, "Material"))
    texto_pdf = _todo_o_texto_do_pdf(gerar_pdf(texto, "Material"))

    trechos_significativos = [
        "Aula de 06/08",
        "heranca genetica",
        "dominancia completa",
        "Obs: as aulas de 07/08 e 08/08 nao tem registro",
    ]
    for trecho in trechos_significativos:
        assert trecho in texto_pptx, f"'{trecho}' esta' no PDF mas sumiu do .pptx"
        assert trecho in texto_pdf, f"'{trecho}' esta' no .pptx mas sumiu do PDF"


def test_slide_de_continuacao_sintetico_continua_suprimido():
    """O bug ANTERIOR (slide "(cont.)" fantasma quando a secao estoura
    exatamente no multiplo do teto) nao pode voltar com este fix. A correcao
    do bug atual precisa distinguir os dois casos, nao so' remover o `if`.
    """
    texto = "# A\n" + "\n".join(f"- x{n}" for n in range(10)) + "\n# B\n- y"
    apresentacao = _abrir(gerar_pptx(texto, "M"))

    # 3 slides: capa, secao A (10 blocos, atinge teto), e secao B — sem
    # slide vazio "A (cont.)" no meio.
    assert len(apresentacao.slides) == 3
    titulos = [" ".join(_textos_do_slide(s)) for s in apresentacao.slides]
    assert not any("(cont.)" in t for t in titulos)


def test_bloco_de_tipo_desconhecido_levanta_typeerror():
    """Alinha o .pptx com o pdf.py: tipo novo de bloco tem que estourar, nao
    sumir do slide em silencio (mesmo modo de falha do bug do titulo sem corpo).
    """
    from cupcam.exportacao.pptx import _texto_do_bloco

    class _BlocoDesconhecido:
        pass

    with pytest.raises(TypeError):
        _texto_do_bloco(_BlocoDesconhecido())


def test_titulo_vazio_nao_crasha():
    """`.runs[0]` estoura IndexError quando python-pptx nao cria run pra
    texto vazio. O gerador tem que ser seguro sozinho, sem depender de quem
    chama (a rota HTTP) pra nunca mandar titulo vazio.
    """
    apresentacao = _abrir(gerar_pptx("# Aula\n- ponto", ""))
    assert len(apresentacao.slides) >= 1
