"""Leitura e escrita do banco de questoes (27/09/2026).

Unica porta pras tabelas questoes/questao_assuntos/questao_imagens: o
importador grava por aqui, a ferramenta do Cup AI busca por aqui, e a
exportacao le por aqui. NENHUMA funcao deste modulo chama IA.
"""

import json
import re
from datetime import datetime

from cupcam.persistencia.banco import get_connection, inicializar_banco
from cupcam.questoes import assuntos as vocabulario

_NOMES_DOS_VESTIBULARES = {"enem": "ENEM", "fuvest": "Fuvest", "unicamp": "Unicamp"}
_MARCADOR = re.compile(r"\[\[imagem:\d+\]\]")
_MARCACAO = re.compile(r"(\*\*|__|\*|_|`|#+\s)")
_ESCAPE = re.compile(r"\\([\[\]*_#()\-.!])")


def _agora():
    return datetime.now().isoformat(timespec="seconds")


def rotulo_da_fonte(vestibular, ano, numero):
    return f"{_NOMES_DOS_VESTIBULARES.get(vestibular, vestibular)} {ano} · Questão {numero}"


def trecho(enunciado, limite=280):
    """Comeco do enunciado pro cartao e pro modelo: sem marcador de imagem nem markdown."""
    # Primeiro desfaz o escape do enem.dev ("\[" -> "["), depois tira markdown.
    limpo = _ESCAPE.sub(r"\1", _MARCADOR.sub(" ", enunciado or ""))
    limpo = _MARCACAO.sub("", limpo)
    limpo = re.sub(r"\s+", " ", limpo).strip()
    return limpo if len(limpo) <= limite else limpo[: limite - 1].rstrip() + "…"


def gravar_imagem(dados, tipo):
    inicializar_banco()
    with get_connection() as conn:
        return conn.execute(
            "INSERT INTO questao_imagens (bytes, tipo) VALUES (?, ?)", (dados, tipo)
        ).lastrowid


def apagar_imagens(ids):
    """Apaga imagens pelo id. Usado pelo importador pra desfazer imagem orfa

    (gravada antes da questao ser descartada na conversao) -- sem isto o banco
    acumularia bytes de imagem sem dono, nunca referenciados por questao nenhuma.
    """
    if not ids:
        return
    inicializar_banco()
    with get_connection() as conn:
        placeholders = ','.join('?' * len(ids))
        conn.execute(f"DELETE FROM questao_imagens WHERE id IN ({placeholders})", list(ids))


def existe_questao(vestibular, ano, numero):
    inicializar_banco()
    with get_connection() as conn:
        return conn.execute(
            "SELECT 1 FROM questoes WHERE vestibular = ? AND ano = ? AND numero = ?",
            (vestibular, ano, numero),
        ).fetchone() is not None


def gravar_questao(q):
    """Grava a questao e liga as imagens a ela. None se ja' existia (idempotente)."""
    inicializar_banco()
    with get_connection() as conn:
        # Verifica existencia dentro da mesma conexao
        if conn.execute(
            "SELECT 1 FROM questoes WHERE vestibular = ? AND ano = ? AND numero = ?",
            (q["vestibular"], q["ano"], q["numero"]),
        ).fetchone() is not None:
            return None

        questao_id = conn.execute(
            "INSERT INTO questoes (vestibular, ano, numero, area, materia, enunciado, "
            "alternativas, gabarito, fonte_dataset, importada_em) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                q["vestibular"], q["ano"], q["numero"], q.get("area"), q.get("materia"),
                q["enunciado"], json.dumps(q["alternativas"], ensure_ascii=False),
                q["gabarito"], q["fonte_dataset"], _agora(),
            ),
        ).lastrowid

        # Linga todas as imagens de uma vez, se houver
        imagem_ids = q.get("imagem_ids", [])
        if imagem_ids:
            placeholders = ','.join('?' * len(imagem_ids))
            conn.execute(
                f"UPDATE questao_imagens SET questao_id = ? WHERE id IN ({placeholders})",
                (questao_id, *imagem_ids)
            )
    return questao_id


def questoes_sem_etiqueta(limite, materia=None):
    inicializar_banco()
    sql = ("SELECT id, vestibular, ano, numero, area, materia, enunciado, alternativas "
           "FROM questoes WHERE etiquetada_em IS NULL")
    parametros = []
    if materia:
        sql += " AND materia = ?"
        parametros.append(vocabulario.materia_valida(materia) or materia)
    sql += " ORDER BY id LIMIT ?"
    parametros.append(limite)
    with get_connection() as conn:
        linhas = conn.execute(sql, parametros).fetchall()
    return [{**dict(l), "alternativas": json.loads(l["alternativas"])} for l in linhas]


def gravar_etiquetas(questao_id, materia, nomes):
    """Grava materia + 1..3 assuntos. So' aceita nome da lista fixa (ValueError)."""
    oficial = vocabulario.materia_valida(materia)
    if oficial is None:
        raise ValueError(f"materia fora da lista: {materia!r}")
    validos = []
    for nome in nomes:
        assunto = vocabulario.assunto_valido(oficial, nome)
        if assunto is None:
            raise ValueError(f"assunto fora da lista de {oficial}: {nome!r}")
        if assunto not in validos:
            validos.append(assunto)
    if not 1 <= len(validos) <= 3:
        raise ValueError("a questao precisa de 1 a 3 assuntos")
    inicializar_banco()
    with get_connection() as conn:
        conn.execute("DELETE FROM questao_assuntos WHERE questao_id = ?", (questao_id,))
        for assunto in validos:
            conn.execute(
                "INSERT INTO questao_assuntos (questao_id, assunto) VALUES (?, ?)",
                (questao_id, assunto),
            )
        conn.execute(
            "UPDATE questoes SET materia = ?, etiquetada_em = ? WHERE id = ?",
            (oficial, _agora(), questao_id),
        )


def total_etiquetadas():
    inicializar_banco()
    with get_connection() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS t FROM questoes WHERE etiquetada_em IS NOT NULL"
        ).fetchone()["t"]


def _nomes_oficiais(nomes, materia):
    """Traduz os nomes pedidos pro nome oficial. Sem materia, procura em todas."""
    materias = [vocabulario.materia_valida(materia)] if materia else list(vocabulario.MATERIAS)
    traduzidos, desconhecidos = [], []
    for nome in nomes:
        achado = next(
            (vocabulario.assunto_valido(m, nome) for m in materias if m and vocabulario.assunto_valido(m, nome)),
            None,
        )
        (traduzidos if achado else desconhecidos).append(achado or nome)
    return traduzidos, desconhecidos


def buscar_candidatas(nomes, materia=None, vestibulares=None, ano_de=None, ano_ate=None,
                      excluir_ids=(), limite=30):
    """Questoes etiquetadas com os assuntos pedidos. NUNCA chama IA.

    `assuntos_sem_questao` lista o que foi pedido e nao tem nenhuma questao
    (inclusive nome fora da lista fixa): e' o dado que obriga o Cup AI a DIZER
    ao professor o que ficou de fora, em vez de completar com outro assunto.
    """
    inicializar_banco()
    oficiais, desconhecidos = _nomes_oficiais(nomes, materia)
    if not oficiais:
        return {"candidatas": [], "assuntos_sem_questao": list(desconhecidos)}

    filtros = ["q.etiquetada_em IS NOT NULL",
               f"qa.assunto IN ({','.join('?' * len(oficiais))})"]
    parametros = list(oficiais)
    if materia and vocabulario.materia_valida(materia):
        filtros.append("q.materia = ?")
        parametros.append(vocabulario.materia_valida(materia))
    if vestibulares:
        filtros.append(f"q.vestibular IN ({','.join('?' * len(vestibulares))})")
        parametros.extend(vestibulares)
    if ano_de is not None:
        filtros.append("q.ano >= ?")
        parametros.append(ano_de)
    if ano_ate is not None:
        filtros.append("q.ano <= ?")
        parametros.append(ano_ate)
    if excluir_ids:
        filtros.append(f"q.id NOT IN ({','.join('?' * len(excluir_ids))})")
        parametros.extend(excluir_ids)

    sql = (
        "SELECT q.id, q.vestibular, q.ano, q.numero, q.materia, q.enunciado, "
        "COUNT(qa.assunto) AS em_comum, "
        "(SELECT COUNT(*) FROM questao_imagens i WHERE i.questao_id = q.id) AS imagens "
        "FROM questoes q JOIN questao_assuntos qa ON qa.questao_id = q.id "
        f"WHERE {' AND '.join(filtros)} GROUP BY q.id "
        "ORDER BY em_comum DESC, q.ano DESC, q.id LIMIT ?"
    )
    with get_connection() as conn:
        linhas = conn.execute(sql, [*parametros, limite]).fetchall()
        ids = [l["id"] for l in linhas]
        por_questao = {}
        if ids:
            for l in conn.execute(
                f"SELECT questao_id, assunto FROM questao_assuntos WHERE questao_id IN ({','.join('?' * len(ids))})",
                ids,
            ).fetchall():
                por_questao.setdefault(l["questao_id"], []).append(l["assunto"])
        # Aplica os mesmos filtros para encontrar quais assuntos tem questao
        com_questao_sql = (
            f"SELECT DISTINCT qa.assunto FROM questao_assuntos qa JOIN questoes q ON q.id = qa.questao_id "
            f"WHERE {' AND '.join(filtros)}"
        )
        com_questao = {
            l["assunto"] for l in conn.execute(com_questao_sql, parametros).fetchall()
        }

    candidatas = [
        {
            "id": l["id"],
            "fonte": rotulo_da_fonte(l["vestibular"], l["ano"], l["numero"]),
            "materia": l["materia"],
            "assuntos": sorted(por_questao.get(l["id"], [])),
            "trecho": trecho(l["enunciado"]),
            "tem_imagem": l["imagens"] > 0,
        }
        for l in linhas
    ]
    sem_questao = [n for n in oficiais if n not in com_questao] + list(desconhecidos)
    return {"candidatas": candidatas, "assuntos_sem_questao": sem_questao}


def questoes_por_id(ids):
    """Questoes completas, na ORDEM de `ids`. Id inexistente e' ignorado."""
    if not ids:
        return []
    inicializar_banco()
    with get_connection() as conn:
        linhas = conn.execute(
            f"SELECT * FROM questoes WHERE id IN ({','.join('?' * len(ids))})", list(ids)
        ).fetchall()
        imagens = {}
        for l in conn.execute(
            f"SELECT id, questao_id FROM questao_imagens WHERE questao_id IN ({','.join('?' * len(ids))}) ORDER BY id",
            list(ids),
        ).fetchall():
            imagens.setdefault(l["questao_id"], []).append(l["id"])
        assuntos = {}
        for l in conn.execute(
            f"SELECT questao_id, assunto FROM questao_assuntos WHERE questao_id IN ({','.join('?' * len(ids))})",
            list(ids),
        ).fetchall():
            assuntos.setdefault(l["questao_id"], []).append(l["assunto"])
    por_id = {
        l["id"]: {
            **dict(l),
            "alternativas": json.loads(l["alternativas"]),
            "imagem_ids": imagens.get(l["id"], []),
            "assuntos": sorted(assuntos.get(l["id"], [])),
            "fonte": rotulo_da_fonte(l["vestibular"], l["ano"], l["numero"]),
        }
        for l in linhas
    }
    return [por_id[i] for i in ids if i in por_id]


def imagem(imagem_id):
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT bytes, tipo FROM questao_imagens WHERE id = ?", (imagem_id,)
        ).fetchone()
    return {"bytes": bytes(linha["bytes"]), "tipo": linha["tipo"]} if linha else None
