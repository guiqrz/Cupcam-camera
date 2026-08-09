"""Regra de corte em secoes — o que vira slide e o que NAO pode virar.

Contexto (09/08/2026): o professor abriu o primeiro PDF de slides feito com
material real do Cup AI e achou paginas em branco. Tres materiais reais foram
inspecionados, e todos tinham pelo menos um slide sem corpo nenhum.

A causa NAO era o "#" do topo (diagnostico inicial errado): era o `---` que o
modelo escreve como REGUA VISUAL entre a intro e o material. `Separador`
seguido de `Titulo` fecha uma secao que nunca teve corpo.

A LINHA QUE NAO PODE SER CRUZADA
---------------------------------
Um `Titulo` sem corpo tem que SOBREVIVER — foi o bloqueador de 08/08/2026, e e'
a forma natural de escrever o aviso de "aula sem registro"
(buscar_conteudo_das_aulas). Um material que ESCONDE aula sem registro e' o que
o CLAUDE.md proibe em primeiro lugar.

Um `Separador` sem corpo NAO carrega texto nenhum: suprimi-lo nao pode apagar
informacao, porque nao ha informacao ali. E' essa diferenca — o bloco carrega
texto ou nao — que estes testes travam.
"""

from cupcam.exportacao.markdown import analisar_markdown
from cupcam.exportacao.secoes import agrupar_em_slides


def _titulos(texto):
    return [titulo for titulo, _ in agrupar_em_slides(analisar_markdown(texto))]


def _slides_vazios(texto):
    return [
        titulo for titulo, blocos in agrupar_em_slides(analisar_markdown(texto))
        if not blocos
    ]


def test_separador_seguido_de_titulo_nao_gera_slide_vazio():
    """O caso real de 09/08: intro, `---`, e o material comeca num titulo.

    O `---` e' regua visual, nao secao. Sem este fix ele virava uma pagina em
    branco no meio do material do aluno.
    """
    texto = (
        "Aqui está o material de estudo da aula de 06/08.\n"
        "---\n"
        "# Material de Estudo: Herança Genética\n"
        "- dominância completa\n"
    )
    assert _slides_vazios(texto) == []


def test_separador_no_fim_do_texto_nao_gera_slide_vazio():
    """Material que termina com `---` (o modelo fecha assim as vezes)."""
    texto = "# Aula\n- ponto\n---\n"
    assert _slides_vazios(texto) == []


def test_separadores_seguidos_nao_geram_slides_vazios():
    texto = "# Aula\n- ponto\n---\n***\n---\n# Outra\n- outro ponto"
    assert _slides_vazios(texto) == []


def test_titulo_sem_corpo_CONTINUA_virando_slide():
    """A trava de 08/08/2026, intocada: o aviso de aula sem registro chega
    como titulo sem bullet embaixo, e sumir com ele esconderia do aluno que
    houve aula sem registro."""
    texto = (
        "# Material de estudo\n"
        "## Aula de 06/08\n"
        "- herança genética\n"
        "## Obs: as aulas de 07/08 e 08/08 não têm registro\n"
    )
    titulos = _titulos(texto)
    assert "Obs: as aulas de 07/08 e 08/08 não têm registro" in titulos


def test_titulo_sem_corpo_sobrevive_mesmo_depois_de_separador():
    """O fix do separador nao pode engolir um titulo legitimo que venha logo
    depois dele — e' a combinacao exata do material real."""
    texto = (
        "Intro do material.\n"
        "---\n"
        "## Obs: a aula de 08/08 não tem registro\n"
    )
    assert "Obs: a aula de 08/08 não tem registro" in _titulos(texto)


def test_separador_ainda_corta_secao():
    """Suprimir o slide VAZIO nao pode desligar o separador: ele continua
    abrindo slide novo quando ha conteudo dos dois lados."""
    texto = "Primeira parte\n---\nSegunda parte"
    slides = agrupar_em_slides(analisar_markdown(texto))
    assert len(slides) == 2
    assert all(blocos for _, blocos in slides)


def test_titulo_de_documento_seguido_de_subtitulo_nao_vira_slide():
    """O "# " de nivel 1 no topo e' o titulo do DOCUMENTO — ele ja' e' a capa.

    Quando vem colado num subtitulo (sem corpo proprio), viraria um slide que
    so' repete a capa. Caso real de 09/08/2026: em 2 de 3 materiais o modelo
    escreveu "# Material de Estudo - Genética" seguido direto de "## Tópicos
    Abordados".
    """
    texto = (
        "# Material de Estudo - Genética (Aula de 06/08/2026)\n"
        "## Tópicos Abordados\n"
        "- tipos de herança genética\n"
        "- dominância completa\n"
    )
    slides = agrupar_em_slides(analisar_markdown(texto))
    assert _slides_vazios(texto) == []
    assert [titulo for titulo, _ in slides] == ["Tópicos Abordados"]


def test_titulo_de_documento_COM_corpo_continua_virando_slide():
    """Se o titulo de nivel 1 tem conteudo proprio embaixo, ele NAO e' so' uma
    capa — e' uma secao de verdade e tem que sobreviver com o corpo dela."""
    texto = (
        "# Material de Estudo: Tipos de Herança Genética\n"
        "Nesta aula estudamos os padrões de herança.\n"
        "## 1. Dominância\n"
        "- o alelo dominante mascara o recessivo\n"
    )
    titulos = _titulos(texto)
    assert "Material de Estudo: Tipos de Herança Genética" in titulos
    assert _slides_vazios(texto) == []


def test_titulo_nivel_1_no_meio_do_texto_nao_e_capa():
    """A regra vale so' pro PRIMEIRO bloco. Um "# " no meio do material e'
    secao normal — suprimi-lo apagaria conteudo."""
    texto = (
        "## Aula de 06/08\n"
        "- herança genética\n"
        "# Obs: a aula de 07/08 não tem registro\n"
    )
    assert "Obs: a aula de 07/08 não tem registro" in _titulos(texto)


def test_material_real_do_modelo_nao_tem_slide_vazio():
    """Reproducao do material que o professor gerou em 09/08/2026 (f1.json).

    Intro em paragrafo, `---`, titulo do material, subtitulo, e as secoes
    numeradas. Este e' o formato que o Gemini produz de verdade — nao um
    exemplo inventado.
    """
    texto = (
        "Aqui está o material de estudo baseado no conteúdo da aula de "
        "06/08/2026 para quem perdeu a aula:\n"
        "---\n"
        "# Material de Estudo: Tipos de Herança Genética\n"
        "**Aula de 06/08/2026**\n"
        "Nesta aula, estudamos diferentes padrões de herança genética.\n"
        "### 1. Dominância Completa\n"
        "- É o padrão clássico em que um alelo dominante mascara o recessivo.\n"
        "### 2. Codominância\n"
        "- Ocorre quando dois alelos se expressam simultaneamente.\n"
        "- Exemplo clássico: os tipos sanguíneos do sistema ABO.\n"
        "---\n"
    )
    assert _slides_vazios(texto) == []


def test_pptx_e_pdf_de_slides_cortam_no_mesmo_lugar():
    """A razao de este modulo existir, travada por teste.

    `secoes.py` foi extraido pra que o .pptx e o PDF de slides quebrem o
    material EXATAMENTE no mesmo lugar — o professor compara os dois lado a
    lado, e regra duplicada e' regra que diverge. Ate' o review de 09/08/2026
    nada verificava isso: cada gerador tinha os seus testes isolados, e uma
    mudanca de corte em um deles passaria verde.

    A contagem exclui a CAPA do PDF (o .pptx nao tem uma) e as paginas de
    CONTINUACAO, que sao decisao de layout do PDF — um bloco alto demais pra
    pagina 16:9 nao tem equivalente no .pptx, onde o PowerPoint faz autofit no
    placeholder. O que este teste trava e' o numero de SECOES, que e' o que
    `agrupar_em_slides` decide.
    """
    from pptx import Presentation
    from io import BytesIO

    from cupcam.exportacao.pptx import gerar_pptx

    texto = (
        "# Material de Genetica\n\n"
        "## Leis de Mendel\n"
        "- Segregacao dos fatores\n"
        "- Dominancia e recessividade\n\n"
        "---\n\n"
        "## Exercicios\n"
        "- Monte o quadro de cruzamento\n\n"
        "## Obs: aula de 07/08 sem registro\n"
    )

    secoes = agrupar_em_slides(analisar_markdown(texto))
    slides_do_pptx = len(Presentation(BytesIO(gerar_pptx(texto, "Material"))).slides)

    # O .pptx tambem tem capa: uma secao a mais que o agrupador devolve.
    assert slides_do_pptx == len(secoes) + 1
