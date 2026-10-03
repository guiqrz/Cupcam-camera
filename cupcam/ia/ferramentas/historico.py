"""O passado das aulas pelo Cup AI — presenca e insights (fatia 1).

LEITURA PURA. Nada aqui escreve, entao nada aqui confirma.

## A trava que nao e' negociavel

O `CLAUDE.md` deste projeto e o cabecalho de `analytics/insights.py` dizem a
mesma coisa: **comportamento (atento/desatento/usando_celular) e' SEMPRE
coletivo, nunca vinculado a um aluno**. O unico dado individual permitido e'
presenca/frequencia, e so' como apoio ao professor — nunca pra punir, ranquear
ou comparar alunos.

A estrutura ja ajuda: as leituras de engajamento nao tem coluna de aluno, entao
os insights coletivos nao teriam como vincular comportamento a alguem mesmo que
alguem tentasse. O insight `presenca_padrao` e' o UNICO que carrega RA.

O risco real desta ferramenta nao e' vazar comportamento por aluno — e' o
modelo CRUZAR as duas coisas na resposta ("a turma caiu de atencao no dia que
fulano faltou"). Por isso o retorno separa as duas naturezas de dado e diz ao
modelo, no proprio payload, o que ele nao pode fazer com elas.
"""

from cupcam.gestao import escopo as esc
from cupcam.ia.ferramentas._comum import _texto, resolver_turma_por_nome
from cupcam.persistencia import consultas
from cupcam.persistencia.banco import get_connection

# Quantas sessoes o historico olha pra tras quando ninguem diz. Cobre umas
# semanas de uma turma sem despejar o semestre inteiro no contexto.
QUANTIDADE_PADRAO = 5
QUANTIDADE_MAXIMA = 20

# Vai junto do payload de comportamento, todas as vezes. E' a regra do projeto
# escrita no lugar onde o modelo esta olhando na hora de redigir a resposta —
# a instrucao do prompt fica a milhares de tokens daqui.
AVISO_COLETIVO = (
    "Estes números são COLETIVOS e anônimos. Não existe engajamento por aluno "
    "neste sistema, e você não pode atribuí-lo a ninguém, nem cruzá-lo com a "
    "lista de presença — dizer que a turma rendeu menos no dia em que fulano "
    "faltou é exatamente o que este dado não permite."
)


def _sessoes_da_turma(turma_id, quantidade):
    """As ultimas N sessoes ENCERRADAS da turma, da mais recente pra tras.

    Papeis (03/10/2026): pro professor, so' as sessoes de que ele e' dono.
    """
    professor_id = esc.professor_filtrado_atual()
    with get_connection() as conn:
        if professor_id is None:
            linhas = conn.execute(
                """SELECT id, iniciada_em, encerrada_em
                     FROM sessoes
                    WHERE turma_id = ? AND encerrada_em IS NOT NULL
                 ORDER BY iniciada_em DESC
                    LIMIT ?""",
                (turma_id, quantidade),
            ).fetchall()
        else:
            linhas = conn.execute(
                f"""SELECT s.id, s.iniciada_em, s.encerrada_em
                      FROM sessoes s
                      LEFT JOIN aulas a ON a.id = s.aula_id
                     WHERE s.turma_id = ? AND s.encerrada_em IS NOT NULL
                       AND {esc.SQL_DONO_DA_SESSAO} = ?
                  ORDER BY s.iniciada_em DESC
                     LIMIT ?""",
                (turma_id, professor_id, quantidade),
            ).fetchall()
    return [dict(linha) for linha in linhas]


def _quantidade_pedida(argumentos):
    """Quantas sessoes olhar. Devolve (quantidade, erro)."""
    bruto = argumentos.get("quantidade")
    if bruto is None:
        return QUANTIDADE_PADRAO, None
    try:
        quantidade = int(bruto)
    except (TypeError, ValueError):
        return None, {"ok": False, "erro": "quantidade precisa ser um número"}
    if quantidade < 1:
        return None, {"ok": False, "erro": "quantidade precisa ser pelo menos 1"}
    # Teto pra uma pergunta vaga nao despejar o semestre inteiro no contexto —
    # e pra nao virar exportacao em massa de presenca por um pedido casual.
    return min(quantidade, QUANTIDADE_MAXIMA), None


def _presenca(turma_id, sessoes):
    """Frequencia por aula, com os ausentes nomeados.

    Presenca individual E' permitida (a tela de Chamada ja mostra, e o diario
    de classe leva os nomes de quem faltou). O que nao pode e' virar ranking ou
    cruzar com comportamento.
    """
    resumo = []
    for sessao in sessoes:
        with get_connection() as conn:
            # A coluna e' `aluno_ra`, nao `ra` — conferido no schema real.
            linhas = conn.execute(
                """SELECT a.nome, a.ra, c.presente
                     FROM chamada c
                     JOIN alunos a ON a.ra = c.aluno_ra
                    WHERE c.sessao_id = ?""",
                (sessao["id"],),
            ).fetchall()
        presentes = sum(1 for linha in linhas if linha["presente"])
        resumo.append(
            {
                "sessao_id": sessao["id"],
                "data": (sessao["iniciada_em"] or "")[:10],
                "presentes": presentes,
                "total": len(linhas),
                # Nomes, nunca RAs: o RA e' matricula, e o professor conhece a
                # turma pelo nome. `alunos.nome` e' NOT NULL no schema, entao
                # nao ha caso de nome ausente pra cobrir aqui — conferido no
                # banco, nao suposto.
                "ausentes": [
                    linha["nome"] for linha in linhas if not linha["presente"]
                ],
            }
        )
    return resumo


def _insights(sessoes):
    """Insights COLETIVOS das sessoes — sem presenca_padrao.

    `presenca_padrao` e' o unico insight com RA, e ele fica de FORA de
    proposito: quem quer presenca pede tipo="presenca", que devolve o dado com
    a moldura certa. Deixa-lo entrar aqui misturaria, no mesmo payload, o dado
    individual com o coletivo — que e' justamente o cruzamento proibido.
    """
    por_sessao = consultas.buscar_insights_de_varias_sessoes(
        [sessao["id"] for sessao in sessoes]
    )
    resultado = []
    for sessao in sessoes:
        insights = dict(por_sessao.get(sessao["id"], {}))
        insights.pop("presenca_padrao", None)
        resultado.append(
            {
                "sessao_id": sessao["id"],
                "data": (sessao["iniciada_em"] or "")[:10],
                "insights": insights,
            }
        )
    return resultado


def _consultar_historico(argumentos):
    tipo = _texto(argumentos.get("tipo")).lower()
    if tipo not in ("presenca", "insight"):
        return {
            "ok": False,
            "erro": (
                f"tipo {tipo!r} não existe. Use 'presenca' (frequência da "
                "turma) ou 'insight' (números coletivos da aula). Para o "
                "CONTEÚDO dado, use buscar_conteudo_das_aulas."
            ),
        }

    nome_turma = _texto(argumentos.get("turma"))
    if not nome_turma:
        return {"ok": False, "erro": "informe a turma. Não invente o nome dela."}

    turma_id, turma_canonica, erro = resolver_turma_por_nome(
        nome_turma, sala=_texto(argumentos.get("sala"))
    )
    if erro:
        return erro

    quantidade, erro_quantidade = _quantidade_pedida(argumentos)
    if erro_quantidade:
        return erro_quantidade

    sessoes = _sessoes_da_turma(turma_id, quantidade)
    if not sessoes:
        # Turma sem aula registrada nao e' erro: pode ser turma nova, ou a
        # camera nunca ter rodado nela. Dizer isso e' melhor que devolver lista
        # vazia e deixar o modelo concluir que a turma nao existe.
        return {
            "ok": True,
            "turma": turma_canonica,
            "tipo": tipo,
            "sessoes": [],
            "aviso": (
                f"A turma {turma_canonica} não tem nenhuma aula encerrada "
                "registrada ainda."
            ),
        }

    if tipo == "presenca":
        return {
            "ok": True,
            "turma": turma_canonica,
            "tipo": "presenca",
            "sessoes": _presenca(turma_id, sessoes),
            "regra": (
                "Presença é dado individual permitido, como apoio ao professor. "
                "Nunca use para ranquear alunos, nem para explicar o "
                "desempenho da turma."
            ),
        }

    return {
        "ok": True,
        "turma": turma_canonica,
        "tipo": "insight",
        "sessoes": _insights(sessoes),
        "regra": AVISO_COLETIVO,
    }
