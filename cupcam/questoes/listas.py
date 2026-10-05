"""Listas de exercicios montadas pelo Cup AI a partir do banco de questoes (27/09/2026).

Unica porta pra tabela `listas_exercicios`. Cada chamada de
`montar_lista_de_exercicios` (ver cupcam/ia/ferramentas/exercicios.py) cria uma
lista NOVA -- desvio consciente da spec (sem `versao` nem `lista_id` no
parametro da ferramenta), decidido com o usuario em 27/09/2026: mais simples
que versionar, e cada lista fica presa a mensagem que a criou.

A validacao de ids mora aqui, e nao na ferramenta, porque `atualizar_questoes`
tambem precisa dela -- e ela vai ser chamada pela rota PATCH /listas/{id} (Task
9), sem passar pela IA, quando o professor tira uma questao pelo X no cartao.
"""

import json
from datetime import datetime

from cupcam.persistencia.banco import get_connection, inicializar_banco
from cupcam.questoes import repositorio

# Teto de questoes por lista (constraints.md: "maximo 30 por lista").
MAXIMO_DE_QUESTOES = 30

# Titulo vazio (ou so' espaco) vira este texto -- o cartao sempre tem algo pra
# mostrar, mesmo quando o professor nao pediu titulo nenhum.
_TITULO_PADRAO = "Lista de exercícios"

_TAMANHO_MAXIMO_DO_TITULO = 120


class IdsInvalidosError(ValueError):
    """Levantado quando `questao_ids` tem algo que nao pode ser gravado.

    `ids` carrega so' os ids RUINS (nao a lista inteira), pra ferramenta poder
    apontar exatamente o que o modelo tem que corrigir.
    """

    def __init__(self, ids, mensagem):
        super().__init__(mensagem)
        self.ids = list(ids)


def _agora():
    return datetime.now().isoformat(timespec="seconds")


def _titulo_valido(bruto):
    texto = str(bruto).strip() if bruto is not None else ""
    if not texto:
        return _TITULO_PADRAO
    return texto[:_TAMANHO_MAXIMO_DO_TITULO]


def _ids_fora_do_tipo(ids):
    """int positivo e' o unico tipo aceito. bool e' subclasse de int em Python
    e teria que ser barrado explicitamente, senao True vira 1 caladamente."""
    return [i for i in ids if isinstance(i, bool) or not isinstance(i, int) or i <= 0]


def _ids_duplicados(ids):
    vistos = set()
    duplicados = []
    for i in ids:
        if i in vistos and i not in duplicados:
            duplicados.append(i)
        vistos.add(i)
    return duplicados


def _validar_ids(questao_ids, minimo):
    """Confere os 4 requisitos, nesta ordem, e devolve a lista pronta pra gravar.

    A ordem importa: checar tipo antes de duplicata/existencia evita comparar
    string com int; checar duplicata e teto antes de bater no banco evita uma
    consulta desnecessaria quando o pedido ja' esta' errado por outro motivo.
    """
    ids = list(questao_ids or [])

    if len(ids) < minimo:
        raise IdsInvalidosError(
            [], "é preciso pelo menos 1 id de questão para montar a lista."
        )

    invalidos = _ids_fora_do_tipo(ids)
    if invalidos:
        raise IdsInvalidosError(
            invalidos,
            f"estes ids não são números inteiros positivos: {invalidos}.",
        )

    duplicados = _ids_duplicados(ids)
    if duplicados:
        raise IdsInvalidosError(
            duplicados,
            f"estes ids estão repetidos: {duplicados}. Cada id só pode "
            "aparecer uma vez na lista.",
        )

    if len(ids) > MAXIMO_DE_QUESTOES:
        raise IdsInvalidosError(
            ids, f"no máximo {MAXIMO_DE_QUESTOES} questões por lista (recebi {len(ids)})."
        )

    if ids:
        encontrados = {q["id"] for q in repositorio.questoes_por_id(ids)}
        inexistentes = [i for i in ids if i not in encontrados]
        if inexistentes:
            raise IdsInvalidosError(
                inexistentes,
                f"estes ids não existem no banco: {inexistentes}. Use só ids "
                "que buscar_questoes devolveu.",
            )

    return ids


def _linha_para_lista(linha):
    ids = json.loads(linha["questao_ids"])
    # questoes_por_id ja' devolve na ORDEM de `ids` e ignora id inexistente --
    # nao deveria acontecer (a validacao roda antes de gravar), mas se acontecer
    # (ex.: banco editado na mao) a lista so' fica menor, nunca quebra.
    completas = repositorio.questoes_por_id(ids)
    questoes = [
        {
            "numero": numero,
            "id": q["id"],
            "fonte": q["fonte"],
            "materia": q["materia"],
            "assuntos": q["assuntos"],
            "trecho": repositorio.trecho(q["enunciado"]),
        }
        for numero, q in enumerate(completas, start=1)
    ]
    return {
        "id": linha["id"],
        "conversa_id": linha["conversa_id"],
        "titulo": linha["titulo"],
        "questoes": questoes,
        "criada_em": linha["criada_em"],
        "atualizada_em": linha["atualizada_em"],
    }


def criar_lista(titulo, questao_ids, professor_id=None):
    """Cria uma lista NOVA. Exige pelo menos 1 id. Levanta IdsInvalidosError e
    nao grava nada se algum id for invalido."""
    ids = _validar_ids(questao_ids, minimo=1)
    titulo_final = _titulo_valido(titulo)
    agora = _agora()
    inicializar_banco()
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO listas_exercicios "
            "(conversa_id, titulo, questao_ids, criada_em, atualizada_em, professor_id) "
            "VALUES (NULL, ?, ?, ?, ?, ?)",
            (titulo_final, json.dumps(ids), agora, agora, professor_id),
        )
        return cursor.lastrowid


def buscar_lista(lista_id):
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT * FROM listas_exercicios WHERE id = ?", (lista_id,)
        ).fetchone()
    if linha is None:
        return None
    return _linha_para_lista(linha)


def atualizar_questoes(lista_id, questao_ids):
    """Grava uma lista NOVA de ids pra uma lista ja' existente. Aceita lista
    vazia -- e' o X tirando a ultima questao pelo cartao (spec §9)."""
    ids = _validar_ids(questao_ids, minimo=0)
    inicializar_banco()
    with get_connection() as conn:
        conn.execute(
            "UPDATE listas_exercicios SET questao_ids = ?, atualizada_em = ? "
            "WHERE id = ?",
            (json.dumps(ids), _agora(), lista_id),
        )
    return buscar_lista(lista_id)


def vincular_a_conversa(lista_id, conversa_id):
    """A ferramenta que cria a lista nao sabe em que conversa esta' -- quem
    grava o vinculo e' a rota do chat, depois que a resposta sai (ver spec §7)."""
    inicializar_banco()
    with get_connection() as conn:
        conn.execute(
            "UPDATE listas_exercicios SET conversa_id = ? WHERE id = ?",
            (conversa_id, lista_id),
        )
