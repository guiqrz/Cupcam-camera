"""Ferramentas do Cup AI pra lista de exercicios (27/09/2026).

Mesmo principio de material.py (ver docstring de la): as duas de LEITURA
(listar_assuntos, buscar_questoes) nunca chamam IA, so' leem o banco de
questoes. `montar_lista_de_exercicios` tambem nao escreve questao nenhuma --
so' grava os ids que `buscar_questoes` ja devolveu, validados por
cupcam.questoes.listas.

POR QUE A TRAVA AQUI E' A MAIS DURA DO PROJETO
------------------------------------------------
Igual ao material pro aluno: a lista sai do app e vai pro aluno resolver. Um
"assunto sem questao" escondido vira uma lista incompleta que o professor so'
percebe na hora da prova. Por isso `assuntos_sem_questao` e' sempre devolvido
(nunca omitido) e a descricao da ferramenta manda o modelo DECLARAR isso ao
professor, nunca completar com questao de outro assunto sem avisar.
"""

from cupcam.gestao import escopo as esc
from cupcam.ia.ferramentas._comum import _texto
from cupcam.questoes import assuntos as vocabulario
from cupcam.questoes import listas, repositorio

# Padrao e teto de `quantidade` em buscar_questoes (constraints.md).
_QUANTIDADE_PADRAO = 10
MAXIMO_DE_QUESTOES = listas.MAXIMO_DE_QUESTOES


def _listar_assuntos(argumentos):
    materia = _texto(argumentos.get("materia"))
    oficial = vocabulario.materia_valida(materia) if materia else None
    if oficial is None:
        return {
            "ok": False,
            "erro": (
                f"matéria {materia!r} não está na lista fixa."
                if materia
                else "informe a matéria."
            ),
            "materias_validas": list(vocabulario.MATERIAS),
        }
    return {
        "ok": True,
        "materia": oficial,
        "assuntos": list(vocabulario.assuntos_da_materia(oficial)),
    }


def _quantidade_valida(argumentos):
    """(quantidade, aviso). Invalida vira o padrao (sem aviso); acima do teto
    corta no teto E avisa -- o professor precisa saber que recebeu menos do
    que pediu."""
    bruto = argumentos.get("quantidade")
    if isinstance(bruto, bool) or not isinstance(bruto, int) or bruto < 1:
        return _QUANTIDADE_PADRAO, None
    if bruto > MAXIMO_DE_QUESTOES:
        return MAXIMO_DE_QUESTOES, (
            f"o máximo é {MAXIMO_DE_QUESTOES} questões por lista; busquei "
            f"{MAXIMO_DE_QUESTOES}."
        )
    return bruto, None


def _lista_de_strings(valor):
    """Lista de strings nao vazias, ou None se `valor` nao for uma lista usavel."""
    if not isinstance(valor, (list, tuple)):
        return None
    limpos = [str(item).strip() for item in valor if str(item or "").strip()]
    return limpos or None


def _lista_de_ids(valor):
    if not isinstance(valor, (list, tuple)):
        return ()
    return [i for i in valor if isinstance(i, int) and not isinstance(i, bool)]


def _ano_valido(valor):
    if isinstance(valor, bool) or not isinstance(valor, int):
        return None
    return valor


def _buscar_questoes(argumentos):
    assuntos_pedidos = _lista_de_strings(argumentos.get("assuntos"))
    if not assuntos_pedidos:
        return {
            "ok": False,
            "erro": "informe ao menos um assunto (use listar_assuntos para ver os nomes).",
        }

    quantidade, aviso = _quantidade_valida(argumentos)

    if repositorio.total_etiquetadas() == 0:
        return {
            "ok": True,
            "candidatas": [],
            "assuntos_sem_questao": assuntos_pedidos,
            "aviso": "o banco de questões ainda não foi carregado.",
        }

    materia = _texto(argumentos.get("materia")) or None
    vestibulares = _lista_de_strings(argumentos.get("vestibulares"))
    limite = min(3 * quantidade, 60)

    resultado = repositorio.buscar_candidatas(
        assuntos_pedidos,
        materia=materia,
        vestibulares=vestibulares,
        ano_de=_ano_valido(argumentos.get("ano_de")),
        ano_ate=_ano_valido(argumentos.get("ano_ate")),
        excluir_ids=_lista_de_ids(argumentos.get("excluir_ids")),
        limite=limite,
    )

    resposta = {
        "ok": True,
        "candidatas": resultado["candidatas"],
        "assuntos_sem_questao": resultado["assuntos_sem_questao"],
    }
    if aviso:
        resposta["aviso"] = aviso
    return resposta


def _montar_lista_de_exercicios(argumentos):
    questao_ids = argumentos.get("questao_ids")
    if not isinstance(questao_ids, (list, tuple)) or not questao_ids:
        return {
            "ok": False,
            "erro": (
                "informe questao_ids: os ids que buscar_questoes devolveu "
                "(pelo menos 1)."
            ),
        }

    try:
        lista_id = listas.criar_lista(
            argumentos.get("titulo"), list(questao_ids), professor_id=esc.dono_para_gravar()
        )
    except listas.IdsInvalidosError as erro:
        return {"ok": False, "erro": str(erro)}

    lista = listas.buscar_lista(lista_id)
    return {
        "ok": True,
        "lista_id": lista["id"],
        "titulo": lista["titulo"],
        "questoes": lista["questoes"],
    }
