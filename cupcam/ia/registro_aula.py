"""Decide a fonte do registro de conteudo, gera e grava (feature C).

Fica separado de ia/conteudo.py porque as responsabilidades sao diferentes:
la' e' a fronteira com o modelo (prompt, JSON, validacao), aqui e' a regra de
negocio (que fonte esta disponivel, o que gravar quando nao ha nenhuma).

Fica separado dos CHAMADORES porque sao dois — `pos_sessao` (aula com audio,
processo separado) e `main` (aula sem audio, no finally do encerramento) — e a
decisao de fonte e' identica nos dois. Duplicada, divergiria na primeira
correcao feita de um lado so'.

NUNCA levanta excecao. Os dois chamadores rodam em lugares onde uma excecao
custa caro: um perderia a transcricao recem-concluida, o outro travaria a
liberacao da camera no finally.
"""

import logging

from cupcam.ia.conteudo import ErroDeConteudo, gerar_conteudo
from cupcam.persistencia import banco, consultas

logger = logging.getLogger("cupcam")


def _texto_das_lousas(sessao_id):
    """Junta o texto lido dos quadros da aula, em ordem cronologica.

    So' entram as lousas 'pronta': em 'lendo' o Gemini ainda nao respondeu e em
    'falhou' nao ha texto nenhum. Ordem preservada porque os quadros contam a
    evolucao da aula — o segundo continua o primeiro.
    """
    try:
        lousas = banco.listar_lousas_da_sessao(sessao_id)
    except Exception as erro:
        logger.warning(f"[conteudo] falha ao ler as lousas da sessao {sessao_id}: {erro!r}")
        return ""

    textos = [
        (lousa.get("texto") or "").strip()
        for lousa in lousas
        if lousa.get("estado") == banco.ESTADO_LOUSA_PRONTA
    ]
    return "\n\n".join(texto for texto in textos if texto)


def _transcricao_pronta(sessao_id):
    """Texto da transcricao PRONTA da aula, "" se nao ha, None se a leitura falhou."""
    try:
        aula = consultas.montar_transcricao_da_sessao(sessao_id)
    except Exception as erro:
        logger.warning(f"[conteudo] falha ao ler a sessao {sessao_id}: {erro!r}")
        return None
    # `montar_transcricao_da_sessao` devolve None tanto pra sessao inexistente
    # quanto pra sessao sem audio — as duas viram "", e quem chama separa.
    if aula is None or aula.get("estado") != banco.ESTADO_PRONTA:
        return ""
    return (aula.get("texto") or "").strip()


def tem_fonte(sessao_id):
    """True se a aula tem transcricao pronta ou texto de quadro pra resumir.

    Existe pra rota de "gerar de novo" separar "a IA falhou, tente de novo" de
    "nao ha o que resumir" — as duas terminam em registro vazio.
    """
    return bool(_transcricao_pronta(sessao_id)) or bool(_texto_das_lousas(sessao_id))


def registrar_conteudo_da_sessao(sessao_id, gerar=None):
    """Registra o conteudo da aula. Devolve o id do registro, ou None.

    Escolhe a fonte pelo que existir: transcricao pronta, texto de quadro, as
    duas, ou nenhuma. Sem fonte, grava a linha VAZIA com fonte 'nenhuma' em vez
    de nao gravar nada — a aula precisa existir no historico, senao a feature D
    a pula em silencio, sem ter como avisar que pulou.

    Falha do modelo cai no mesmo lugar: linha vazia. Cota estourada nao pode
    fazer uma aula desaparecer do diario.

    `gerar` e' injetavel pro teste rodar sem rede.
    """
    gerar = gerar or gerar_conteudo

    transcricao = _transcricao_pronta(sessao_id)
    if transcricao is None:
        return None

    # Sessao inexistente e sessao sem audio chegam iguais ate aqui ("") —
    # precisamos separar as duas, porque a segunda ainda pode ter lousa.
    sessao = None
    try:
        with banco.get_connection() as conn:
            sessao = conn.execute(
                "SELECT s.id, s.iniciada_em, t.nome AS turma_nome, m.nome AS materia_nome "
                "FROM sessoes s "
                "JOIN turmas t ON t.id = s.turma_id "
                "LEFT JOIN aulas a ON a.id = s.aula_id "
                "LEFT JOIN materias m ON m.id = a.materia_id "
                "WHERE s.id = ?",
                (sessao_id,),
            ).fetchone()
    except Exception as erro:
        logger.warning(f"[conteudo] falha ao ler a sessao {sessao_id}: {erro!r}")
        return None

    if sessao is None:
        logger.warning(f"[conteudo] sessao {sessao_id} nao existe")
        return None

    lousa = _texto_das_lousas(sessao_id)

    if transcricao and lousa:
        fonte = banco.FONTE_TRANSCRICAO_E_LOUSA
    elif transcricao:
        fonte = banco.FONTE_TRANSCRICAO
    elif lousa:
        fonte = banco.FONTE_LOUSA
    else:
        fonte = banco.FONTE_NENHUMA

    if fonte == banco.FONTE_NENHUMA:
        logger.info(
            f"[conteudo] sessao {sessao_id} sem transcricao e sem quadro; "
            "registro criado vazio"
        )
        return _gravar_vazio(sessao_id)

    try:
        resultado = gerar(
            transcricao=transcricao or None,
            texto_da_lousa=lousa or None,
            turma=sessao["turma_nome"],
            materia=sessao["materia_nome"],
            data=sessao["iniciada_em"],
        )
    except ErroDeConteudo as erro:
        logger.warning(f"[conteudo] sessao {sessao_id} nao registrada: {erro}")
        return _gravar_vazio(sessao_id)
    except Exception as erro:
        # Rede, SDK, qualquer coisa inesperada. O registro e' acessorio: nada
        # nele pode derrubar quem chamou.
        logger.warning(f"[conteudo] falha inesperada na sessao {sessao_id}: {erro!r}")
        return _gravar_vazio(sessao_id)

    try:
        conteudo_id = banco.registrar_conteudo(
            sessao_id,
            topicos=resultado["topicos"],
            resumo=resultado["resumo"],
            ate_onde=resultado["ate_onde"],
            fonte=fonte,
            modelo=resultado["modelo"],
        )
    except Exception as erro:
        logger.warning(f"[conteudo] falha ao gravar a sessao {sessao_id}: {erro!r}")
        return None

    if conteudo_id is None:
        logger.info(f"[conteudo] sessao {sessao_id} ja tinha registro editado; mantido")
    else:
        logger.info(f"[conteudo] sessao {sessao_id} registrada (fonte: {fonte})")
    return conteudo_id


def _gravar_vazio(sessao_id):
    """Linha vazia com fonte 'nenhuma'. Nunca levanta."""
    try:
        return banco.registrar_conteudo(
            sessao_id, topicos=[], resumo="", ate_onde="", fonte=banco.FONTE_NENHUMA
        )
    except Exception as erro:
        logger.warning(f"[conteudo] falha ao gravar registro vazio da sessao {sessao_id}: {erro!r}")
        return None
