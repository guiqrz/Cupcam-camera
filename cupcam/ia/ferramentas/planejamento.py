"""Plano de aula e lembretes pelo Cup AI — as duas outras metades da fatia 1.

Ficam no MESMO modulo porque respondem ao mesmo pedido do professor ("o que eu
preciso preparar?"), mas sao duas ferramentas distintas: plano pertence a uma
AULA e a uma DATA, lembrete e' solto e nao pertence a nada.

## Por que o plano exige confirmacao e o lembrete nao

`definir_plano` SOBRESCREVE. Se o professor passou a noite de domingo
escrevendo o plano da terca e o modelo grava por cima, nao ha versao anterior
em lugar nenhum — a coluna guarda um texto so'. Isso e' o "dificil de desfazer"
que o usuario definiu em 05/09/2026 como criterio.

Lembrete e' o oposto: texto curto, criado aos montes, apagado sem dor. Pedir
confirmacao pra cada um ensinaria o professor a confirmar no automatico, que e'
como a confirmacao perde o valor onde ela importa de verdade.

## A data e' a parte perigosa

A grade se repete toda semana; o que o professor preparou, nao. Desde
01/09/2026 plano e anexo vivem em (aula_id, DATA) — gravar sem data cai na
PROXIMA ocorrencia da aula, que quase nunca e' o que ele quis dizer quando fala
"a aula de terca". Por isso a proposta sempre mostra a data em que vai gravar.
"""

from cupcam.gestao import escopo as esc
from cupcam.gestao import lembretes as gestao_lembretes
from cupcam.gestao import planos as gestao_planos
from cupcam.ia.ferramentas._comum import (
    _texto, formatar_tabela, pedir_confirmacao,
)
from cupcam.persistencia.banco import get_connection

# Quantos caracteres do plano aparecem na proposta. O suficiente pro professor
# reconhecer o que escreveu sem a tabela virar uma parede de texto.
PREVIA_DO_PLANO = 200


def _previa(texto, limite=PREVIA_DO_PLANO):
    texto = (texto or "").strip()
    if not texto:
        return "(vazio)"
    return texto if len(texto) <= limite else texto[:limite] + "..."


def _dados_da_aula(aula_id):
    """Turma, materia e dia da aula, pro professor reconhecer qual e'.

    Sem isso a proposta diria so' "aula 7", e um numero nao ajuda ninguem a
    decidir se e' a aula certa.

    Papeis (03/10/2026): aula de outro professor responde None, igual a aula
    inexistente -- o plano dela nao e' dele pra ler nem pra sobrescrever.
    """
    escopo = esc.escopo_atual()
    if escopo is not None and not esc.pode_ver_aula(escopo, aula_id):
        return None
    with get_connection() as conn:
        linha = conn.execute(
            """SELECT a.id, a.dia_semana, a.hora_inicio, t.nome AS turma,
                      m.nome AS materia
                 FROM aulas a
                 JOIN turmas t ON t.id = a.turma_id
                 LEFT JOIN materias m ON m.id = a.materia_id
                WHERE a.id = ?""",
            (aula_id,),
        ).fetchone()
    return dict(linha) if linha else None


# --- Plano de aula -----------------------------------------------------------


def _ver_plano(argumentos):
    aula_id = argumentos.get("aula_id")
    if not aula_id:
        return {"ok": False, "erro": "diga de qual aula (aula_id). Use ver_grade."}

    aula = _dados_da_aula(aula_id)
    if not aula:
        return {"ok": False, "erro": f"não existe aula com id {aula_id}"}

    data = _texto(argumentos.get("data")) or None
    try:
        plano = gestao_planos.buscar_plano(aula_id, data=data)
    except ValueError as erro:
        return {"ok": False, "erro": str(erro)}

    return {
        "ok": True,
        "aula_id": aula_id,
        "turma": aula["turma"],
        "materia": aula["materia"],
        "data": data,
        "plano": plano,
        # Vazio e' o padrao correto, nao um erro: a maior parte dos encontros
        # nunca recebe plano. O campo evita o modelo ler "" como falha.
        "tem_plano": bool(plano),
    }


def _escrever_plano(argumentos):
    """Sobrescreve o plano do encontro — por isso pede confirmacao."""
    aula_id = argumentos.get("aula_id")
    if not aula_id:
        return {"ok": False, "erro": "diga de qual aula (aula_id). Use ver_grade."}

    novo = _texto(argumentos.get("plano"))
    if not novo:
        return {
            "ok": False,
            "erro": (
                "escreva o plano. Para apagar um plano existente, diga isso "
                "explicitamente ao professor e confirme antes."
            ),
        }

    aula = _dados_da_aula(aula_id)
    if not aula:
        return {"ok": False, "erro": f"não existe aula com id {aula_id}"}

    data = _texto(argumentos.get("data")) or None

    if not argumentos.get("confirmado"):
        try:
            atual = gestao_planos.buscar_plano(aula_id, data=data)
        except ValueError as erro:
            return {"ok": False, "erro": str(erro)}

        # O ANTES aparece mesmo vazio: e' a diferenca entre "escrevi um plano
        # novo" e "apaguei o que voce tinha escrito", e so' o professor pode
        # decidir isso.
        aviso = (
            "\n\nATENÇÃO: já existe um plano para este encontro, e ele será "
            "SUBSTITUÍDO. Não há como recuperar o texto anterior."
            if atual
            else ""
        )
        resumo = (
            f"Vou gravar o plano de {aula['turma']}"
            f"{' — ' + aula['materia'] if aula['materia'] else ''}"
            f"{' em ' + data if data else ' (próxima ocorrência da aula)'}:\n\n"
            + formatar_tabela(
                ["", "PLANO"],
                [["ANTES", _previa(atual)], ["DEPOIS", _previa(novo)]],
            )
            + aviso
        )
        return pedir_confirmacao(
            resumo, {"aula_id": aula_id, "data": data, "plano": novo}
        )

    try:
        gestao_planos.definir_plano(aula_id, novo, data=data)
    except ValueError as erro:
        return {"ok": False, "erro": str(erro)}

    return {"ok": True, "aula_id": aula_id, "mensagem": "Plano gravado."}


_ACOES_DO_PLANO = {"ver": _ver_plano, "escrever": _escrever_plano}


def _gerenciar_plano(argumentos):
    acao = _texto(argumentos.get("acao")).lower()
    executor = _ACOES_DO_PLANO.get(acao)
    if executor is None:
        return {
            "ok": False,
            "erro": f"ação {acao!r} não existe. Use: {', '.join(sorted(_ACOES_DO_PLANO))}.",
        }
    return executor(argumentos)


# --- Lembretes ---------------------------------------------------------------


def _lembrete_e_meu(lembrete_id):
    """Sem escopo (antes dos papeis) todo lembrete vale; com escopo, so' os da conta."""
    escopo = esc.escopo_atual()
    return escopo is None or esc.pode_ver_do_criador(escopo, "lembretes", lembrete_id)


def _listar_lembretes(argumentos):
    lembretes = gestao_lembretes.listar(escopo=esc.escopo_atual())
    if not argumentos.get("incluir_feitos"):
        # O padrao esconde o que ja foi feito: a pergunta "o que falta?" e' a
        # que o professor faz, e uma lista com tudo que ele ja resolveu enterra
        # o que importa.
        lembretes = [item for item in lembretes if not item.get("feito")]
    return {"ok": True, "quantidade": len(lembretes), "lembretes": lembretes}


def _criar_lembrete(argumentos):
    """Vai direto: lembrete e' curto, criado aos montes e apagado sem dor."""
    try:
        lembrete_id = gestao_lembretes.criar(
            _texto(argumentos.get("texto")),
            data=_texto(argumentos.get("data")) or None,
            professor_id=esc.dono_para_gravar(),
        )
    except gestao_lembretes.TextoVazioError as erro:
        return {"ok": False, "erro": str(erro)}

    return {"ok": True, "lembrete_id": lembrete_id, "mensagem": "Lembrete criado."}


def _concluir_lembrete(argumentos):
    """Marcar como feito e' reversivel (basta desmarcar), entao vai direto."""
    lembrete_id = argumentos.get("lembrete_id")
    if not lembrete_id:
        return {"ok": False, "erro": "diga qual lembrete (lembrete_id)"}

    if not _lembrete_e_meu(lembrete_id):
        return {"ok": False, "erro": f"não existe lembrete com id {lembrete_id}"}

    feito = argumentos.get("feito")
    if feito is None:
        feito = True

    # `atualizar` LEVANTA quando o id nao existe, e devolve None no sucesso —
    # nao um booleano. Testar o retorno como verdade marcaria todo sucesso como
    # falha; conferido no codigo da gestao antes de chamar.
    try:
        gestao_lembretes.atualizar(lembrete_id, feito=bool(feito))
    except gestao_lembretes.LembreteInexistenteError as erro:
        return {"ok": False, "erro": str(erro)}

    return {
        "ok": True,
        "lembrete_id": lembrete_id,
        "mensagem": "Lembrete marcado como feito." if feito else "Lembrete reaberto.",
    }


def _apagar_lembrete(argumentos):
    """Apagar some com o texto pra sempre — dai a confirmacao.

    Marcar como feito NAO precisa, porque desmarcar traz de volta. E' a mesma
    regra do resto: confirma o que nao tem volta.
    """
    lembrete_id = argumentos.get("lembrete_id")
    if not lembrete_id:
        return {"ok": False, "erro": "diga qual lembrete (lembrete_id)"}

    atual = next(
        (
            item
            for item in gestao_lembretes.listar(escopo=esc.escopo_atual())
            if item["id"] == lembrete_id
        ),
        None,
    )
    if not atual:
        return {"ok": False, "erro": f"não existe lembrete com id {lembrete_id}"}

    if not argumentos.get("confirmado"):
        return pedir_confirmacao(
            f"Vou apagar este lembrete:\n\n  {atual['texto']}\n\n"
            "Marcar como feito, em vez de apagar, mantém o registro.",
            {"lembrete_id": lembrete_id},
        )

    if not gestao_lembretes.remover(lembrete_id):
        return {"ok": False, "erro": f"não existe lembrete com id {lembrete_id}"}
    return {"ok": True, "lembrete_id": lembrete_id, "mensagem": "Lembrete apagado."}


_ACOES_DO_LEMBRETE = {
    "listar": _listar_lembretes,
    "criar": _criar_lembrete,
    "concluir": _concluir_lembrete,
    "apagar": _apagar_lembrete,
}


def _gerenciar_lembretes(argumentos):
    acao = _texto(argumentos.get("acao")).lower()
    executor = _ACOES_DO_LEMBRETE.get(acao)
    if executor is None:
        return {
            "ok": False,
            "erro": (
                f"ação {acao!r} não existe. Use: "
                f"{', '.join(sorted(_ACOES_DO_LEMBRETE))}."
            ),
        }
    return executor(argumentos)
