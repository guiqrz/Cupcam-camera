"""Sugestao da proxima aula (feature F11).

A TRAVA DO continuidade.py, INVERTIDA — E POR QUE ISSO AGORA E' SEGURO
----------------------------------------------------------------------
O `ia/continuidade.py` carrega uma proibicao explicita:

    "NAO sugira o proximo passo, o proximo topico nem o que a turma deveria
     ver agora. Quem decide isso e' o professor."

Ela existe por um motivo concreto, registrado la': o modelo recebia duas ou
tres aulas resumidas e a pergunta era sobre CONTINUIDADE — o convite direto a
completar a sequencia com o que "deveria" vir depois. E o material era escasso:
no banco de 06/08/2026, a turma com mais historico util tinha DUAS aulas.

O que muda aqui: existe um CRONOGRAMA (F9). O modelo nao precisa adivinhar o
que vem depois — ele LE o que o professor escreveu que vem depois. O risco que
justificava a trava desaparece quando a resposta ja' esta no banco.

Por isso este modulo NAO gera sugestao sem cronograma. Sem ele, cairiamos
exatamente no cenario que a trava do continuidade.py existe pra impedir.

O QUE ELE JUNTA
---------------
- o cronograma (F9): o que o professor planejou pra proxima aula
- a continuidade: onde a turma parou de fato
- o tempo perdido (F1): como a turma reagiu na ultima aula

SEMPRE SUGESTAO, NUNCA ORDEM
----------------------------
O app conhece o calendario. Quem conhece a turma e' o professor. A saida diz o
que estava planejado e o que o historico recente sugere considerar — nunca o
que ele "deve" fazer.
"""

import datetime
import logging
import os

from cupcam.analytics.tempo_aula import repartir_tempo_da_sessao
from cupcam.gestao.cronograma import buscar_cronograma
from cupcam.ia.chat import MODELO_PADRAO, _enviar_ao_gemini, chave_configurada
from cupcam.persistencia.banco import get_connection

logger = logging.getLogger("cupcam")

LIMITE_DE_TEXTO = 2000
_VARIAVEL_DA_CHAVE = "GEMINI_API_KEY"


class ErroDeSugestao(Exception):
    """Falha ao gerar a sugestao. Mensagem FIXA, nunca str(erro) do SDK."""


def _para_data(texto):
    try:
        return datetime.date.fromisoformat(str(texto)[:10])
    except (TypeError, ValueError):
        return None


def _proximo_item(cronograma, hoje):
    """O proximo conteudo planejado que ainda nao passou.

    None quando o periodo acabou ou todo item ja' passou — e nesse caso nao ha
    o que sugerir, o que e' uma resposta legitima.
    """
    futuros = [
        item
        for item in cronograma["itens"]
        if item["data"] and (_para_data(item["data"]) or hoje) >= hoje
    ]
    return futuros[0] if futuros else None


def _ultima_aula_da_turma(turma_id):
    """A ultima sessao encerrada, com o conteudo registrado se houver."""
    with get_connection() as conn:
        return conn.execute(
            """SELECT s.id, s.iniciada_em, c.resumo, c.ate_onde
                 FROM sessoes s
                 LEFT JOIN conteudos_aula c ON c.sessao_id = s.id
                WHERE s.turma_id = ? AND s.encerrada_em IS NOT NULL
             ORDER BY s.iniciada_em DESC, s.id DESC LIMIT 1""",
            (turma_id,),
        ).fetchone()


def _montar_prompt(item, ultima, tempo):
    """Prompt da sugestao.

    O planejado entra como FATO, nao como pergunta: o modelo nao decide o que
    vem depois, ele explica o que ja' esta decidido e o liga ao que aconteceu na
    ultima aula.
    """
    partes = [
        "Você ajuda um professor a se preparar para a próxima aula de uma "
        "turma.",
        "",
        "Escreva UM parágrafo curto, no máximo três frases, em português. Fale "
        "direto com ele. Ele vai ler isso de relance antes de entrar na sala.",
        "",
        "Regras que você não pode quebrar:",
        "",
        "1. O conteúdo da próxima aula JÁ ESTÁ DECIDIDO pelo professor e está "
        "abaixo. Você não escolhe o assunto, não sugere outro nem completa a "
        "sequência com o que costuma vir depois no currículo.",
        "2. Use APENAS o que está abaixo. Não invente o que foi dado na última "
        "aula nem o que virá depois desta.",
        "3. Se o histórico indicar que vale retomar algo antes de avançar, diga "
        "isso como SUGESTÃO ('talvez valha', 'pode ser útil'), nunca como "
        "ordem ou obrigação.",
        "4. NÃO avalie o professor, a turma nem o ritmo. Nada de dizer se "
        "rendeu, se está atrasado ou se faltou aprofundar.",
        "5. NÃO cite nenhum aluno.",
        "6. Não use títulos nem listas. Só o parágrafo.",
        "",
        f"Conteúdo planejado para a próxima aula: {item['titulo']}",
    ]
    if item.get("data"):
        partes.append(f"Data da próxima aula: {item['data']}")
    if item.get("materia"):
        partes.append(f"Matéria: {item['materia']}")
    partes.append("")

    if ultima is not None:
        resumo = (ultima["resumo"] or "").strip()
        ate_onde = (ultima["ate_onde"] or "").strip()
        if resumo or ate_onde:
            partes.append("Última aula desta turma:")
            if resumo:
                partes.append(f"  O que foi dado: {resumo}")
            if ate_onde:
                partes.append(f"  Parou em: {ate_onde}")
        else:
            partes.append(
                "A última aula desta turma não teve conteúdo registrado — não "
                "invente o que foi dado nela."
            )
        partes.append("")

    if tempo and tempo.get("observado"):
        percentuais = tempo["percentuais"]
        partes.append(
            "Como o tempo da última aula foi usado (medido pelo sistema): "
            f"{percentuais['conteudo']}% em conteúdo, "
            f"{percentuais['ordem']}% recolocando ordem."
        )
        partes.append("")

    return "\n".join(partes).strip()


def sugerir_proxima_aula(turma_id, hoje=None, enviar=None):
    """Sugestao pra proxima aula da turma. None sem cronograma.

    None significa "nao ha plano pra ler". Gerar sugestao sem cronograma seria
    cair no cenario que a trava do continuidade.py existe pra impedir: o modelo
    inventando a sequencia pedagogica.
    """
    hoje = hoje or datetime.date.today()

    cronograma = buscar_cronograma(turma_id)
    if cronograma is None:
        return None

    item = _proximo_item(cronograma, hoje)
    if item is None:
        return {
            "turma_id": turma_id,
            "tem_proxima": False,
            "motivo": "Não há próxima aula planejada neste período.",
        }

    if not chave_configurada():
        raise ErroDeSugestao(
            "A chave da IA não está configurada. Sem ela não dá para gerar a "
            "sugestão."
        )

    ultima = _ultima_aula_da_turma(turma_id)
    tempo = repartir_tempo_da_sessao(ultima["id"]) if ultima is not None else None

    prompt = _montar_prompt(item, ultima, tempo)

    enviar = enviar or _enviar_ao_gemini
    try:
        bruto = enviar(prompt, MODELO_PADRAO, os.environ[_VARIAVEL_DA_CHAVE].strip())
    except Exception as erro:
        logger.warning("[ia] falha ao sugerir a proxima aula: %r", erro)
        raise ErroDeSugestao(
            "Não foi possível gerar a sugestão agora. Tente de novo em alguns "
            "instantes."
        ) from erro

    texto = (bruto or "").strip()
    if texto.startswith("```"):
        texto = "\n".join(
            linha for linha in texto.splitlines() if not linha.startswith("```")
        ).strip()
    texto = texto[:LIMITE_DE_TEXTO]
    if not texto:
        raise ErroDeSugestao("O modelo devolveu uma sugestão vazia.")

    return {
        "turma_id": turma_id,
        "tem_proxima": True,
        "conteudo_planejado": item["titulo"],
        "data": item["data"],
        "materia": item.get("materia"),
        "sugestao": texto,
        "modelo": MODELO_PADRAO,
    }
