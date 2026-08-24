"""Rascunho do conselho de classe (F2) e boletim pra familia (F3).

Fica separado de `ia/conteudo.py` e `ia/continuidade.py` pela mesma razao que
eles sao separados entre si: cada um tem uma fronteira diferente com o modelo.
Aqui a materia-prima e' um PERIODO inteiro (um bimestre), nao uma aula nem uma
sequencia curta.

POR QUE ESTE E' O MODULO DE MAIOR RISCO DO PROJETO
--------------------------------------------------
O `CLAUDE.md` ja' marca o material pro aluno como "o unico artefato que sai do
app pro aluno". Estes dois saem mais longe ainda:

- o conselho vira DOCUMENTO OFICIAL da escola, assinado pelo professor
- o boletim vai pra CASA das familias

Os outros artefatos gerados erram pra dentro: o professor ve na tela e corrige.
Estes erram pra fora. Uma frase inventada aqui vira registro academico ou
chega na mesa de um pai.

As travas que sustentam isso, e que nao podem ser afrouxadas sem decisao nova:

1. NADA e' enviado automaticamente. As duas funcoes DEVOLVEM texto; quem
   decide publicar e' o professor, apertando um botao, depois de ler.
2. O modelo so' ve o que esta no banco. Nao ha busca externa, nao ha "complete
   com o que costuma ser dado".
3. Aula sem conteudo registrado e' DECLARADA no prompt, nunca omitida. No banco
   real de 24/08/2026, 22 das 28 sessoes do periodo nao tinham registro — e' o
   caso dominante, nao a excecao.
4. NENHUM nome de aluno atravessa. O prompt do conselho recebe frequencia
   AGREGADA da turma; o do boletim nao recebe nem isso.
5. Periodo sem nenhuma aula NAO chama o modelo. Pedir um relatorio de bimestre
   a partir de zero registro e' o convite perfeito pra alucinacao.
"""

import logging
import os

from cupcam.ia.chat import MODELO_PADRAO, _enviar_ao_gemini, chave_configurada
from cupcam.ia.prompt import montar_prompt_do_boletim, montar_prompt_do_conselho
from cupcam.persistencia import banco

logger = logging.getLogger("cupcam")

# Teto do texto devolvido. O modelo as vezes ignora "dois a quatro paragrafos" e
# escreve uma dissertacao; cortar aqui evita que a tela receba algo que nao cabe
# em formulario nenhum.
LIMITE_DE_TEXTO = 8000

_VARIAVEL_DA_CHAVE = "GEMINI_API_KEY"


class ErroDeRelatorio(Exception):
    """Falha ao montar o rascunho. A API devolve como 4xx/5xx.

    Mensagem FIXA, nunca str(erro) do SDK — mesma regra de ia/chat.py: este
    texto chega ao navegador do professor, e o erro cru do google-genai carrega
    o response_json inteiro da API do Google junto (OWASP A10:2025).
    """


def _texto_valido(bruto):
    """Corta cerca de codigo e teto de tamanho. Devolve "" se nao sobrar nada."""
    texto = (bruto or "").strip()
    if texto.startswith("```"):
        # O modelo devolve ```...``` mesmo mandado nao devolver — mesmo
        # comportamento tratado em ia/conteudo.py.
        linhas = [linha for linha in texto.splitlines() if not linha.startswith("```")]
        texto = "\n".join(linhas).strip()
    return texto[:LIMITE_DE_TEXTO]


def _frequencia_media_da_turma(turma_id, inicio, fim):
    """Percentual medio de presenca da turma no periodo, ou None.

    AGREGADO, sempre. Devolve um numero sobre a turma inteira — nenhum RA, nenhum
    nome. E' o unico dado de presenca que o prompt do conselho ve, e o do
    boletim nao ve nem este.
    """
    with banco.get_connection() as conn:
        linha = conn.execute(
            """SELECT COUNT(*) AS total, SUM(c.presente) AS presentes
                 FROM chamada c
                 JOIN sessoes s ON s.id = c.sessao_id
                WHERE s.turma_id = ?
                  AND s.iniciada_em >= ?
                  AND s.iniciada_em < date(?, '+1 day')""",
            (turma_id, inicio, fim),
        ).fetchone()

    if not linha or not linha["total"]:
        return None
    return round((linha["presentes"] or 0) / linha["total"] * 100)


def _nome_da_turma(turma_id):
    turma = banco.buscar_turma_por_id(turma_id)
    return turma["nome"] if turma else None


def _gerar(prompt, enviar):
    """Chama o modelo e devolve texto limpo. Traduz qualquer falha."""
    if not chave_configurada():
        raise ErroDeRelatorio(
            "A chave da IA não está configurada. Sem ela não dá para gerar o "
            "rascunho."
        )

    enviar = enviar or _enviar_ao_gemini
    try:
        bruto = enviar(prompt, MODELO_PADRAO, os.environ[_VARIAVEL_DA_CHAVE].strip())
    except Exception as erro:
        # Mensagem fixa: ver o docstring de ErroDeRelatorio.
        logger.warning("[ia] falha ao gerar o rascunho do periodo: %r", erro)
        raise ErroDeRelatorio(
            "Não foi possível gerar o rascunho agora. Tente de novo em alguns "
            "instantes."
        ) from erro

    texto = _texto_valido(bruto)
    if not texto:
        raise ErroDeRelatorio("O modelo devolveu um rascunho vazio.")
    return texto


def _carregar_aulas(turma_id, inicio, fim):
    """Aulas do periodo, com a checagem que impede relatorio sobre o nada."""
    aulas = banco.listar_sessoes_da_turma_no_periodo(turma_id, inicio, fim)
    if not aulas:
        raise ErroDeRelatorio(
            "Nenhuma aula desta turma foi registrada no período escolhido. "
            "Sem aula não há o que relatar."
        )
    return aulas


def _resumo_do_material(aulas):
    """Quantas aulas houve e quantas tem conteudo — pra tela ser honesta.

    A tela mostra isso ao lado do rascunho para o professor saber sobre QUANTO
    material o texto foi escrito antes de assinar. Sem esse par de numeros, um
    rascunho bonito montado sobre duas aulas parece tao solido quanto um
    montado sobre vinte.
    """
    com_conteudo = sum(
        1 for aula in aulas if (aula.get("topicos") or aula.get("resumo"))
    )
    return {
        "aulas_no_periodo": len(aulas),
        "aulas_com_conteudo": com_conteudo,
        "aulas_sem_conteudo": len(aulas) - com_conteudo,
    }


def gerar_rascunho_do_conselho(turma_id, inicio, fim, periodo=None, enviar=None):
    """Rascunho do relatorio de conselho de classe (F2).

    `inicio` e `fim` sao "AAAA-MM-DD", com o fim inclusivo. `periodo` e' o
    rotulo que o professor ve ("3o bimestre"); so' entra no prompt.

    Devolve dict com `texto`, `modelo` e o resumo do material. NAO grava nada e
    NAO envia nada: o professor le, corrige e cola onde quiser.
    """
    aulas = _carregar_aulas(turma_id, inicio, fim)
    frequencia = _frequencia_media_da_turma(turma_id, inicio, fim)

    prompt = montar_prompt_do_conselho(
        aulas,
        turma=_nome_da_turma(turma_id),
        periodo=periodo,
        presenca=f"{frequencia}%" if frequencia is not None else None,
    )
    texto = _gerar(prompt, enviar)

    return {
        "texto": texto,
        "modelo": MODELO_PADRAO,
        "turma_id": turma_id,
        "periodo": periodo,
        "frequencia_media": frequencia,
        **_resumo_do_material(aulas),
    }


def gerar_boletim_da_familia(turma_id, inicio, fim, periodo=None, enviar=None):
    """Boletim pedagogico da turma pra familia (F3).

    Mesmo material do conselho, outro leitor e outro tom. NENHUM dado de aluno
    atravessa — nem a frequencia agregada que o conselho recebe: numa
    comunicacao que vai pra casa, ela viraria comparacao entre filhos.

    Como o conselho: devolve texto, nao envia nada. Quem manda pra familia e' a
    escola, depois de ler.
    """
    aulas = _carregar_aulas(turma_id, inicio, fim)

    prompt = montar_prompt_do_boletim(
        aulas, turma=_nome_da_turma(turma_id), periodo=periodo
    )
    texto = _gerar(prompt, enviar)

    return {
        "texto": texto,
        "modelo": MODELO_PADRAO,
        "turma_id": turma_id,
        "periodo": periodo,
        **_resumo_do_material(aulas),
    }
