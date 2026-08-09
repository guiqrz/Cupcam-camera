"""Testes do gerador de PDF em formato de slides (16:9).

Contexto (08/08/2026): o professor nao tem PowerPoint e converteu o .pptx pra
PDF na mao pra conseguir ler — e descobriu que o PDF "Apresenta" (vira slide
show). Este gerador substitui o .pptx: mesma logica de agrupamento, mesmas
paginas 16:9, agora direto em PDF.

Herda os dois riscos ja' provados nos irmaos (pdf.py, pptx.py):
- acento/travessao so' e' confiavel por CODEPOINT, nunca por print (console
  do Windows mostra "Revis?o" mesmo com PDF integro);
- titulo sem corpo tem que sobreviver — foi o bloqueador de 08/08 que escondia
  a declaracao de "aula sem registro" (buscar_conteudo_das_aulas).
"""

import io

import pytest
from pypdf import PdfReader

from cupcam.exportacao.markdown import analisar_markdown
from cupcam.exportacao.pdf_slides import gerar_pdf_slides

FRASE_COM_ACENTO = "Revisão de fotossíntese — composição química e função"


def _ler_paginas(bytes_do_pdf):
    leitor = PdfReader(io.BytesIO(bytes_do_pdf))
    return leitor.pages


def _todo_o_texto(bytes_do_pdf):
    return "".join(pagina.extract_text() for pagina in _ler_paginas(bytes_do_pdf))


def _linhas_fora_da_pagina(bytes_do_pdf):
    """Quantas linhas de texto foram desenhadas fora da area visivel.

    POR QUE MEDIR POSICAO, E NAO SO' PRESENCA
    ------------------------------------------
    Achado no review de 09/08/2026: com `auto_page_break=False`, o fpdf2 segue
    escrevendo ABAIXO de y=0. Os operadores de texto entram no arquivo — o
    extrator do pypdf ENCONTRA a frase, entao todo teste que so' pergunta "o
    texto esta no PDF?" passa — mas nenhum leitor de PDF desenha fora do
    /MediaBox. Para o aluno o conteudo simplesmente nao existe, sem erro e sem
    rastro, que e' o pior modo de falha desta feature.

    `tm[5]` e' a componente Y da matriz de texto: a posicao real onde a linha
    foi desenhada, em pontos, com origem no rodape da pagina.
    """
    total = 0
    for pagina in _ler_paginas(bytes_do_pdf):
        altura = float(pagina.mediabox.height)
        alturas = []
        pagina.extract_text(
            visitor_text=lambda texto, cm, tm, fonte, tamanho: (
                alturas.append(tm[5]) if texto.strip() else None
            )
        )
        total += len([y for y in alturas if y < 0 or y > altura])
    return total


def test_gera_pdf_valido():
    dados = gerar_pdf_slides("# Aula\n- ponto", "Material")
    assert dados.startswith(b"%PDF")


def test_secao_densa_nao_escreve_fora_da_pagina():
    """Densidade realista nao pode transbordar a area visivel.

    Seis topicos de ~200 caracteres e' um resumo de aula NORMAL, e densidade
    alta e' o objetivo declarado do formato (ver pptx.py: "o resumo inteiro,
    nao bullet de tres palavras"). Antes do fix de 09/08/2026 este material
    escrevia 2 linhas abaixo de y=0.

    O teto de `secoes.agrupar_em_slides` nao resolve isto sozinho: ele conta
    BLOCOS (teto de 10) e o que estoura e' ALTURA RENDERIZADA — 6 blocos longos
    ocupam mais que 10 curtos.
    """
    topico = (
        "Conteudo denso da aula sobre genetica mendeliana e suas aplicacoes "
        "praticas no cotidiano do aluno, com exemplos de cruzamento"
    )
    texto = "# Genetica\n\n## Leis de Mendel\n" + "\n".join(
        f"- {topico}" for _ in range(6)
    )

    dados = gerar_pdf_slides(texto, "Material")

    assert _linhas_fora_da_pagina(dados) == 0


def test_material_muito_longo_nao_escreve_fora_da_pagina():
    topico = "Topico longo sobre o conteudo da aula com detalhamento suficiente"
    texto = "# Aula\n\n## Secao\n" + "\n".join(f"- {topico}" for _ in range(40))

    dados = gerar_pdf_slides(texto, "Material")

    assert _linhas_fora_da_pagina(dados) == 0


def test_bloco_maior_que_a_pagina_encolhe_em_vez_de_transbordar():
    """Um bullet unico com ~1.500 caracteres nao cabe em pagina nenhuma.

    Quebrar em pagina nao resolve (ele nao cabe nem numa pagina vazia), e abrir
    continuacao pra ele geraria paginas em branco pra sempre. A saida e'
    encolher a fonte so' deste bloco. Texto miudo e' ruim; texto fora da area
    visivel some da vista do aluno sem ninguem perceber.
    """
    texto = "## Resumo\n- " + ("palavra " * 250)

    dados = gerar_pdf_slides(texto, "Material")

    assert _linhas_fora_da_pagina(dados) == 0


def test_continuacao_nao_perde_conteudo():
    """Abrir pagina de continuacao nao pode fazer bloco nenhum sumir.

    O fix do transbordo mexe no laco que escreve os blocos — e o pior modo de
    falha desta feature e' justamente material chegando incompleto ao aluno.
    """
    texto = "## Secao\n" + "\n".join(
        f"- Topico numero {i} com texto suficiente para ocupar espaco na pagina"
        for i in range(30)
    )

    saida = _todo_o_texto(gerar_pdf_slides(texto, "Material"))

    for i in range(30):
        assert f"Topico numero {i} " in saida.replace("\n", " ")


def test_pagina_e_16_9():
    """16:9 e' proporcao, nao eixo: fpdf2 registra a pagina com o LADO CURTO
    como largura no /MediaBox mesmo em orientation='L' — o que importa e' que
    a razao entre os lados seja 16/9, nao qual eixo e' maior."""
    dados = gerar_pdf_slides("# Aula\n- ponto", "Material")
    paginas = _ler_paginas(dados)
    caixa = paginas[0].mediabox
    maior = max(float(caixa.width), float(caixa.height))
    menor = min(float(caixa.width), float(caixa.height))
    assert maior / menor == pytest.approx(16 / 9, rel=1e-3)


def test_todas_as_paginas_sao_16_9():
    texto = "# A\n- x\n# B\n- y\n# C\n- z"
    dados = gerar_pdf_slides(texto, "Material")
    for pagina in _ler_paginas(dados):
        caixa = pagina.mediabox
        maior = max(float(caixa.width), float(caixa.height))
        menor = min(float(caixa.width), float(caixa.height))
        assert maior / menor == pytest.approx(16 / 9, rel=1e-3)


def test_capa_presente_com_titulo_e_um_slide_por_secao():
    texto = "# Primeira\n- a\n# Segunda\n- b"
    dados = gerar_pdf_slides(texto, "Revisão de Biologia")
    paginas = _ler_paginas(dados)
    # capa + 2 secoes = 3 paginas
    assert len(paginas) == 3
    assert "Revis" in paginas[0].extract_text()


def test_separador_tambem_abre_slide_novo():
    texto = "Primeira parte\n---\nSegunda parte"
    dados = gerar_pdf_slides(texto, "M")
    assert len(_ler_paginas(dados)) == 3


def test_todo_bloco_de_entrada_aparece_na_saida():
    """Teste anti-perda: cada Item/Paragrafo/Titulo do markdown de entrada tem
    que aparecer em algum lugar do PDF gerado. E' este teste que pegaria o bug
    do titulo sem corpo se ele fosse reintroduzido silenciosamente."""
    texto = (
        "# Material de estudo\n"
        "## Aula de 06/08\n"
        "- heranca genetica\n"
        "- dominancia completa\n"
        "\n"
        "## Obs: as aulas de 07/08 e 08/08 nao tem registro"
    )
    blocos = analisar_markdown(texto)
    todo_o_texto = _todo_o_texto(gerar_pdf_slides(texto, "Material")).replace("\n", " ")

    for bloco in blocos:
        # Titulo e Separador tem atributo `texto` variavel; Separador nao tem
        # texto nenhum pra checar (ele so' corta secao, nao carrega conteudo).
        texto_do_bloco = getattr(bloco, "texto", None)
        if texto_do_bloco:
            assert texto_do_bloco in todo_o_texto, (
                f"'{texto_do_bloco}' sumiu do PDF de slides"
            )


def test_titulo_sem_corpo_aparece_no_pdf():
    """BLOQUEADOR de 08/08/2026: titulo sem bullet embaixo e' a forma natural
    de escrever um aviso curto (aula sem registro). Nao pode sumir."""
    texto = (
        "# Material de estudo\n"
        "## Aula de 06/08\n"
        "- heranca genetica\n"
        "\n"
        "## Obs: as aulas de 07/08 e 08/08 nao tem registro"
    )
    todo_o_texto = _todo_o_texto(gerar_pdf_slides(texto, "M")).replace("\n", " ")
    assert "Obs: as aulas de 07/08 e 08/08 nao tem registro" in todo_o_texto


def test_slide_de_continuacao_sintetico_nao_vira_pagina_vazia():
    """Secao que estoura EXATAMENTE no teto de volume nao pode gerar um
    slide "(cont.)" fantasma vazio entre ela e a proxima secao real."""
    texto = "# A\n" + "\n".join(f"- x{n}" for n in range(10)) + "\n# B\n- y"
    dados = gerar_pdf_slides(texto, "M")
    paginas = _ler_paginas(dados)
    # capa + secao A (10 blocos, atinge teto) + secao B = 3 paginas
    assert len(paginas) == 3
    textos = [p.extract_text() for p in paginas]
    assert not any("(cont.)" in t for t in textos)


def test_acento_e_travessao_sobrevivem_por_codepoint():
    """Compara CODEPOINTS, nunca print — o console do Windows mostra
    'Revis?o' pra um PDF integro."""
    dados = gerar_pdf_slides(f"# Aula\n- {FRASE_COM_ACENTO}", "M")
    lido = _todo_o_texto(dados).replace("\n", "")
    inicio = lido.index("Revis")
    assert [ord(c) for c in FRASE_COM_ACENTO] == [
        ord(c) for c in lido[inicio : inicio + len(FRASE_COM_ACENTO)]
    ]


def test_asterisco_de_negrito_nunca_chega_no_pdf():
    dados = gerar_pdf_slides("# T\n- muito **importante**", "M")
    todo_o_texto = _todo_o_texto(dados)
    assert "**" not in todo_o_texto
    assert "importante" in todo_o_texto.replace("\n", "")


def test_ambos_os_estilos_geram_pdf_valido():
    """escolher_estilo e' deterministico por hash do texto — dois textos
    diferentes o bastante pra cair em MODELO_1 e MODELO_2 tem que gerar PDF
    valido nos dois casos."""
    from cupcam.exportacao.estilos import escolher_estilo

    textos = [f"# Aula {n}\n- ponto sobre o tema {n}" for n in range(30)]
    estilos_vistos = set()
    for texto in textos:
        estilo = escolher_estilo(texto)
        estilos_vistos.add(estilo.nome)
        dados = gerar_pdf_slides(texto, "M")
        assert dados.startswith(b"%PDF")

    assert estilos_vistos == {"Modelo 1", "Modelo 2"}, (
        "a amostra de textos nao cobriu os dois estilos; "
        f"vistos: {estilos_vistos}"
    )


def test_subtitulo_com_data_quando_titulo_vem_de_topico():
    """Quando o titulo original e' so' data, derivar_titulo usa o primeiro
    Item como titulo do slide — a data original tem que sobreviver como
    subtitulo, senao a informacao de QUANDO a aula aconteceu some."""
    texto = "## 06/08\n- heranca genetica\n- dominancia completa"
    dados = gerar_pdf_slides(texto, "M")
    todo_o_texto = _todo_o_texto(dados).replace("\n", " ")
    assert "heranca genetica" in todo_o_texto
    assert "06/08" in todo_o_texto


def test_texto_vazio_levanta_erro():
    with pytest.raises(ValueError):
        gerar_pdf_slides("   ", "M")
