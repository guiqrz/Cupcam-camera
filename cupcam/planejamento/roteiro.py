"""Valida o roteiro da aula que o Gemini escreveu (01/10/2026).

O retorno do modelo e' VALIDADO em codigo, nunca confiado — mesma regra de
campos.py. A trava principal: `etapa` e `minutos` de cada bloco vem do PLANO,
nunca do modelo. Plano e roteiro sao lidos lado a lado pelo professor; se o
modelo mudasse um tempo ou criasse uma etapa, os dois documentos se
contradiriam e nenhum dos dois seria confiavel.
"""

from cupcam.planejamento.campos import MAXIMO_DE_CARACTERES, MAXIMO_DE_ITENS

_LISTAS_DE_TEXTO = ("topicos", "falas", "exemplos")


class RoteiroVazioError(ValueError):
    """Nada aproveitavel: sem abertura, sem fechamento e nenhum bloco com conteudo."""


def _texto(valor):
    if not isinstance(valor, str):
        return ""
    return valor.strip()[:MAXIMO_DE_CARACTERES]


def _lista_de_textos(valor):
    if not isinstance(valor, list):
        return []
    limpos = [_texto(item) for item in valor]
    return [item for item in limpos if item][:MAXIMO_DE_ITENS]


def _pares(valor, chave, chave_da_resposta):
    """Lista de {chave, chave_da_resposta}; item sem `chave` sai, resposta vazia fica."""
    if not isinstance(valor, list):
        return []
    pares = []
    for item in valor:
        if not isinstance(item, dict):
            continue
        principal = _texto(item.get(chave))
        if principal:
            pares.append({chave: principal, chave_da_resposta: _texto(item.get(chave_da_resposta))})
    return pares[:MAXIMO_DE_ITENS]


def _bloco(bruto, etapa_do_plano):
    bruto = bruto if isinstance(bruto, dict) else {}
    bloco = {
        "etapa": etapa_do_plano.get("etapa") or "",
        "minutos": etapa_do_plano.get("minutos"),
    }
    for chave in _LISTAS_DE_TEXTO:
        bloco[chave] = _lista_de_textos(bruto.get(chave))
    bloco["perguntas"] = _pares(bruto.get("perguntas"), "pergunta", "resposta_esperada")
    bloco["duvidas_provaveis"] = _pares(bruto.get("duvidas_provaveis"), "duvida", "como_responder")
    return bloco


def bloco_tem_conteudo(bloco):
    """True se o bloco tem algo alem do titulo e dos minutos."""
    return any(bloco[chave] for chave in (*_LISTAS_DE_TEXTO, "perguntas", "duvidas_provaveis"))


def validar_roteiro(bruto, metodologia):
    """Roteiro cru do modelo -> roteiro normalizado, um bloco por etapa do plano."""
    if not isinstance(bruto, dict):
        raise RoteiroVazioError("o roteiro precisa ser um objeto")
    blocos_brutos = bruto.get("blocos") if isinstance(bruto.get("blocos"), list) else []
    blocos = [
        _bloco(blocos_brutos[i] if i < len(blocos_brutos) else None, etapa)
        for i, etapa in enumerate(metodologia)
    ]
    limpo = {
        "abertura": _texto(bruto.get("abertura")),
        "blocos": blocos,
        "fechamento": _texto(bruto.get("fechamento")),
    }
    if not limpo["abertura"] and not limpo["fechamento"] and not any(map(bloco_tem_conteudo, blocos)):
        raise RoteiroVazioError("o modelo não devolveu nada aproveitável")
    return limpo
