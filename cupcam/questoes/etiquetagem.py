"""Etiquetagem das questoes por assunto (27/09/2026).

Roda UMA vez, na importacao (tools/importar_questoes.py). A etiqueta so' serve
pra BUSCAR: o que vai pro aluno e' sempre o enunciado original, entao um erro
aqui vira no maximo uma questao fora do assunto no cartao -- que o professor
ve e tira antes de baixar. Mesmo assim, o modelo so' pode escolher nomes da
lista fixa (cupcam/questoes/assuntos.py): nome fora dela e' descartado.
"""

import json
import re

from cupcam.questoes import assuntos as vocabulario
from cupcam.questoes.repositorio import trecho

TAMANHO_DO_LOTE = 20
MAXIMO_DE_ASSUNTOS = 3


def montar_prompt(lote):
    lista = "\n".join(
        f"- {materia}: " + "; ".join(nomes) for materia, nomes in vocabulario.ASSUNTOS.items()
    )
    questoes = "\n\n".join(
        f'"{q["id"]}" (area: {q.get("area") or "?"}; materia sugerida: {q.get("materia") or "?"}): '
        f'{trecho(q["enunciado"], 1200)}'
        for q in lote
    )
    return (
        "Classifique cada questao de vestibular abaixo em UMA materia e de 1 a 3 assuntos.\n"
        "Use APENAS nomes desta lista, escritos exatamente como estao:\n"
        f"{lista}\n\n"
        "Responda SO' com um objeto JSON: "
        '{"<id>": {"materia": "...", "assuntos": ["..."]}}. '
        "Se nao souber classificar uma questao, deixe-a fora do JSON.\n\n"
        f"Questoes:\n{questoes}"
    )


def interpretar_resposta(texto, lote):
    corpo = re.search(r"\{.*\}", texto or "", re.S)
    if corpo is None:
        return {}
    try:
        dados = json.loads(corpo.group(0))
    except json.JSONDecodeError:
        return {}
    if not isinstance(dados, dict):
        return {}

    ids_do_lote = {q["id"] for q in lote}
    resultado = {}
    for chave, valor in dados.items():
        try:
            questao_id = int(chave)
        except (TypeError, ValueError):
            continue
        if questao_id not in ids_do_lote or not isinstance(valor, dict):
            continue
        materia = vocabulario.materia_valida(str(valor.get("materia") or ""))
        if materia is None:
            continue
        validos = []
        for nome in valor.get("assuntos") or []:
            oficial = vocabulario.assunto_valido(materia, str(nome))
            if oficial and oficial not in validos:
                validos.append(oficial)
        if validos:
            resultado[questao_id] = {"materia": materia, "assuntos": validos[:MAXIMO_DE_ASSUNTOS]}
    return resultado
