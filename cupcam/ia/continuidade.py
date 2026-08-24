"""Costura a continuidade de uma turma: "onde eu parei aqui?" (feature D).

Le os registros que a feature C ja gravou (`conteudos_aula`) e pede ao modelo UM
paragrafo dizendo onde a turma parou. Nasce de conteudo.py e segue o mesmo
contrato: fronteira com o modelo, NAO toca no banco, valida o retorno e nunca
confia no prompt sozinho.

Uma diferenca de forma: aqui a saida e' texto, nao JSON. O registro da aula
produz campos que o codigo consulta depois; este paragrafo so' o professor le.

POR QUE A TRAVA AQUI E' MAIS DURA QUE NO REGISTRO DA AULA
---------------------------------------------------------
No registro, o modelo tinha a transcricao na frente e o pedido era descrever o
que estava ali. Aqui ele recebe duas ou tres aulas resumidas e a pergunta e'
sobre CONTINUIDADE — que e' o convite direto a completar a sequencia com o que
"deveria" vir depois.

E o material real e' escasso. Leitura do banco em 06/08/2026: das seis linhas de
`conteudos_aula`, tres tinham `fonte = 'nenhuma'` (aula sem transcricao nem
quadro) e uma tinha fonte valida mas `topicos` e `ate_onde` vazios — era uma
aula que so' falou de chamada, e a feature C corretamente se recusou a inventar
conteudo pedagogico onde nao houve. Sobravam DUAS aulas uteis na melhor turma.

Passar essas linhas vazias adiante seria pedir continuidade a partir de nada. Por
isso o filtro de `_aulas_uteis` roda ANTES de qualquer chamada ao modelo.
"""

import hashlib
import json
import logging
import os

from cupcam.ia import chat, preferencias
from cupcam.ia.conteudo import LIMITE_DE_TEXTO
from cupcam.ia.prompt import montar_prompt_da_continuidade

logger = logging.getLogger("cupcam")

# Teto de aulas enviadas ao modelo. "Onde parei" se responde com as ultimas
# aulas, nao com o semestre: mandar o historico inteiro so' encareceria a
# chamada e diluiria o que importa, que e' o fim da sequencia.
LIMITE_DE_AULAS = 5

# Fonte que a feature C grava quando a aula nao teve transcricao nem quadro.
# A linha existe pra aula aparecer no historico, mas nao carrega conteudo.
FONTE_SEM_MATERIAL = "nenhuma"


class ErroDeContinuidade(Exception):
    """Falha ao costurar a continuidade.

    Quem chama mostra os registros crus assim mesmo — a tela do professor
    funciona sem o paragrafo, e essa e' a garantia de que uma falha da IA nunca
    esconde o dado real.
    """


def _tem_conteudo(aula):
    """A aula diz alguma coisa sobre o que foi ensinado?

    Duas checagens, porque uma so' deixa passar exatamente o caso visto no banco
    real: `fonte` valida (a IA rodou) mas todos os campos vazios (ela nao achou
    conteudo pedagogico pra registrar). Do ponto de vista do paragrafo, essa
    linha e' tao vazia quanto a que nunca teve material.

    O `resumo` conta como conteudo: uma aula pode ter resumo bom e `ate_onde`
    vazio quando nao deu pra saber onde parou — a regra 2 do prompt do conteudo
    manda deixar vazio em vez de inventar. Descartar essa aula jogaria fora
    material legitimo.
    """
    if (aula.get("fonte") or "").strip() == FONTE_SEM_MATERIAL:
        return False

    tem_topicos = any(
        isinstance(t, str) and t.strip() for t in (aula.get("topicos") or [])
    )
    tem_resumo = bool((aula.get("resumo") or "").strip())
    tem_ate_onde = bool((aula.get("ate_onde") or "").strip())
    return tem_topicos or tem_resumo or tem_ate_onde


def aulas_uteis(conteudos, limite=LIMITE_DE_AULAS):
    """Os registros que valem virar prompt, do mais recente pro mais antigo.

    Publica de proposito: o montador da tela usa a MESMA lista pra decidir se
    mostra o card, e duas regras diferentes de "aula util" fariam a tela e o
    modelo discordarem sobre o que existe.

    Preserva a ordem que veio de `listar_conteudos_da_turma` (mais recente
    primeiro) — o prompt declara essa ordem ao modelo, e inverte-la aqui faria
    ele apontar uma aula do comeco como o ponto de parada.
    """
    return [aula for aula in (conteudos or []) if _tem_conteudo(aula)][:limite]


def chave_da_continuidade(aulas, turma=None, materia=None, modelo=None):
    """Impressao digital do que vai virar prompt. Muda isto, o cache cai.

    A regra e' simples: entra na chave TUDO que o modelo enxerga, e so' isso.

    - Campo de fora que entrasse aqui (o `editado_em` de uma aula, por exemplo)
      invalidaria o cache sem o texto ter motivo pra mudar — chamada paga ao
      Gemini pra reescrever o mesmo paragrafo.
    - Campo do prompt que ficasse de fora e' pior: o material mudaria e a tela
      continuaria mostrando o paragrafo velho, que e' justamente o erro que um
      cache por tempo cometeria.

    `modelo` entra porque a tela mostra quem escreveu o texto e porque trocar o
    modelo nas Configuracoes precisa render um paragrafo novo — o mesmo material
    lido por outro modelo da outra resposta.

    sha256 e nao o hash embutido do Python: `hash()` de str muda a cada processo
    (PYTHONHASHSEED), o que faria o cache do banco ser descartado a cada reinicio
    da API. sort_keys deixa a serializacao estavel entre versoes do dicionario.
    """
    material = [
        {
            "sessao_id": aula.get("sessao_id"),
            "topicos": aula.get("topicos") or [],
            "resumo": aula.get("resumo") or "",
            "ate_onde": aula.get("ate_onde") or "",
            "fonte": aula.get("fonte") or "",
        }
        for aula in aulas
    ]

    bruto = json.dumps(
        {"turma": turma, "materia": materia, "modelo": modelo, "aulas": material},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(bruto.encode("utf-8")).hexdigest()


def _texto_valido(bruto):
    """Resposta do modelo virada num paragrafo limpo, ou string vazia.

    Corta no mesmo limite do registro da aula: o paragrafo cabe numa tela, e um
    retorno defeituoso de 200 KB nao pode chegar ao navegador.
    """
    if not isinstance(bruto, str):
        return ""
    return bruto.strip()[:LIMITE_DE_TEXTO]


def gerar_continuidade(conteudos, turma=None, materia=None, enviar=None):
    """Pede ao modelo o paragrafo de "onde parei". Devolve paragrafo e modelo.

    `conteudos` e' o que `banco.listar_conteudos_da_turma` devolveu — cru, sem
    filtro. Filtrar aqui dentro (e nao exigir que quem chama filtre) e' o que
    garante que nenhum caminho futuro escape da trava por esquecimento.

    Levanta ErroDeContinuidade quando nao ha aula util, quando falta chave,
    quando a rede falha ou quando o modelo devolve texto vazio. Quem chama
    mostra os registros crus e segue.

    `enviar` e' injetavel pro teste rodar sem rede, mesmo padrao de
    conteudo.gerar_conteudo e chat.responder_na_conversa.
    """
    aulas = aulas_uteis(conteudos)

    # A trava principal. Sem aula util nao chamamos o modelo: pedir "onde a
    # turma parou" sem registro nenhum e' o cenario que produz alucinacao pura —
    # ele descreveria uma sequencia plausivel de aulas que nunca aconteceram.
    if not aulas:
        raise ErroDeContinuidade(
            "esta turma ainda não tem aula com conteúdo registrado"
        )

    if not chat.chave_configurada():
        raise ErroDeContinuidade(
            "assistente não configurado: defina GEMINI_API_KEY no .env para "
            "resumir onde a turma parou"
        )

    enviar = enviar or chat._enviar_ao_gemini
    modelo = preferencias.ler_modelo()
    prompt = montar_prompt_da_continuidade(aulas, turma=turma, materia=materia)

    try:
        bruto = enviar(prompt, modelo, os.environ["GEMINI_API_KEY"].strip())
    except Exception as erro:
        # Mensagem fixa, nao str(erro): este texto chega ao navegador do
        # professor pelo campo `erro_ia` da rota de continuidade, e o erro cru
        # do SDK traz o response_json da API do Google junto (OWASP A10:2025).
        # O erro real fica no log, e o `from erro` preserva a cadeia.
        logger.warning("[ia] falha ao resumir onde a turma parou: %r", erro)
        raise ErroDeContinuidade(
            "Nao foi possivel resumir onde a turma parou agora."
        ) from erro

    paragrafo = _texto_valido(bruto)
    if not paragrafo:
        # Resposta vazia nao vira paragrafo vazio na tela: quem chama precisa
        # saber que falhou pra mostrar so' os registros crus, sem um espaco em
        # branco onde deveria haver texto.
        logger.warning("[continuidade] modelo devolveu resposta vazia")
        raise ErroDeContinuidade("o modelo não devolveu um resumo válido")

    return {
        "paragrafo": paragrafo,
        "modelo": modelo,
        "aulas_consideradas": len(aulas),
    }
