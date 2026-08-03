"""Pecas compartilhadas pelas ferramentas do Cup AI.

Existe pra o portao de confirmacao e a normalizacao de campo nao serem
reescritos em cada modulo de ferramenta: tres copias de "nunca gravar sem
confirmar" sao tres lugares onde a trava pode ser afrouxada por engano.
"""

from cupcam.persistencia.banco import get_connection

# Campos que o professor PRECISA fornecer. Nenhum deles tem default nem e'
# deduzido: e' o contrato de "a IA nao inventa dado de aluno".
_CAMPOS_OBRIGATORIOS = ("ra", "nome", "turma")


def _texto(valor):
    """Normaliza um campo vindo do modelo: str limpa, ou "" se ausente/vazio.

    Fala transcrita costuma trazer espaco sobrando, e o modelo as vezes manda
    None ou numero no lugar de string. String vazia (ou so' espaco) e' tratada
    como campo FALTANDO, nao como valor.
    """
    if valor is None:
        return ""
    return str(valor).strip()


def _buscar_turma_por_nome(nome):
    """turma_id pelo nome, sem diferenciar maiuscula. None se nao existir.

    Case-insensitive porque o professor fala "3a" e a turma esta cadastrada como
    "3A" — recusar por causa disso seria pedantismo, nao seguranca.
    """
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id FROM turmas WHERE lower(nome) = lower(?)", (nome,)
        ).fetchone()
    return linha["id"] if linha else None


def _achar_anexo(nome_pedido, anexos):
    """Acha o anexo pelo nome do arquivo, sem diferenciar maiuscula.

    A IA copia o nome do jeito que leu ("ANA.JPG" vs "ana.jpg"), e reprovar por
    causa disso seria pedantismo. None quando nao existe — e' o caso de a IA ter
    inventado um anexo que o professor nao mandou.
    """
    alvo = nome_pedido.lower()
    for anexo in anexos or []:
        if _texto(anexo.get("nome")).lower() == alvo:
            return anexo
    return None
