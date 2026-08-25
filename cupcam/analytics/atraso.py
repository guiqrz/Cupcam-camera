"""Alerta de atraso do cronograma (feature F10).

O PAR INDISPENSAVEL DO F9
-------------------------
Cronograma sozinho e' papel de parede: o professor monta em fevereiro e nunca
mais abre. O que da' valor e' o app SABER que ele saiu do plano e avisar cedo,
enquanto ainda da' pra corrigir.

E' tambem o unico ponto do produto onde o passado que ja' coletamos (o conteudo
registrado de cada aula, feature C) vira previsao.

COMO O ATRASO E' MEDIDO
-----------------------
Compara o que estava PREVISTO ate' hoje (F9) com o que foi DADO (as sessoes que
aconteceram no periodo, com conteudo registrado).

A conta e' de AULAS, nao de conteudos: "voce esta 2 aulas atras" e' o que o
professor consegue agir. "Voce esta 13% atrasado" nao diz o que fazer.

POR QUE O RITMO PROJETADO E' CONSERVADOR
----------------------------------------
A projecao usa o ritmo REAL do professor (conteudos dados por aula que
aconteceu), nao o ritmo planejado. Se ele vem dando 0,8 conteudo por aula, a
conta assume que continuara nesse passo — porque foi isso que aconteceu, e a
funcao do alerta e' mostrar o futuro provavel, nao o desejavel.

A TRAVA — E ELA E' A RAZAO DE A F5 TER SIDO CORTADA
----------------------------------------------------
Este alerta e' recado do app PARA O PROFESSOR. Ele NUNCA vai pra coordenacao,
nunca vira ranking, nunca compara turmas nem professores.

O `PRODUCT.md` proibe usar dado individual pra prejudicar, punir ou pressionar
professores. Um "professor atrasado" numa tela de coordenacao e' exatamente
isso — e um professor que se sente supervisionado por software sabota o
software. A F5 (observacao assincrona pra coordenacao) foi cortada deste lote
pela mesma razao.

Nao ha, e nao pode haver, funcao aqui que receba `coordenacao` ou devolva
comparacao entre turmas.
"""

import datetime

from cupcam.gestao.cronograma import buscar_cronograma
from cupcam.persistencia.banco import get_connection

# Quantas aulas de diferenca ja' contam como atraso digno de aviso.
#
# 1 aula e' ruido: bastam um feriado nao cadastrado ou uma aula que rendeu menos
# pra estourar, e um alerta que dispara toda semana vira barulho que o professor
# aprende a ignorar — o mesmo destino das ferramentas que a pesquisa de mercado
# mostrou fracassarem por adicionar trabalho.
AULAS_DE_TOLERANCIA = 2


def _hoje():
    """Isolado pra o teste nao depender do calendario real."""
    return datetime.date.today()


def _para_data(texto):
    try:
        return datetime.date.fromisoformat(str(texto)[:10])
    except (TypeError, ValueError):
        return None


def _aulas_que_aconteceram(turma_id, inicio, fim):
    """Sessoes encerradas da turma no periodo, com e sem conteudo registrado.

    Conta as duas coisas separadamente porque elas respondem perguntas
    diferentes: quantas aulas ACONTECERAM (o denominador do ritmo) e quantas
    tiveram conteudo REGISTRADO (o numerador do que foi dado).

    Uma aula sem registro aconteceu de verdade — so' nao sabemos o que foi dado
    nela. Trata-la como "nao aconteceu" faria o professor parecer mais atrasado
    do que esta; trata-la como conteudo dado faria parecer mais adiantado. As
    duas mentiras sao evitaveis contando separado.
    """
    with get_connection() as conn:
        linha = conn.execute(
            """SELECT COUNT(*) AS aconteceram,
                      SUM(CASE WHEN c.id IS NOT NULL
                                AND (c.resumo != '' OR c.topicos_json NOT IN ('[]', ''))
                               THEN 1 ELSE 0 END) AS com_conteudo
                 FROM sessoes s
                 LEFT JOIN conteudos_aula c ON c.sessao_id = s.id
                WHERE s.turma_id = ?
                  AND s.encerrada_em IS NOT NULL
                  AND s.iniciada_em >= ?
                  AND s.iniciada_em < date(?, '+1 day')""",
            (turma_id, inicio, fim),
        ).fetchone()

    return {
        "aconteceram": linha["aconteceram"] or 0,
        "com_conteudo": linha["com_conteudo"] or 0,
    }


def avaliar_atraso(turma_id, hoje=None):
    """Compara o cronograma com o que foi dado. None sem cronograma.

    None significa "nao ha plano contra o que comparar" — nao e' erro, e' o
    estado normal de quem ainda nao montou cronograma. A tela nao pode ler isso
    como "em dia".
    """
    cronograma = buscar_cronograma(turma_id)
    if cronograma is None:
        return None

    hoje = hoje or _hoje()
    inicio = _para_data(cronograma["inicio"])
    fim = _para_data(cronograma["fim"])
    if inicio is None or fim is None:
        return None

    itens = cronograma["itens"]
    # Previsto ate' HOJE: os itens cuja data ja' passou (ou e' hoje). Item sem
    # data nao entra — ele ja' esta' contado como "nao cabe" pela F9, e somar
    # aqui contaria o mesmo problema duas vezes.
    previstos_ate_hoje = [
        item
        for item in itens
        if item["data"] and (_para_data(item["data"]) or fim) <= hoje
    ]

    dadas = _aulas_que_aconteceram(turma_id, cronograma["inicio"], cronograma["fim"])
    diferenca = len(previstos_ate_hoje) - dadas["com_conteudo"]

    # Ritmo REAL: conteudos registrados por aula que aconteceu. Sem aula
    # nenhuma ainda, nao ha ritmo pra projetar — e chutar 1,0 faria o alerta
    # afirmar coisas sobre um bimestre que nem comecou.
    ritmo = (
        dadas["com_conteudo"] / dadas["aconteceram"]
        if dadas["aconteceram"]
        else None
    )

    restantes = [
        item
        for item in itens
        if item["data"] and (_para_data(item["data"]) or inicio) > hoje
    ]
    aulas_restantes = len(restantes)

    # Quantos conteudos ainda faltam dar, contando o que atrasou.
    faltam = len([i for i in itens if i["data"]]) - dadas["com_conteudo"]
    sobra_prevista = None
    if ritmo is not None and aulas_restantes:
        cabe_ainda = aulas_restantes * ritmo
        sobra_prevista = max(0, round(faltam - cabe_ainda))

    atrasado = diferenca >= AULAS_DE_TOLERANCIA
    return {
        "turma_id": turma_id,
        "periodo": cronograma["periodo"],
        "atrasado": atrasado,
        "aulas_de_diferenca": max(0, diferenca),
        "previstos_ate_hoje": len(previstos_ate_hoje),
        "dados": dadas["com_conteudo"],
        "aulas_que_aconteceram": dadas["aconteceram"],
        "aulas_restantes": aulas_restantes,
        "ritmo_por_aula": round(ritmo, 2) if ritmo is not None else None,
        # Quantos conteudos devem sobrar no fim se o ritmo atual continuar.
        # None quando nao ha ritmo (nenhuma aula ainda) ou nao ha aula
        # restante — dizer "vai sobrar 3" sem base seria chute com cara de
        # previsao.
        "conteudos_que_devem_sobrar": sobra_prevista,
        "mensagem": _mensagem(
            atrasado, diferenca, aulas_restantes, sobra_prevista, cronograma["periodo"]
        ),
    }


def _mensagem(atrasado, diferenca, aulas_restantes, sobra, periodo):
    """A frase que o professor le. Informa, nunca cobra.

    Sem "voce deveria", sem "atencao", sem ponto de exclamacao. O app conhece o
    calendario; quem conhece a turma e' ele.
    """
    rotulo = f" no {periodo}" if periodo else ""
    if not atrasado:
        # Uma aula de diferenca tambem cai aqui, e e' proposital: dentro da
        # tolerancia, "em dia" e' a leitura honesta. Dizer "voce esta 1 aula
        # atras, mas tudo bem" transformaria ruido em preocupacao.
        return f"O cronograma{rotulo} está em dia."

    frase = f"Você está {diferenca} aulas atrás do previsto{rotulo}."
    if sobra:
        frase += (
            f" No ritmo atual, {sobra} conteúdo(s) devem ficar de fora até o fim."
        )
    elif aulas_restantes:
        frase += f" Restam {aulas_restantes} aulas no período."
    return frase
