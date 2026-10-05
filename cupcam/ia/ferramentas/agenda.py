"""Agenda do professor pelo Cup AI — eventos com data.

A camada de negocio JA EXISTIA inteira (`cupcam/gestao/agenda.py`, testada), e
a API tem 25 rotas de agenda. O que faltava era o assistente ENXERGAR isso: o
professor podia marcar uma prova pela tela, mas nao pedindo na conversa.

UMA ferramenta com parametro `acao`, e nao quatro ferramentas separadas.
Medido em 05/09/2026: cada declaracao custa ~367 tokens, e o modelo escolhe
pior entre 24 ferramentas quase iguais do que entre uma com quatro acoes
nomeadas.

O QUE EXIGE CONFIRMACAO, E POR QUE SO' ISSO
-------------------------------------------
`apagar` e `editar` pedem confirmacao; `criar` e `listar` vao direto. O
criterio e' o que o usuario fechou em 05/09: **so' o que e' dificil de
desfazer**.

Um evento a mais na agenda o professor apaga numa tecla. Ja um evento apagado
leva junto os anexos (ON DELETE CASCADE), e `editar_evento` e' substituicao
TOTAL — omitir um campo o limpa. Os dois destroem trabalho que ninguem
recupera, e e' isso, nao a gravidade aparente, que decide.
"""

from cupcam.gestao import agenda as gestao_agenda
from cupcam.gestao import escopo as esc
from cupcam.ia.ferramentas._comum import (
    _texto, formatar_tabela, pedir_confirmacao, resolver_turma_por_nome,
)

# Quanto tempo a listagem cobre quando o professor nao diz o periodo. Um mes
# pra tras responde "o que marquei mesmo?"; tres pra frente pegam a prova do
# fim do bimestre, que e' o caso que motiva perguntar.
DIAS_PARA_TRAS = 30
DIAS_PARA_FRENTE = 90


def _resumo_do_evento(evento):
    """Uma linha da tabela que o professor le antes de confirmar.

    Mostra `turma_id`, e nao o nome da turma: nem `listar_eventos` nem
    `buscar_evento` fazem JOIN com `turmas` (conferido no SQL das duas). Pedir o
    nome aqui obrigaria uma consulta por evento — contra o Turso, uma viagem de
    rede cada. Sem turma nenhuma o evento e' PESSOAL, e a palavra diz mais que
    uma celula vazia.
    """
    turma = evento.get("turma_id")
    return [
        str(evento.get("id", "")),
        evento.get("data", ""),
        evento.get("tipo", ""),
        evento.get("titulo", ""),
        f"turma {turma}" if turma else "(pessoal)",
    ]


def _tabela_de_eventos(eventos):
    return formatar_tabela(
        ["ID", "DATA", "TIPO", "TITULO", "TURMA"],
        [_resumo_do_evento(evento) for evento in eventos],
    )


def _turma_pedida(argumentos):
    """Resolve o nome da turma, quando houver. Devolve (turma_id, erro).

    Turma ausente NAO e' erro: evento sem turma e' evento PESSOAL, que a agenda
    suporta de proposito (reuniao, medico, formacao).
    """
    nome = _texto(argumentos.get("turma"))
    if not nome:
        return None, None
    # Devolve uma tripla (id, nome_canonico, erro) — o `erro` ja vem no formato
    # {"ok": False, ...} pronto pra voltar ao modelo, com a lista de candidatas
    # quando o nome e' ambiguo.
    turma_id, _nome_canonico, erro = resolver_turma_por_nome(
        nome, sala=_texto(argumentos.get("sala"))
    )
    if erro:
        return None, erro
    return turma_id, None


def _buscar_evento_meu(evento_id):
    """O evento, se for da conta em curso (papeis, 03/10/2026); senao None.

    Evento de outra conta responde igual a evento inexistente. Sem escopo
    (antes dos papeis), qualquer evento vale.
    """
    escopo = esc.escopo_atual()
    if escopo is not None and not esc.pode_ver_do_criador(escopo, "agenda_eventos", evento_id):
        return None
    return gestao_agenda.buscar_evento(evento_id)


def _listar(argumentos):
    import datetime

    hoje = datetime.date.today()
    inicio = _texto(argumentos.get("inicio")) or (
        hoje - datetime.timedelta(days=DIAS_PARA_TRAS)
    ).isoformat()
    fim = _texto(argumentos.get("fim")) or (
        hoje + datetime.timedelta(days=DIAS_PARA_FRENTE)
    ).isoformat()

    turma_id, erro = _turma_pedida(argumentos)
    if erro:
        return erro

    eventos = gestao_agenda.listar_eventos(
        inicio, fim, turma_id=turma_id, escopo=esc.escopo_atual()
    )
    return {
        "ok": True,
        "inicio": inicio,
        "fim": fim,
        "quantidade": len(eventos),
        "eventos": eventos,
    }


def _criar(argumentos):
    """Criar vai direto, sem confirmacao: e' desfazivel com um apagar."""
    turma_id, erro = _turma_pedida(argumentos)
    if erro:
        return erro

    try:
        evento_id = gestao_agenda.criar_evento(
            data=_texto(argumentos.get("data")),
            tipo=_texto(argumentos.get("tipo")),
            titulo=_texto(argumentos.get("titulo")),
            turma_id=turma_id,
            aula_id=argumentos.get("aula_id"),
            descricao=_texto(argumentos.get("descricao")),
            professor_id=esc.dono_para_gravar(),
        )
    except ValueError as erro_de_validacao:
        # A mensagem vem da propria gestao (data invalida, tipo fora da lista,
        # 'cancelada' sem aula). Repassar o texto dela e' melhor que um erro
        # generico: e' o que diz ao professor o que corrigir.
        return {"ok": False, "erro": str(erro_de_validacao)}

    return {
        "ok": True,
        "evento_id": evento_id,
        "mensagem": f"Evento criado (id {evento_id}).",
    }


def _editar(argumentos):
    """Substituicao TOTAL — por isso exige confirmacao.

    `editar_evento` limpa o campo omitido. Sem mostrar o ANTES e o DEPOIS, o
    professor confirmaria sem ver que a descricao que ele escreveu vai sumir.
    """
    evento_id = argumentos.get("evento_id")
    if not evento_id:
        return {"ok": False, "erro": "diga qual evento editar (evento_id)"}

    atual = _buscar_evento_meu(evento_id)
    if not atual:
        return {"ok": False, "erro": f"não existe evento com id {evento_id}"}

    turma_id, erro = _turma_pedida(argumentos)
    if erro:
        return erro
    if turma_id is None:
        turma_id = atual.get("turma_id")

    novo = {
        "data": _texto(argumentos.get("data")) or atual.get("data"),
        "tipo": _texto(argumentos.get("tipo")) or atual.get("tipo"),
        "titulo": _texto(argumentos.get("titulo")) or atual.get("titulo"),
        "descricao": _texto(argumentos.get("descricao")) or atual.get("descricao", ""),
    }

    if not argumentos.get("confirmado"):
        resumo = (
            f"Vou substituir o evento {evento_id}.\n\nANTES:\n"
            + _tabela_de_eventos([atual])
            + "\n\nDEPOIS:\n"
            + _tabela_de_eventos([{**atual, **novo}])
        )
        return pedir_confirmacao(resumo, {"evento_id": evento_id, **novo})

    try:
        alterou = gestao_agenda.editar_evento(
            evento_id,
            data=novo["data"],
            tipo=novo["tipo"],
            titulo=novo["titulo"],
            turma_id=turma_id,
            aula_id=argumentos.get("aula_id") or atual.get("aula_id"),
            descricao=novo["descricao"],
        )
    except ValueError as erro_de_validacao:
        return {"ok": False, "erro": str(erro_de_validacao)}

    if not alterou:
        return {"ok": False, "erro": f"não existe evento com id {evento_id}"}
    return {"ok": True, "evento_id": evento_id, "mensagem": "Evento atualizado."}


def _apagar(argumentos):
    """Apagar leva os anexos junto (ON DELETE CASCADE) — dai a confirmacao."""
    evento_id = argumentos.get("evento_id")
    if not evento_id:
        return {"ok": False, "erro": "diga qual evento apagar (evento_id)"}

    atual = _buscar_evento_meu(evento_id)
    if not atual:
        return {"ok": False, "erro": f"não existe evento com id {evento_id}"}

    if not argumentos.get("confirmado"):
        anexos = gestao_agenda.listar_anexos(evento_id)
        # O numero de anexos vai no resumo porque e' o que NAO da' pra desfazer:
        # o evento o professor remarca de cabeca, o arquivo anexado nao volta.
        aviso = (
            f"\n\nATENÇÃO: {len(anexos)} anexo(s) serão apagados junto e não há "
            "como recuperá-los."
            if anexos
            else ""
        )
        return pedir_confirmacao(
            f"Vou apagar este evento:\n\n{_tabela_de_eventos([atual])}{aviso}",
            {"evento_id": evento_id},
        )

    if not gestao_agenda.apagar_evento(evento_id):
        return {"ok": False, "erro": f"não existe evento com id {evento_id}"}
    return {"ok": True, "evento_id": evento_id, "mensagem": "Evento apagado."}


_ACOES = {
    "listar": _listar,
    "criar": _criar,
    "editar": _editar,
    "apagar": _apagar,
}


def _gerenciar_agenda(argumentos):
    """Ponto de entrada da ferramenta. `acao` escolhe o que fazer."""
    acao = _texto(argumentos.get("acao")).lower()
    executor = _ACOES.get(acao)
    if executor is None:
        return {
            "ok": False,
            "erro": (
                f"ação {acao!r} não existe. Use: {', '.join(sorted(_ACOES))}."
            ),
        }
    return executor(argumentos)
