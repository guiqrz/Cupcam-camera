"""Lista FIXA de materias e assuntos do banco de questoes (27/09/2026).

E' a unica fonte de nomes: a etiquetagem so' aceita assunto daqui e a busca so'
procura assunto daqui. Um vocabulario fechado e' o que faz "funcao quadratica"
na boca do professor e "parabola" no enunciado caírem no MESMO balde -- quem
traduz pro nome oficial e' o modelo, com esta lista na frente
(ferramenta listar_assuntos).

Mudar um nome aqui exige reetiquetar as questoes daquela materia
(tools/importar_questoes.py --reetiquetar --materia X).
"""

import re
import unicodedata

ASSUNTOS = {
    "Matemática": (
        "Conjuntos", "Razão e proporção", "Porcentagem", "Matemática financeira",
        "Função do 1º grau", "Função do 2º grau", "Função exponencial", "Logaritmo",
        "Progressões (PA e PG)", "Sequências e padrões", "Análise combinatória",
        "Probabilidade", "Estatística", "Leitura de gráficos e tabelas",
        "Geometria plana", "Geometria espacial", "Geometria analítica",
        "Trigonometria", "Semelhança de triângulos", "Escalas", "Unidades de medida",
        "Matrizes e determinantes", "Sistemas lineares", "Números complexos",
        "Polinômios", "Equações e inequações",
    ),
    "Física": (
        "Cinemática", "Leis de Newton", "Trabalho e energia", "Quantidade de movimento",
        "Gravitação", "Hidrostática", "Termologia", "Calorimetria", "Termodinâmica",
        "Óptica geométrica", "Ondulatória", "Acústica", "Eletrostática",
        "Eletrodinâmica", "Circuitos elétricos", "Magnetismo",
        "Indução eletromagnética", "Física moderna", "Energia e matriz energética",
    ),
    "Química": (
        "Estrutura atômica", "Tabela periódica", "Ligações químicas",
        "Funções inorgânicas", "Reações químicas", "Estequiometria", "Soluções",
        "Propriedades coligativas", "Termoquímica", "Cinética química",
        "Equilíbrio químico", "pH e pOH", "Eletroquímica", "Radioatividade",
        "Química orgânica: funções", "Química orgânica: reações", "Isomeria",
        "Polímeros", "Química ambiental", "Separação de misturas",
    ),
    "Biologia": (
        "Citologia", "Bioquímica", "Metabolismo energético", "Genética",
        "Biotecnologia", "Evolução", "Ecologia", "Ciclos biogeoquímicos",
        "Botânica", "Zoologia", "Fisiologia humana", "Imunologia",
        "Doenças e saúde pública", "Embriologia", "Histologia", "Reprodução",
        "Microbiologia e vírus", "Impactos ambientais",
    ),
    "História": (
        "Antiguidade", "Idade Média", "Renascimento e Reforma", "Expansão marítima",
        "Absolutismo e Iluminismo", "Revoluções burguesas", "Revolução Industrial",
        "Imperialismo", "Primeira Guerra Mundial", "Entreguerras e totalitarismos",
        "Segunda Guerra Mundial", "Guerra Fria", "Brasil Colônia", "Brasil Império",
        "Escravidão e abolição", "República Velha", "Era Vargas",
        "Ditadura militar", "Redemocratização", "História da África",
        "Povos indígenas", "Movimentos sociais",
    ),
    "Geografia": (
        "Cartografia", "Geologia e relevo", "Clima", "Hidrografia", "Vegetação e biomas",
        "Questões ambientais", "População", "Urbanização", "Agricultura e questão agrária",
        "Indústria", "Energia", "Transportes", "Globalização", "Geopolítica",
        "Blocos econômicos", "Regionalização do Brasil", "Espaço agrário brasileiro",
        "Recursos hídricos",
    ),
    "Filosofia": (
        "Filosofia antiga", "Filosofia medieval", "Filosofia moderna", "Iluminismo",
        "Filosofia contemporânea", "Ética", "Política", "Teoria do conhecimento",
        "Lógica", "Estética", "Existencialismo", "Filosofia da ciência",
        "Contratualismo", "Mito e razão", "Liberdade e determinismo",
    ),
    "Sociologia": (
        "Clássicos da sociologia", "Cultura", "Trabalho", "Desigualdade social",
        "Estado e poder", "Cidadania e direitos", "Movimentos sociais",
        "Indústria cultural", "Violência", "Gênero", "Relações étnico-raciais",
        "Globalização", "Religião", "Instituições sociais", "Meios de comunicação",
    ),
    "Português": (
        "Interpretação de texto", "Gêneros textuais", "Funções da linguagem",
        "Variação linguística", "Coesão e coerência", "Figuras de linguagem",
        "Semântica", "Morfologia", "Sintaxe", "Pontuação", "Concordância",
        "Regência", "Intertextualidade", "Argumentação", "Linguagem verbal e não verbal",
        "Tecnologias da comunicação",
    ),
    "Literatura": (
        "Trovadorismo e Humanismo", "Classicismo", "Barroco", "Arcadismo",
        "Romantismo", "Realismo e Naturalismo", "Parnasianismo", "Simbolismo",
        "Pré-Modernismo", "Modernismo", "Literatura contemporânea",
        "Gêneros literários", "Poesia", "Literatura africana e afro-brasileira",
        "Análise de obras",
    ),
    "Inglês": (
        "Interpretação de texto", "Vocabulário em contexto", "Gramática em contexto",
        "Gêneros textuais", "Tirinhas e charges", "Canções e poemas",
        "Textos jornalísticos", "Textos científicos", "Publicidade",
        "Intenção do autor", "Inferência", "Referência textual", "Falsos cognatos",
        "Tempos verbais", "Conectivos",
    ),
    "Espanhol": (
        "Interpretação de texto", "Vocabulário em contexto", "Gramática em contexto",
        "Gêneros textuais", "Tirinhas e charges", "Canções e poemas",
        "Textos jornalísticos", "Publicidade", "Intenção do autor", "Inferência",
        "Referência textual", "Falsos cognatos", "Tempos verbais", "Conectivos",
        "Cultura hispânica",
    ),
    "Artes": (
        "Arte pré-histórica e antiga", "Arte medieval", "Renascimento",
        "Barroco", "Arte moderna", "Vanguardas europeias", "Arte contemporânea",
        "Arte brasileira", "Arte indígena e afro-brasileira", "Música",
        "Teatro", "Dança", "Cinema e fotografia", "Patrimônio cultural",
        "Linguagem visual",
    ),
}

MATERIAS = tuple(ASSUNTOS)

# Rotulos do campo `subject` do BLUEX (em ingles) -> materia oficial daqui.
# Rotulo desconhecido nao e' adivinhado: a questao entra sem materia e a
# etiquetagem decide.
MATERIA_BLUEX = {
    "mathematics": "Matemática",
    "physics": "Física",
    "chemistry": "Química",
    "biology": "Biologia",
    "history": "História",
    "geography": "Geografia",
    "philosophy": "Filosofia",
    "sociology": "Sociologia",
    "portuguese": "Português",
    "literature": "Literatura",
    "english": "Inglês",
    "spanish": "Espanhol",
    "arts": "Artes",
}


def normalizar(texto):
    """Minusculo, sem acento, sem pontuacao e com espacos colapsados.

    "Função do 2º grau" e "funcao do 2o grau" viram a mesma chave: o modelo e o
    professor escrevem das duas formas.
    """
    sem_acento = unicodedata.normalize("NFKD", (texto or "").replace("º", "o").replace("ª", "a"))
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", sem_acento.lower()).strip()


_MATERIA_POR_CHAVE = {normalizar(m): m for m in MATERIAS}
_ASSUNTO_POR_CHAVE = {
    materia: {normalizar(a): a for a in lista} for materia, lista in ASSUNTOS.items()
}


def materia_valida(nome):
    return _MATERIA_POR_CHAVE.get(normalizar(nome))


def assunto_valido(materia, nome):
    oficial = materia_valida(materia)
    if oficial is None:
        return None
    return _ASSUNTO_POR_CHAVE[oficial].get(normalizar(nome))


def assuntos_da_materia(materia):
    oficial = materia_valida(materia)
    return ASSUNTOS[oficial] if oficial else ()
