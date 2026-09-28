"""Notebook -> nuvem: so' o que a aula produziu, sem apagar o que o site gravou.

Ate' 27/09/2026 a subida apagava 21 tabelas na nuvem e regravava a copia do
notebook — e cada aula apagava conversa do Cup AI, prova na agenda, aula
cadastrada. Aqui nao ha' DELETE generico: so' upsert das sessoes, e os tres
DELETE com regra explicita (limpeza por prazo) + o refazer do engajamento.

Regras por tabela: spec 2026-09-27-sync-sem-apagar-a-nuvem, secao 6.2.

Supoe UM notebook por banco na nuvem: sessoes e as filhas por id sobem por
upsert de id, e dois notebooks gravando sessoes com o mesmo id se
sobrescreveriam.
"""

import datetime
import logging

from cupcam.config import TRANSCRICAO_DIAS_RETENCAO
from cupcam.persistencia.sincronizacao.acumulador import (
    Acumulador,
    enfileirar_upsert,
    ler_em_lote,
)
from cupcam.persistencia.sincronizacao.engajamento import enfileirar_engajamento
from cupcam.persistencia.sincronizacao.erros import ErroDeSincronizacao

logger = logging.getLogger(__name__)

# O que a camera muda numa sessao que ja' existe na nuvem. `aula_id` fica de
# fora: o site zera ele quando o professor apaga a aula (gestao/aulas.py), e
# subir de novo devolveria o id apagado. `chamada_aberta_em` e' do site (F6).
_COLUNAS_DA_CAMERA_EM_SESSAO = ("encerrada_em",)

# A subida NUNCA reabre sessao: NULL local nao apaga o fim que a nuvem ja' tem.
# A API do notebook encerra sessao orfa direto no Turso
# (reconciliar_sessoes_abertas, web/camera_control.py), e main e pos_sessao
# podem correr entre si. Sem o COALESCE, um NULL do notebook devolvia a
# sessao pra "AO VIVO" no site (revisao final, F1).
_ENCERRADA_EM_NUNCA_REABRE = {
    "encerrada_em": 'COALESCE(excluded."encerrada_em", sessoes."encerrada_em")'
}

# Filhas de sessao so' da camera, por upsert de id. `transcricoes` muda de
# estado com o MESMO id ('transcrevendo' -> 'pronta'), dai' upsert com todas as
# colunas. `lousas` e' excecao (ver _ATUALIZAR_NO_CONFLITO_DAS_FILHAS): o site
# escreve texto/estado/erro na MESMA linha depois do OCR (ia/lousa.py), e a
# imagem e' imutavel — upsert completo reverteria a leitura do site a cada
# subida (fix round 1, achado da revisao).
_FILHAS_POR_ID = ("insights", "lousas", "sessao_modos", "transcricoes")

# Excecoes ao upsert completo de `_FILHAS_POR_ID`, por tabela. Ausente = todas
# as colunas trocam no conflito (padrao de enfileirar_upsert). `lousas`: () =
# DO NOTHING, so' insere se a linha e' nova.
_ATUALIZAR_NO_CONFLITO_DAS_FILHAS = {"lousas": ()}

# Formato de `expira_em`, gravado por datetime('now','localtime','+N days').
# `sessoes.iniciada_em` usa o mesmo (datetime('now','localtime')).
_FORMATO_EXPIRA_EM = "%Y-%m-%d %H:%M:%S"

# Janela da subida sem ids (ligar a camera): sessoes ja' na nuvem so' sobem de
# novo se comecaram nos ultimos N dias. O que se gera DEPOIS da subida de uma
# aula (conteudo, transcricao, lousa do pos_sessao) so' importa enquanto a aula
# e' recente — e 60 e' o prazo da transcricao e da lousa, as mais tardias
# delas: passado isso, elas nem existem mais. Sem teto, cada ligar reenviava a
# historia inteira, 2 comandos por linha de chamada (revisao final, F3).
_DIAS_QUE_AINDA_SOBEM = TRANSCRICAO_DIAS_RETENCAO


def subir(conn_local, conn_nuvem, sessao_ids=None, agora=None):
    """Sobe sessoes do notebook pra nuvem.

    `sessao_ids=None` e' o que roda ao ligar a camera, antes da descida: sobe
    toda sessao local dos ultimos `_DIAS_QUE_AINDA_SOBEM` dias (pelo relogio
    `agora`) + toda sessao local ausente na nuvem, de qualquer idade. As
    recentes, e nao so' as ausentes: o pos_sessao gera conteudo/transcricao
    DEPOIS de a sessao ja' ter subido, e se a subida dele falhou, essa sessao
    nao e' "ausente". Upsert e' idempotente e as travas do site (confirmacao,
    editado_em, aula_id, encerrada_em) valem igual.

    Com lista: sobe essas + toda sessao local ausente na nuvem.

    Pendentes entram sempre: se o Wi-Fi caiu no fim de uma aula, a proxima
    subida leva aquela junto — a mesma "a proxima conserta" do desenho antigo,
    sem o DELETE. `agora` e' injetavel pro teste da limpeza por prazo.

    Devolve {tabela: linhas enviadas}. Levanta ErroDeSincronizacao, com a
    nuvem desfeita (rollback).
    """
    agora = agora or datetime.datetime.now()
    try:
        # O Hrana manda cada passo do batch em AUTOCOMMIT: sem transacao
        # explicita, um erro no meio deixa os passos anteriores gravados na
        # nuvem, e commit()/rollback() da Connection viram no-op (so' agem se
        # `in_transaction` for verdadeiro). Abrir aqui faz leituras E escritas
        # da subida inteira andarem dentro da MESMA transacao, pra
        # commit/rollback do bloco except abaixo serem reais (fix round 1,
        # achado da revisao — reproduzido em teste com NuvemQueContaViagens
        # em modo autocommit puro).
        if not conn_nuvem.in_transaction:
            conn_nuvem.execute("BEGIN")
        referencias = _ler_referencias_da_nuvem(conn_nuvem)
        sessoes = _sessoes_a_subir(conn_local, referencias, sessao_ids, agora)
        acumulador = Acumulador(conn_nuvem)

        enviadas = {
            "sessoes": _enfileirar_sessoes(conn_local, acumulador, sessoes, referencias["aulas"]),
            "chamada": _enfileirar_chamada(conn_local, acumulador, sessoes, referencias["alunos"]),
            "conteudos_aula": _enfileirar_conteudos(conn_local, acumulador, sessoes),
        }
        for tabela in _FILHAS_POR_ID:
            colunas, linhas = _ler(conn_local, tabela, "sessao_id", sessoes)
            enviadas[tabela] = enfileirar_upsert(
                acumulador,
                tabela,
                colunas,
                linhas,
                chave=("id",),
                atualizar=_ATUALIZAR_NO_CONFLITO_DAS_FILHAS.get(tabela),
            )
        enviadas["transcricao_trechos"] = _enfileirar_trechos(conn_local, acumulador, sessoes)
        enviadas["engajamento"] = enfileirar_engajamento(conn_local, conn_nuvem, acumulador)
        _enfileirar_limpeza_por_prazo(acumulador, agora)

        acumulador.enviar()
        conn_nuvem.commit()
    except Exception as erro:
        try:
            conn_nuvem.rollback()
        except Exception:
            # Rollback que falha nao pode esconder o erro original.
            pass
        if isinstance(erro, ErroDeSincronizacao):
            raise
        raise ErroDeSincronizacao(str(erro)) from erro
    return enviadas


def _ler_referencias_da_nuvem(conn_nuvem):
    """Ids que a nuvem tem hoje, numa viagem: o que decide pular ou anular."""
    consultas = [
        ("SELECT id FROM sessoes", ()),
        ("SELECT id FROM turmas", ()),
        ("SELECT id FROM aulas", ()),
        ("SELECT ra FROM alunos", ()),
    ]
    nomes = ("sessoes", "turmas", "aulas", "alunos")
    return {
        nome: {linha[0] for linha in linhas}
        for nome, (_, linhas) in zip(nomes, ler_em_lote(conn_nuvem, consultas))
    }


def _sessoes_a_subir(conn_local, referencias, sessao_ids, agora):
    """Pedidas (ou as recentes, sem ids) + pendentes, menos as de turma que nao existe na nuvem.

    Turma apagada no site: a sessao nao tem como subir (FK). Pular com log, em
    vez de falhar, e' o que impede UMA sessao orfa de travar todas as outras
    pra sempre.
    """
    turma_da_sessao = {l[0]: l[1] for l in conn_local.execute("SELECT id, turma_id FROM sessoes")}
    if sessao_ids is None:
        desde = (agora - datetime.timedelta(days=_DIAS_QUE_AINDA_SOBEM)).strftime(_FORMATO_EXPIRA_EM)
        alvo = {
            l[0] for l in conn_local.execute("SELECT id FROM sessoes WHERE iniciada_em >= ?", (desde,))
        }
    else:
        alvo = {s for s in sessao_ids if s in turma_da_sessao}
    # Pendentes entram sempre, de qualquer idade.
    alvo |= set(turma_da_sessao) - referencias["sessoes"]

    sobem = []
    for sessao in sorted(alvo):
        if sessao not in referencias["sessoes"] and turma_da_sessao[sessao] not in referencias["turmas"]:
            logger.warning(
                "[turso] sessao %s nao sobe: a turma %s nao existe na nuvem",
                sessao,
                turma_da_sessao[sessao],
            )
            continue
        sobem.append(sessao)
    return sobem


def _ler(conn_local, tabela, coluna, valores):
    """(colunas, linhas) de `tabela` onde `coluna` esta em `valores`."""
    if not valores:
        return [], []
    cursor = conn_local.execute(
        'SELECT * FROM "{}" WHERE "{}" IN ({}) ORDER BY rowid'.format(
            tabela, coluna, ", ".join("?" for _ in valores)
        ),
        tuple(valores),
    )
    return [d[0] for d in cursor.description], [tuple(l) for l in cursor.fetchall()]


def _enfileirar_sessoes(conn_local, acumulador, sessoes, aulas_na_nuvem):
    colunas, linhas = _ler(conn_local, "sessoes", "id", sessoes)
    if not linhas:
        return 0
    i_aula = colunas.index("aula_id")
    # Aula apagada no site: a sessao sobe sem ela, que e' o mesmo que o site
    # faz com as sessoes que ja' estavam la' (gestao/aulas.py).
    ajustadas = [
        linha[:i_aula] + (None,) + linha[i_aula + 1 :]
        if linha[i_aula] is not None and linha[i_aula] not in aulas_na_nuvem
        else linha
        for linha in linhas
    ]
    return enfileirar_upsert(
        acumulador,
        "sessoes",
        colunas,
        ajustadas,
        chave=("id",),
        atualizar=_COLUNAS_DA_CAMERA_EM_SESSAO,
        expressoes=_ENCERRADA_EM_NUNCA_REABRE,
    )


def _enfileirar_chamada(conn_local, acumulador, sessoes, ras_na_nuvem):
    """Casa por (sessao_id, aluno_ra), nunca por id: os ids colidem entre os lados.

    Dois comandos por linha, avaliados DENTRO da nuvem: o UPDATE respeita a
    confirmacao do professor sem precisar le-la antes, e o INSERT so' acontece
    se a linha nao existe. Sem indice unico (spec 6.4).
    """
    colunas, linhas = _ler(conn_local, "chamada", "sessao_id", sessoes)
    c = {nome: i for i, nome in enumerate(colunas)}
    enviadas = 0
    puladas = {}
    for linha in linhas:
        sessao, ra = linha[c["sessao_id"]], linha[c["aluno_ra"]]
        if ra not in ras_na_nuvem:
            puladas[sessao] = puladas.get(sessao, 0) + 1
            continue
        detectado, presente = linha[c["detectado_automaticamente"]], linha[c["presente"]]
        acumulador.adicionar(
            "UPDATE chamada SET detectado_automaticamente = ?, "
            "presente = CASE WHEN confirmado_professor = 1 THEN presente ELSE ? END "
            "WHERE sessao_id = ? AND aluno_ra = ?",
            (detectado, presente, sessao, ra),
        )
        acumulador.adicionar(
            "INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente, presente,"
            " confirmado_professor, confirmada_em) SELECT ?, ?, ?, ?, ?, ?"
            " WHERE NOT EXISTS (SELECT 1 FROM chamada WHERE sessao_id = ? AND aluno_ra = ?)",
            (
                sessao,
                ra,
                detectado,
                presente,
                linha[c["confirmado_professor"]],
                linha[c["confirmada_em"]],
                sessao,
                ra,
            ),
        )
        enviadas += 1
    for sessao, quantas in puladas.items():
        # Sem RA no log: presenca e' dado individual, e o log nao precisa dele.
        logger.warning(
            "[turso] %s linha(s) de chamada da sessao %s nao subiram: aluno nao existe na nuvem",
            quantas,
            sessao,
        )
    return enviadas


def _enfileirar_conteudos(conn_local, acumulador, sessoes):
    """Upsert por sessao_id, sem id. Editado na nuvem = intocavel (mesma trava de registrar_conteudo)."""
    colunas, linhas = _ler(conn_local, "conteudos_aula", "sessao_id", sessoes)
    sem_id = [c for c in colunas if c != "id"]
    posicoes = [colunas.index(c) for c in sem_id]
    return enfileirar_upsert(
        acumulador,
        "conteudos_aula",
        sem_id,
        [tuple(linha[i] for i in posicoes) for linha in linhas],
        chave=("sessao_id",),
        so_se="conteudos_aula.editado_em IS NULL",
    )


def _enfileirar_trechos(conn_local, acumulador, sessoes):
    _, transcricoes = _ler(conn_local, "transcricoes", "sessao_id", sessoes)
    ids = [linha[0] for linha in transcricoes]
    colunas, linhas = _ler(conn_local, "transcricao_trechos", "transcricao_id", ids)
    return enfileirar_upsert(acumulador, "transcricao_trechos", colunas, linhas, chave=("id",))


def _enfileirar_limpeza_por_prazo(acumulador, agora):
    """A regra de 60 dias aplicada TAMBEM na nuvem (privacidade, CLAUDE.md).

    Antes ela valia na nuvem por tabela: o sync regravava tudo e a linha
    apagada no notebook sumia la'. Sem o DELETE generico, isto e' o que impede
    transcricao expirada de ficar na nuvem pra sempre.

    `agora` vem do Python, e nao de datetime('now','localtime') no SQL: o
    servidor do Turso roda em UTC e apagaria 3h antes do prazo.
    """
    limite = agora.strftime(_FORMATO_EXPIRA_EM)
    acumulador.adicionar(
        "DELETE FROM transcricao_trechos WHERE transcricao_id IN "
        "(SELECT id FROM transcricoes WHERE expira_em <= ?)",
        (limite,),
    )
    acumulador.adicionar("DELETE FROM transcricoes WHERE expira_em <= ?", (limite,))
    acumulador.adicionar("DELETE FROM lousas WHERE expira_em <= ?", (limite,))
