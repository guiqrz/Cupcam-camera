"""
Estilos visuais para exportação de slides PDF.

Paletas extraídas dos templates reais escolhidos pelo professor em 08/08/2026:
- MODELO_1: colorido com fundo creme (verde + azul)
- MODELO_2: minimalista com duas cores (azul + branco)

Cores como tuplas RGB (formato nativo do fpdf2), não hex.
Sorteio determinístico: mesmo texto sempre gera o mesmo estilo via semente
derivada do hash do conteúdo, evitando que o professor veja material
regenerado com visual inconsistente.

Layout: página 16:9 (338,7 × 190,5 mm), mesma dimensão física do .pptx.
Tamanhos calibrados para legibilidade em slides: 32pt no título (cabe 1-2 linhas
com tópicos reais como "Herança genética e dominância completa"), 18pt no corpo
(97 caracteres/linha, dentro da faixa confortável de 45-90).
"""

from dataclasses import dataclass
import zlib

# Constantes de layout — iguais para ambos os modelos
# Calibradas contra pptx.py (que já resolveu o problema da página 16:9)
TAMANHO_TITULO = 32.0
TAMANHO_SUBTITULO = 20.0
TAMANHO_CORPO = 18.0
MARGEM = 20.0


@dataclass(frozen=True)
class Estilo:
    """
    Conjunto de estilos visuais para um slide.

    Atributos:
        nome: Identificador único do estilo (ex.: "Modelo 1", "Modelo 2").
        fundo: Cor de fundo em RGB (tupla).
        titulo_cor: Cor do título em RGB.
        texto_cor: Cor do texto do corpo em RGB.
        destaque: Cor de destaque/acentos em RGB.
        tamanho_titulo: Tamanho de fonte do título (pontos).
        tamanho_subtitulo: Tamanho de fonte do subtítulo (pontos).
        tamanho_corpo: Tamanho de fonte do corpo (pontos).
        margem: Margem padrão em mm.
    """
    nome: str
    fundo: tuple[int, int, int]
    titulo_cor: tuple[int, int, int]
    texto_cor: tuple[int, int, int]
    destaque: tuple[int, int, int]
    tamanho_titulo: float
    tamanho_subtitulo: float
    tamanho_corpo: float
    margem: float


# Cores extraídas dos templates .pptx do professor (08/08/2026)
# MODELO_1: template colorido, fundo creme com verde e azul
MODELO_1 = Estilo(
    nome="Modelo 1",
    fundo=(245, 245, 239),
    titulo_cor=(0, 92, 230),
    texto_cor=(0, 0, 0),
    destaque=(29, 113, 68),
    tamanho_titulo=TAMANHO_TITULO,
    tamanho_subtitulo=TAMANHO_SUBTITULO,
    tamanho_corpo=TAMANHO_CORPO,
    margem=MARGEM,
)

# Cores extraídas dos templates .pptx do professor (08/08/2026)
# MODELO_2: template minimalista, fundo creme com azul único
MODELO_2 = Estilo(
    nome="Modelo 2",
    fundo=(243, 240, 224),
    titulo_cor=(47, 71, 175),
    texto_cor=(0, 0, 0),
    destaque=(47, 71, 175),
    tamanho_titulo=TAMANHO_TITULO,
    tamanho_subtitulo=TAMANHO_SUBTITULO,
    tamanho_corpo=TAMANHO_CORPO,
    margem=MARGEM,
)


def escolher_estilo(texto: str) -> Estilo:
    """
    Sorteia um estilo com base no conteúdo do texto.

    A escolha é determinística: o mesmo texto sempre retorna o mesmo estilo,
    usando a semente derivada do hash CRC32 do conteúdo em UTF-8.
    Isso evita que o professor regenere material e veja estilos
    inconsistentes entre versões.

    Com material variado, ambos os modelos devem aparecer (~50% cada um).

    Args:
        texto: Conteúdo do material (markdown, título, etc).

    Returns:
        Uma das instâncias: MODELO_1 ou MODELO_2.
    """
    # Hash determinístico do texto em UTF-8
    hash_valor = zlib.crc32(texto.encode("utf-8")) & 0xffffffff

    # Sorteia entre os dois modelos
    indice = hash_valor % 2

    return MODELO_1 if indice == 0 else MODELO_2
