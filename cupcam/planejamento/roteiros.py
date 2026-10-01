"""Roteiros da aula (01/10/2026). Unica porta pra `roteiros_de_aula`.

Um roteiro por plano. `salvar_roteiro` substitui o anterior, e por isso so'
e' chamado com um roteiro JA validado: se a geracao nova falhar, o antigo
continua la' (o professor nunca fica sem nada por um clique em "gerar de novo").
"""

import json
from datetime import datetime

from cupcam.persistencia.banco import get_connection, inicializar_banco


def salvar_roteiro(plano_id, conteudo, modelo):
    inicializar_banco()
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO roteiros_de_aula (plano_id, conteudo_json, modelo, gerado_em) "
            "VALUES (?, ?, ?, ?)",
            (plano_id, json.dumps(conteudo, ensure_ascii=False), modelo,
             datetime.now().isoformat(timespec="seconds")),
        )


def buscar_roteiro(plano_id):
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT plano_id, conteudo_json, modelo, gerado_em FROM roteiros_de_aula WHERE plano_id = ?",
            (plano_id,),
        ).fetchone()
    if linha is None:
        return None
    resultado = dict(linha)
    resultado["conteudo"] = json.loads(resultado.pop("conteudo_json"))
    return resultado
