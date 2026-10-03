"""Material de estudo adaptado a ficha de apoio de UM aluno (fatia 1).

🔴 A FERRAMENTA DE MAIOR RISCO DO PROJETO. Leia isto antes de mexer.

## O que ela faz, e o que ela quebra

Devolve o conteudo das ultimas aulas JUNTO com a ficha de apoio do aluno, pro
modelo redigir um material adaptado. Isso atravessa a **trava 3 do
`cupcam/gestao/fichas.py`**, aprovada pelo dono em 24/08/2026:

> "NUNCA entra em texto gerado por IA. [...] ficha e' individual e de saude, e
> nao chega nem perto do prompt."

**O dono autorizou a quebra em 05/09/2026**, perguntado duas vezes e com as
alternativas na mesa. Ele recusou: (a) so' o campo `adaptacoes` sem
diagnostico, (b) ficha inteira sem restricao de texto, (c) nao usar ficha
nenhuma. Escolheu: **a IA recebe a ficha INTEIRA, com o diagnostico, e nunca
menciona o laudo no texto**.

Ressalvas factuais levantadas na epoca e assumidas por ele: revisores humanos
do Google podem ler submissoes (`.env.example:11`); LGPD art. 11 exige base
legal propria pra dado sensivel de menor, e o consentimento da escola cobre
chamada facial — ele confirmou que cobre tambem este uso; e o material sai do
app e vai pro aluno, o que a restricao de texto resolve.

## As 7 travas desta feature

Substituem as travas 3 e 4 do `fichas.py` **para este caso e so' ele**. A
**trava 1 (nunca cruza com engajamento) fica intacta e nao e' negociavel**.

1. o texto gerado NUNCA menciona o diagnostico — instrucao dura no prompt E
   verificacao programatica na saida (`contem_diagnostico`)
2. so' por acao explicita do professor, nunca automatico nem em lote
3. UM aluno por vez (lote seria exportacao em massa: trava 4 do fichas.py)
4. nunca cruza com engajamento, presenca ou comportamento
5. o material nao leva nome nem RA no corpo
6. nada e' persistido — vive na conversa
7. toda leitura de ficha pela IA e' registrada no log, com data

## Herdado de `material.py` (a "trava mais dura do projeto")

Aula sem registro e' DECLARADA, nunca escondida nem trocada por uma mais
antiga; `quantidade` conta aulas que ACONTECERAM, nao aulas com registro; e a
ferramenta **le e devolve dict, NUNCA chama IA** — quem redige e' o modelo, na
conversa, com os registros a' vista, pra uma frase inventada ser visivelmente
invencao.
"""

import logging
import unicodedata

from cupcam.gestao import escopo as esc
from cupcam.gestao import fichas as gestao_fichas
from cupcam.ia.ferramentas._comum import _texto
from cupcam.ia.ferramentas.material import _buscar_conteudo_das_aulas
from cupcam.persistencia.banco import get_connection

logger = logging.getLogger(__name__)

# Instrucao que viaja JUNTO do dado sensivel, e nao so' no prompt do sistema.
# Na hora de redigir, a instrucao do topo esta a milhares de tokens de
# distancia; esta fica na frente do modelo junto da ficha que ele acabou de
# receber.
REGRA_DO_TEXTO = (
    "Este material vai para o ALUNO ler. NUNCA mencione o diagnóstico, o laudo, "
    "a sigla, nem uma paráfrase reconhecível dele ('alunos com dificuldade de "
    "leitura como a sua'). O aluno não pode descobrir o próprio laudo por um "
    "material de estudo, e um colega não pode deduzi-lo se o papel circular. "
    "Não escreva o nome nem o RA do aluno no corpo do texto: o professor sabe "
    "para quem pediu. Use a ficha apenas para DECIDIR o formato — texto mais "
    "curto, passo a passo, exemplo concreto, mais espaço entre as linhas."
)


def _sem_acento(texto):
    return "".join(
        letra
        for letra in unicodedata.normalize("NFKD", texto)
        if not unicodedata.combining(letra)
    )


def contem_diagnostico(texto):
    """Os tipos de apoio que aparecem no texto. Lista vazia = texto limpo.

    A verificacao e' programatica de proposito: instrucao no prompt e' defesa,
    nao garantia, e aqui o custo de falhar e' um aluno descobrir o proprio
    laudo por um material de estudo.

    Compara sem acento e sem `_` porque a lista guarda "deficiencia_visual" e o
    texto escreveria "deficiência visual" — comparar cru deixaria passar
    exatamente o caso que importa.

    O que ela NAO pega: parafrase que nao usa a palavra ("pessoas que se
    distraem facil"). Contra isso so' existe a instrucao — daí ela vir junto do
    dado, e nao apenas no prompt do sistema.
    """
    achatado = _sem_acento((texto or "").lower())
    encontrados = []
    for tipo in gestao_fichas.TIPOS_DE_APOIO:
        if tipo == "outro":
            # "outro" e' rotulo interno de preenchimento, nao diagnostico:
            # procurar a palavra no texto daria falso positivo em qualquer
            # frase comum ("de outro jeito").
            continue
        alvo = _sem_acento(tipo.replace("_", " "))
        if alvo in achatado:
            encontrados.append(tipo)
    return encontrados


def _dados_do_aluno(ra):
    with get_connection() as conn:
        linha = conn.execute(
            """SELECT a.ra, a.nome, a.turma_id, t.nome AS turma
                 FROM alunos a
                 JOIN turmas t ON t.id = a.turma_id
                WHERE a.ra = ?""",
            (ra,),
        ).fetchone()
    return dict(linha) if linha else None


def _gerar_material_adaptado(argumentos):
    """Conteudo das ultimas aulas + ficha do aluno, pro modelo redigir.

    NAO chama IA. Devolve dict, como a irma `buscar_conteudo_das_aulas`: quem
    redige e' o modelo, na conversa, com os registros a' vista.
    """
    ra = _texto(argumentos.get("ra"))
    if not ra:
        return {
            "ok": False,
            "erro": (
                "informe o RA do aluno. Um aluno por vez — não existe geração "
                "em lote para a turma inteira."
            ),
        }

    aluno = _dados_do_aluno(ra)
    escopo = esc.escopo_atual()
    # Papeis: aluno de turma onde o professor nao da' aula responde igual a
    # aluno inexistente -- a ficha (laudo, necessidades) nao pode vazar.
    if not aluno or (escopo is not None and not esc.pode_ver_aluno(escopo, ra)):
        return {"ok": False, "erro": f"não existe aluno com RA {ra}"}

    # O conteudo vem da ferramenta irma, com as travas dela intactas: aula sem
    # registro declarada, quantidade contando aulas que aconteceram, nada
    # completado pra tras.
    conteudo = _buscar_conteudo_das_aulas(
        {
            "turma": aluno["turma"],
            "quantidade": argumentos.get("quantidade"),
        }
    )
    if not conteudo.get("ok"):
        return conteudo

    ficha = gestao_fichas.buscar_ficha(ra)

    # Trava 7: dado sensivel saindo do app precisa de rastro. Loga o RA e o
    # fato da leitura — nunca o conteudo da ficha, que e' justamente o que nao
    # pode ficar espalhado em arquivo de log.
    if ficha:
        logger.info(
            "[ia] ficha de apoio do RA %s lida para gerar material adaptado", ra
        )

    resposta = {
        "ok": True,
        "turma": aluno["turma"],
        "aulas": conteudo.get("aulas", []),
        # Repassado da irma, e nao recalculado: ela so' afirma a materia quando
        # UMA domina E toda aula aproveitada tem materia conhecida — rotular
        # parcialmente o material do aluno e' pior que nao rotular.
        "materia_predominante": conteudo.get("materia_predominante"),
        # Aula sem registro e' DECLARADA, nunca escondida: sem isso o aluno
        # estudaria achando que viu tudo.
        "aulas_sem_registro": conteudo.get("aulas_sem_registro", []),
        "regra_do_texto": REGRA_DO_TEXTO,
    }
    if conteudo.get("aviso"):
        resposta["aviso"] = conteudo["aviso"]

    if ficha is None:
        # Ficha ausente NAO e' "aluno sem necessidade" — e' "sem ficha
        # cadastrada". Afirmar o primeiro seria inventar um diagnostico por
        # omissao (mesma regra de gestao/fichas.py:buscar_ficha).
        resposta["ficha"] = None
        resposta["aviso_da_ficha"] = (
            f"O aluno de RA {ra} não tem ficha de apoio cadastrada. Isso NÃO "
            "significa que ele não precisa de apoio — significa que ninguém "
            "preencheu a ficha. Gere o material normalmente, sem adaptação "
            "específica, e diga isso ao professor."
        )
    else:
        resposta["ficha"] = {
            "tipos_de_apoio": ficha.get("tipos_de_apoio", []),
            "adaptacoes": ficha.get("adaptacoes") or "",
            "descricao": ficha.get("descricao") or "",
        }

    return resposta
