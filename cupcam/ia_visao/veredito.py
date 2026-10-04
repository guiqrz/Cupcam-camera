"""O que a IA de visao devolve por analise, e o vocabulario fechado de acoes."""

from dataclasses import dataclass

# Lista fechada: acao fora dela e' tratada como resposta invalida pra aquela
# pessoa. Validada na prova de 05/10 (cupcam-experimentos/scb/prova_gemini.py).
ACOES = (
    "escrevendo",
    "lendo",
    "mao_levantada",
    "usando_celular",
    "conversando",
    "olhando_para_frente",
    "olhando_para_cima",
    "cabeca_baixa_sem_material",
    "olhando_para_o_lado",
    "dormindo",
)

ERRO_TIMEOUT = "timeout"
ERRO_INDISPONIVEL = "indisponivel"  # 5xx: servidor cheio (503) ou gateway (504)
ERRO_LIMITE = "limite"  # 429: cota do plano gratis
ERRO_RESPOSTA_INVALIDA = "resposta_invalida"
ERRO_FALHA = "falha"


@dataclass(frozen=True)
class Veredito:
    """Resultado de UMA analise.

    `hora_da_foto` e' o time.time() de quando o frame foi copiado, nao de quando
    a resposta chegou: a fase B vai usar isso pra corrigir os segundos passados.
    `itens` anda alinhado a `caixas`; item None = a IA nao respondeu direito
    sobre aquela pessoa.
    """

    hora_da_foto: float
    caixas: tuple
    itens: tuple
    latencia_s: float = 0.0
    tokens_entrada: int = 0
    tokens_saida: int = 0
    erro: str | None = None
