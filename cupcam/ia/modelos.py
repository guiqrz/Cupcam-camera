"""Lista curada dos modelos Gemini oferecidos ao professor.

FONTE UNICA: a tela monta o seletor a partir daqui e a validacao do PUT usa a
mesma lista — assim nao ha como a tela oferecer um modelo que o backend recusa.

IDs VERSIONADOS de proposito. Existe alias "-latest", mas fixar a versao faz a
troca ser uma decisao explicita, e nao uma surpresa no meio de uma aula.
Conferir em ai.google.dev/gemini-api/docs/models antes de mexer: a familia muda
rapido e modelo antigo e' desligado.
"""

MODELO_PADRAO = "gemini-3.5-flash-lite"

# Verificados com chamada real em 01/08/2026 contra a chave do projeto.
# gemini-2.5-flash-lite ficou de FORA: devolve 404 "no longer available to new
# users" — existe pra quem ja usava, nao pra conta nova.
MODELOS = [
    {
        "id": "gemini-3.5-flash-lite",
        "rotulo": "Flash-Lite 3.5",
        "descricao": "Padrão. Rápido e barato — dá conta de resumir e responder sobre a aula.",
    },
    {
        "id": "gemini-3.5-flash",
        "rotulo": "Flash 3.5",
        "descricao": "Respostas mais elaboradas. Custa cerca de 5× mais que o Flash-Lite.",
    },
    {
        "id": "gemini-3.1-flash-lite",
        "rotulo": "Flash-Lite 3.1",
        "descricao": "Geração anterior, mais barata ainda. Útil se a cota apertar.",
    },
]


def existe(modelo_id):
    """True se o id esta na lista curada."""
    return any(modelo["id"] == modelo_id for modelo in MODELOS)
