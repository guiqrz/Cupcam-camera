"""CRUD das conversas do Cup AI.

Uma conversa e' uma thread de perguntas e respostas do professor. O historico
COMPLETO fica no banco (e' o registro dele), mas so' uma janela das mensagens
mais recentes vai pro modelo — ver JANELA_MENSAGENS.
"""

import json

from cupcam.gestao import escopo as esc
from cupcam.persistencia.banco import conexao_compartilhada, get_connection
from cupcam.planejamento import planos as planos_de_aula
from cupcam.questoes import listas as listas_exercicios

# 10 trocas = 20 mensagens (pergunta + resposta). O modelo nao tem memoria: cada
# pergunta reenvia o contexto inteiro, entao sem corte o custo de uma conversa
# cresce de forma quadratica. Com a janela, conversa de 50 perguntas custa como
# uma de 10.
JANELA_MENSAGENS = 20

# Titulo e' a primeira pergunta cortada — nao gastamos uma chamada de modelo pra
# gerar nome bonito. Serve pra achar a conversa na lista, e so'.
TITULO_MAX_CARACTERES = 60

_PAPEIS_VALIDOS = ("professor", "assistente")


def titulo_da_pergunta(pergunta):
    """Titulo da conversa a partir da primeira pergunta, cortado no limite."""
    limpo = (pergunta or "").strip()
    if not limpo:
        return "Nova conversa"
    if len(limpo) <= TITULO_MAX_CARACTERES:
        return limpo
    return limpo[: TITULO_MAX_CARACTERES - 1] + "…"


def criar_conversa(primeira_pergunta, professor_id=None):
    """Cria a conversa e devolve o id. Nao grava mensagem — quem faz e' a rota.

    datetime('now', 'localtime') no proprio SQL, como todas as escritas deste
    projeto: o timestamp precisa bater com iniciada_em/encerrada_em das sessoes,
    e ja houve bug de gravar em UTC.
    """
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO conversas (titulo, criada_em, atualizada_em, professor_id) "
            "VALUES (?, datetime('now', 'localtime'), datetime('now', 'localtime'), ?)",
            (titulo_da_pergunta(primeira_pergunta), professor_id),
        )
        return cursor.lastrowid


def listar_conversas(escopo=None):
    """Conversas da mais recentemente movimentada pra mais antiga.

    `escopo` (papeis, 03/10/2026): so' as conversas de quem pede -- sempre
    individuais, inclusive pro admin (que ve tambem as sem dono, de antes da
    migracao 28). None = todas.
    """
    onde, parametros = "", ()
    if escopo is not None:
        clausula, parametros = esc.filtro_do_criador(escopo)
        onde = "WHERE " + clausula + " "
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT id, titulo, atualizada_em FROM conversas "
            + onde
            + "ORDER BY atualizada_em DESC, id DESC",
            parametros,
        ).fetchall()
    return [dict(linha) for linha in linhas]


def buscar_conversa(conversa_id):
    """Conversa com as mensagens em ordem cronologica. None se nao existir."""
    with get_connection() as conn:
        conversa = conn.execute(
            "SELECT id, titulo, criada_em, atualizada_em FROM conversas WHERE id = ?",
            (conversa_id,),
        ).fetchone()
        if conversa is None:
            return None

        mensagens = conn.execute(
            "SELECT id, papel, texto, criada_em, anexos, lista_exercicios_id, "
            "plano_de_aula_ids "
            "FROM conversa_mensagens WHERE conversa_id = ? ORDER BY id",
            (conversa_id,),
        ).fetchall()

    resultado = dict(conversa)
    # `anexos` sai como LISTA pro site, nao como a string separada por " | " que
    # o banco guarda: quem exibe nao deveria precisar saber o separador. NULL
    # (mensagem sem anexo, ou anterior a esta coluna) vira lista vazia.
    # `plano_de_aula_ids` idem: JSON no banco, lista pro site, vazia se NULL.
    resultado["mensagens"] = [
        {
            **dict(m),
            "anexos": m["anexos"].split(" | ") if m["anexos"] else [],
            "plano_de_aula_ids": json.loads(m["plano_de_aula_ids"]) if m["plano_de_aula_ids"] else [],
        }
        for m in mensagens
    ]
    return resultado


def adicionar_mensagem(
    conversa_id, papel, texto, anexos=None, lista_exercicios_id=None, plano_de_aula_ids=None
):
    """Grava uma mensagem e traz a conversa pro topo da lista.

    `anexos` e' uma lista de ROTULOS ("prova.pdf", "Aula 31/07") — nunca o
    conteudo do arquivo. Guardar o rotulo deixa o professor ver o que mandou ao
    reabrir a conversa; guardar o arquivo contrariaria a regra do projeto de
    nunca persistir o que foi enviado.

    Lista vazia vira NULL, igual a ausencia: os dois querem dizer "sem anexo".

    `lista_exercicios_id` liga a resposta do assistente a' lista de exercicios
    que ela montou (Task 8) — e' o que faz o cartao da lista reaparecer quando
    o professor reabre a conversa. So' a rota do chat preenche isto; o resto do
    projeto continua chamando esta funcao sem o parametro.

    `plano_de_aula_ids` (29/09/2026) faz o mesmo pros planos de aula, mas e'
    LISTA: um pedido gera um plano por turma. Vazia vira NULL.
    """
    if papel not in _PAPEIS_VALIDOS:
        raise ValueError(f"papel invalido: {papel!r}")

    rotulos = " | ".join(anexos) if anexos else None
    planos_json = json.dumps(list(plano_de_aula_ids)) if plano_de_aula_ids else None

    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO conversa_mensagens "
            "(conversa_id, papel, texto, criada_em, anexos, lista_exercicios_id, "
            "plano_de_aula_ids) "
            "VALUES (?, ?, ?, datetime('now', 'localtime'), ?, ?, ?)",
            (conversa_id, papel, texto, rotulos, lista_exercicios_id, planos_json),
        )
        conn.execute(
            "UPDATE conversas SET atualizada_em = datetime('now', 'localtime') "
            "WHERE id = ?",
            (conversa_id,),
        )
        return cursor.lastrowid


def _bloco_da_lista(lista_id):
    """Bloco textual com a lista ATUAL (nao a de quando a mensagem foi gravada):

    se o professor tirou uma questao pelo X do cartao depois, o modelo precisa
    saber o estado de agora pra entender o que e' "a questao 3" numa pergunta
    seguinte. `lista_id` referencia uma linha que `vincular_a_conversa` sempre
    grava antes desta funcao rodar, mas o banco pode ter sido editado na mao —
    lista sumida vira string vazia, e a mensagem some por conta propria.
    """
    lista = listas_exercicios.buscar_lista(lista_id)
    if lista is None:
        return ""
    itens = "; ".join(
        f"{q['numero']}) {q['fonte']} (id {q['id']})" for q in lista["questoes"]
    )
    return f"\n[Lista de exercícios montada: {itens}]"


def _bloco_dos_planos(plano_ids):
    """Bloco curto com os planos que esta resposta montou, pro modelo saber o que
    ja' existe quando o professor pede ajuste. Plano sumido some do bloco."""
    linhas = []
    for plano_id in plano_ids:
        plano = planos_de_aula.buscar_plano(plano_id)
        if plano is None:
            continue
        data = plano["data"] or "sem data"
        linhas.append(f"{plano['turma']} — {plano['tema']} — {data} (id {plano_id})")
    return f"\n[Planos de aula montados: {'; '.join(linhas)}]" if linhas else ""


def historico_para_prompt(conversa_id):
    """Ultimas JANELA_MENSAGENS mensagens, em ordem cronologica.

    O SELECT pega as mais recentes (DESC + LIMIT) e a lista e' invertida no fim:
    o modelo precisa ler a conversa na ordem em que aconteceu.

    Mensagem do assistente com lista_exercicios_id ganha, no fim do texto, um
    bloco com a lista atual — ver _bloco_da_lista. Com plano_de_aula_ids, um
    bloco com os planos — ver _bloco_dos_planos.

    Tudo numa conexao so' (banco.conexao_compartilhada): cada lista na janela
    custaria duas conexoes a mais no Turso, e isto roda a CADA pergunta.
    """
    with conexao_compartilhada():
        with get_connection() as conn:
            linhas = conn.execute(
                "SELECT papel, texto, lista_exercicios_id, plano_de_aula_ids "
                "FROM conversa_mensagens "
                "WHERE conversa_id = ? ORDER BY id DESC LIMIT ?",
                (conversa_id, JANELA_MENSAGENS),
            ).fetchall()

        historico = []
        for linha in reversed(linhas):
            texto = linha["texto"]
            if linha["papel"] == "assistente" and linha["lista_exercicios_id"] is not None:
                texto += _bloco_da_lista(linha["lista_exercicios_id"])
            if linha["papel"] == "assistente" and linha["plano_de_aula_ids"]:
                texto += _bloco_dos_planos(json.loads(linha["plano_de_aula_ids"]))
            historico.append({"papel": linha["papel"], "texto": texto})
    return historico


def apagar_conversa(conversa_id):
    """Apaga a conversa e suas mensagens. False se ela nao existia."""
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM conversa_mensagens WHERE conversa_id = ?", (conversa_id,)
        )
        cursor = conn.execute("DELETE FROM conversas WHERE id = ?", (conversa_id,))
        return cursor.rowcount > 0
