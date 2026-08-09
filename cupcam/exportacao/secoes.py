"""Corta os blocos do markdown em secoes — uma secao vira um slide.

POR QUE ESTE ARQUIVO EXISTE
---------------------------
O .pptx e o PDF de slides tem que quebrar o material EXATAMENTE no mesmo
lugar: sao dois formatos do mesmo arquivo, e o professor compara os dois. Com
a regra duplicada, uma correcao entraria em um e nao no outro — e a que mora
aqui ja' custou um bloqueador em 08/08/2026 (titulo sem corpo sumindo do
material do aluno). Regra de corte e' um conceito so', mora num lugar so'.

A REGRA DE QUEBRA E' INVENCAO NOSSA
-----------------------------------
Markdown nao tem conceito de slide. Titulo e separador sao as unicas pistas de
secao que o texto da'; o resto e' teto de volume pra nao gerar um slide
infinito. Espera-se ajuste depois do professor ver o primeiro arquivo real.
"""

from cupcam.exportacao.markdown import Item, Paragrafo, Separador, Titulo

# Blocos por slide quando o material nao tem titulo nenhum pra guiar o corte.
MAXIMO_DE_BLOCOS_SEM_TITULO = 6

# Teto por slide, mesmo com titulo: acima disso o texto sai da area visivel.
MAXIMO_DE_BLOCOS_POR_SLIDE = 10


def _sem_titulo_de_documento(blocos):
    """Tira o "# " do topo quando ele e' so' o titulo do documento.

    O primeiro bloco sendo um Titulo de NIVEL 1 seguido de outro Titulo
    significa que ele nao tem corpo proprio: e' o nome do material, e a capa
    ja' mostra esse nome. Mantido, ele viraria um slide que so' repete a capa
    — aconteceu em 2 dos 3 materiais reais gerados em 09/08/2026 ("# Material
    de Estudo - Genética" seguido direto de "## Tópicos Abordados").

    As tres condicoes sao estreitas de proposito, porque a alternativa e'
    apagar conteudo do material do aluno em silencio:

    - so' o PRIMEIRO bloco (um "# " no meio do texto e' secao de verdade);
    - so' nivel 1 (um "## " no topo ja' e' subtitulo, nao nome do documento);
    - so' quando o proximo bloco tambem e' Titulo (se vier Item ou Paragrafo,
      o titulo TEM corpo e a secao dele e' legitima).

    A capa nao depende deste bloco: ela recebe o `titulo` que a rota manda,
    nao o primeiro Titulo do texto. Nada se perde ao remove-lo aqui.
    """
    if len(blocos) < 2:
        return blocos

    primeiro, segundo = blocos[0], blocos[1]
    if (
        isinstance(primeiro, Titulo)
        and primeiro.nivel == 1
        and isinstance(segundo, Titulo)
    ):
        return blocos[1:]

    return blocos


def agrupar_em_slides(blocos):
    """Blocos -> lista de (titulo_ou_None, blocos_do_slide).

    Titulo e separador abrem slide. Sem nenhum dos dois, corta por volume.
    """
    blocos = _sem_titulo_de_documento(blocos)
    slides = []
    titulo_atual = None
    atuais = []
    # True so' no instante em que o fechamento vem do TETO de volume (secao
    # estourou o limite e continua na proxima). Serve pra distinguir esse
    # fechamento do fechamento por Titulo/Separador legitimos la' embaixo.
    continuacao_pendente = False
    # False ate' o primeiro Titulo/Separador real aparecer. Sem isso, o
    # fechar() inicial (chamado no primeiro Titulo do texto, quando ainda nao
    # existe secao nenhuma aberta) tambem passaria no teste de "titulo sem
    # corpo legitimo" e geraria um slide (None, []) fantasma no INICIO do
    # arquivo — bug distinto do que este fix resolve, mas a mesma armadilha.
    secao_aberta = False

    def fechar():
        nonlocal continuacao_pendente
        # Suprime SO' dois casos de slide fantasma, nunca um titulo legitimo:
        # 1) nenhuma secao foi aberta ainda (fechar() de "abertura", chamado
        #    antes do primeiro bloco real existir);
        # 2) a continuacao sintetica do corte por TETO de volume — quando uma
        #    secao estoura o teto exatamente no fim (ex. secao com 10 itens =
        #    o teto), o loop fecha o slide cheio, cria um titulo "X (cont.)"
        #    pra continuar, e o proximo bloco real e' um Titulo ou Separador —
        #    fecha de novo, agora vazio. Ninguem escreveu esse titulo, e'
        #    artefato do corte por volume: suprimir e' correto.
        #
        # Um Titulo LEGITIMO sem corpo (professor escreveu so' "## Obs: ..."
        # sem bullet embaixo) tem que SOBREVIVER mesmo vazio — e' a forma
        # natural de redigir um titulo curto, e o aviso de "aula sem
        # registro" (ferramenta buscar_conteudo_das_aulas, CLAUDE.md) chega
        # assim com frequencia. Sumir com esse slide apaga o aviso do arquivo
        # sem erro e sem rastro: o aluno recebe material que ESCONDE aula sem
        # registro, exatamente o que o projeto proibe. Por isso so' suprime
        # pelos dois sinais explicitos acima — nunca por inferir do texto do
        # titulo (ex. checar " (cont.)" no titulo quebraria se um professor
        # escrevesse "(cont.)" no proprio titulo dele).
        if atuais or (secao_aberta and not continuacao_pendente):
            slides.append((titulo_atual, list(atuais)))
        continuacao_pendente = False

    for bloco in blocos:
        if isinstance(bloco, Titulo):
            fechar()
            titulo_atual = bloco.texto
            atuais = []
            secao_aberta = True
            continue

        if isinstance(bloco, Separador):
            fechar()
            titulo_atual = None
            atuais = []
            # `secao_aberta = False`, e nao True como no Titulo acima: um
            # separador NAO abre secao nenhuma, ele so' corta a anterior.
            #
            # A diferenca decide se um slide vazio nasce. O modelo escreve
            # "---" como REGUA VISUAL (entre a intro e o material, ou no fim
            # do texto), e o proximo bloco costuma ser um Titulo — que fecha
            # de novo, agora sem corpo nenhum. Com True, esse fechamento
            # passava no teste de "titulo legitimo sem corpo" e virava pagina
            # em branco: os tres materiais reais gerados em 09/08/2026 tinham
            # pelo menos uma.
            #
            # Suprimir aqui e' seguro porque Separador NAO CARREGA TEXTO —
            # nao ha informacao pra perder. Um Titulo carrega, e por isso
            # continua com True: "## Obs: aula sem registro" sem bullet
            # embaixo tem que virar slide (bloqueador de 08/08/2026).
            secao_aberta = False
            continue

        atuais.append(bloco)

        # Sem titulo guiando o corte, o limite e' menor: material corrido vira
        # um slide unico e ilegivel sem isso.
        teto = (
            MAXIMO_DE_BLOCOS_POR_SLIDE
            if titulo_atual
            else MAXIMO_DE_BLOCOS_SEM_TITULO
        )
        if len(atuais) >= teto:
            fechar()
            titulo_atual = f"{titulo_atual} (cont.)" if titulo_atual else None
            atuais = []
            continuacao_pendente = True

    fechar()
    return slides


def texto_do_bloco(bloco):
    """Item/Paragrafo -> a linha que vai pro slide, com bullet quando cabe.

    Um tipo NOVO de bloco em markdown.py tem que ESTOURAR aqui, nao sumir do
    slide em silencio: material do aluno perdendo conteudo e' o pior modo de
    falha desta feature, porque ninguem do outro lado tem como perceber.
    """
    if isinstance(bloco, Item):
        return f"• {bloco.texto}"
    if isinstance(bloco, Paragrafo):
        return bloco.texto
    raise TypeError(f"bloco de tipo inesperado no material: {type(bloco).__name__}")
