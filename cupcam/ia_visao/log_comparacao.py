"""Uma linha JSON por analise: o que o sistema local disse x o que a IA disse.

Existe pra fase B ser decidida com numero, nao com impressao: depois de um teste,
um script simula "como seria o relatorio se a IA corrigisse o local" em cima
deste arquivo. Por isso a hora e' a da FOTO.

So' texto. Nunca imagem, nome, RA nem o `motivo` (texto livre do modelo que pode
descrever a pessoa — ele aparece so' na tela). O `indice` vale dentro de UMA
analise e nao identifica ninguem entre analises.
"""

import json
import logging
from datetime import datetime

from cupcam.config import IA_VISAO_MODELO

logger = logging.getLogger("cupcam")


def montar_linha(veredito, rotulos_locais, modelo=IA_VISAO_MODELO):
    pessoas = []
    for indice in range(len(veredito.caixas)):
        item = veredito.itens[indice] if indice < len(veredito.itens) else None
        local = rotulos_locais[indice] if indice < len(rotulos_locais) else None
        pessoas.append(
            {
                "indice": indice,
                "local": local,
                "ia": item["acao"] if item else None,
                "atento": item["atento"] if item else None,
            }
        )
    return {
        "hora_da_foto": round(veredito.hora_da_foto, 3),
        "hora": datetime.fromtimestamp(veredito.hora_da_foto).isoformat(timespec="seconds"),
        "modelo": modelo,
        "latencia_s": round(veredito.latencia_s, 2),
        "tokens_entrada": veredito.tokens_entrada,
        "tokens_saida": veredito.tokens_saida,
        "erro": veredito.erro,
        "pessoas": pessoas,
    }


def registrar(veredito, rotulos_locais, caminho):
    """Acrescenta a linha. Falha de disco vira aviso: o log e' pra medir depois,
    e perder uma linha nunca pode parar a camera."""
    try:
        with open(caminho, "a", encoding="utf-8") as arquivo:
            arquivo.write(json.dumps(montar_linha(veredito, rotulos_locais), ensure_ascii=False) + "\n")
    except OSError as erro:
        logger.warning(f"[ia-visao] nao consegui gravar o log de comparacao: {erro!r}")
