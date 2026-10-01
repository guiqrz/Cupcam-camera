"""Valida os campos do plano de aula que o Cup AI escreveu (29/09/2026).

O retorno do modelo e' VALIDADO em codigo, nunca confiado — mesma regra de
cupcam/ia/conteudo.py. Tipo errado vira vazio em vez de excecao: uma string
onde devia ter lista nao pode jogar fora o resto de um plano bom.

A unica recusa e' o plano sem objetivos E sem metodologia: sem os dois nao ha
nada util pra gravar nem pra baixar.
"""

import re

BASES = ("onde_parou", "engajamento", "transcricao")

# Como cada base aparece pro professor (cartao e arquivo).
ROTULO_DA_BASE = {
    "onde_parou": "Onde a turma parou",
    "engajamento": "Engajamento da turma",
    "transcricao": "Suas últimas aulas",
}

MAXIMO_DE_ITENS = 8
MAXIMO_DE_ETAPAS = 20
MAXIMO_DE_CARACTERES = 2000
MINUTOS_MINIMO, MINUTOS_MAXIMO = 1, 240

# Formato oficial, so' com os componentes/areas que EXISTEM na BNCC:
# - Fundamental: EF + 2 digitos (ano ou bloco) + componente + 2 digitos
#   (EF09CI07). Componentes: LP, AR, EF, LI, MA, CI, GE, HI, ER.
# - Medio: EM13 + area + 3 digitos (EM13CNT202), areas CNT, CHS, LGG, MAT;
#   Lingua Portuguesa tem formato proprio, EM13LP + 2 digitos (EM13LP01).
# A lista de areas entrou em 01/10/2026: o Gemini real gerou EM13BIO303 (BIO
# nao e' area — biologia e' CNT), e so' com o formato o codigo passava.
# Ainda assim, codigo valido NAO prova que a habilidade existe — risco
# assumido pelo usuario em 29/09/2026, por isso o aviso fixo no arquivo.
_FORMATO_BNCC = re.compile(
    r"^(EF\d{2}(LP|AR|EF|LI|MA|CI|GE|HI|ER)\d{2}"
    r"|EM13(CNT|CHS|LGG|MAT)\d{3}"
    r"|EM13LP\d{2})$"
)


class CamposInvalidosError(ValueError):
    """Plano sem nada aproveitavel (sem objetivos e sem metodologia)."""


def _texto(valor):
    if not isinstance(valor, str):
        return ""
    return valor.strip()[:MAXIMO_DE_CARACTERES]


def _lista_de_textos(valor):
    if not isinstance(valor, list):
        return []
    limpos = [_texto(item) for item in valor]
    return [item for item in limpos if item][:MAXIMO_DE_ITENS]


def _minutos(valor):
    # bool e' subclasse de int: True nao pode virar 1 minuto calado.
    if isinstance(valor, bool) or not isinstance(valor, int):
        return None
    return valor if MINUTOS_MINIMO <= valor <= MINUTOS_MAXIMO else None


def _metodologia(valor):
    if not isinstance(valor, list):
        return []
    etapas = []
    for item in valor:
        if not isinstance(item, dict):
            continue
        etapa, descricao = _texto(item.get("etapa")), _texto(item.get("descricao"))
        if not etapa and not descricao:
            continue
        etapas.append({"etapa": etapa, "minutos": _minutos(item.get("minutos")), "descricao": descricao})
    return etapas[:MAXIMO_DE_ETAPAS]


def _habilidades(valor):
    """Devolve (validas, descartadas)."""
    if not isinstance(valor, list):
        return [], 0
    validas, descartadas = [], 0
    for item in valor:
        codigo = item.get("codigo") if isinstance(item, dict) else None
        codigo = codigo.strip().upper() if isinstance(codigo, str) else ""
        if not _FORMATO_BNCC.match(codigo):
            descartadas += 1
            continue
        validas.append({"codigo": codigo, "descricao": _texto(item.get("descricao"))})
    return validas[:MAXIMO_DE_ITENS], descartadas


def _recomendacoes(valor):
    if not isinstance(valor, list):
        return []
    limpas = []
    for item in valor:
        if not isinstance(item, dict):
            continue
        texto, base = _texto(item.get("texto")), item.get("base")
        if texto and base in BASES:
            limpas.append({"texto": texto, "base": base})
    return limpas[:MAXIMO_DE_ITENS]


def validar_campos(bruto):
    """Campos crus do modelo -> (campos normalizados, BNCC descartadas)."""
    if not isinstance(bruto, dict):
        raise CamposInvalidosError("os campos do plano precisam ser um objeto")
    habilidades, descartadas = _habilidades(bruto.get("habilidades_bncc"))
    limpos = {
        "objetivos": _lista_de_textos(bruto.get("objetivos")),
        "habilidades_bncc": habilidades,
        "conteudos": _lista_de_textos(bruto.get("conteudos")),
        "metodologia": _metodologia(bruto.get("metodologia")),
        "recursos": _lista_de_textos(bruto.get("recursos")),
        "avaliacao": _texto(bruto.get("avaliacao")),
        "recomendacoes": _recomendacoes(bruto.get("recomendacoes")),
    }
    if not limpos["objetivos"] and not limpos["metodologia"]:
        raise CamposInvalidosError("o plano precisa de objetivos ou de metodologia")
    return limpos, descartadas


def minutos_totais(campos):
    """Soma dos minutos validos da metodologia (0 se nenhuma etapa tem tempo)."""
    return sum(e["minutos"] for e in campos.get("metodologia", []) if e.get("minutos"))
