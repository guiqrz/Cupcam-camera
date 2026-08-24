"""Resumo da aula pro aluno, em formato adaptavel (feature F7).

Nasce de duas ideias trazidas por professores em 24/08/2026: o modulo do
estudante (Benones) e o material de apoio adaptado pro aluno com laudo (Chris).

O QUE ESTA FEATURE E' — E O QUE ELA NAO E'
------------------------------------------
E': o resumo do que foi dado na aula, escrito pro ALUNO ler, em formatos
alternativos conforme a necessidade dele.

NAO E': acesso do aluno ao app. O login de aluno foi adiado explicitamente pelo
dono em 24/08/2026 ("o login eu farei so' depois, agora eu quero apenas ver
como vai ficar"). Enquanto ele nao existe, quem chama estas funcoes e' o
PROFESSOR, pela tela dele, vendo a previa do que o aluno veria.

A TRAVA DO BOTAO PUBLICAR
-------------------------
Nada aqui vai pro aluno sozinho. As funcoes DEVOLVEM texto; a publicacao e' uma
acao explicita do professor, depois de ler.

Nao e' formalidade. A transcricao bruta pega o professor errando, brincadeira
interna da sala, aluno citado pelo nome. Sem esse botao, o professor perde o
controle do que a turma le dele — e uma ferramenta que ameaca o professor morre
tao rapido quanto uma que da' trabalho a mais.

Por isso este modulo NAO grava nada e NAO tem rota de publicacao: quando o
login existir, a publicacao sera' decisao nova, com desenho proprio.

OS FORMATOS
-----------
O formato adaptado e' uma variacao do PROMPT, nao um sistema a parte. Isso
importa: o conteudo e' o mesmo pra todo mundo, muda a forma de apresentar.
Nenhum aluno recebe menos materia por causa do laudo dele.

E serve quem nao tem laudo nenhum: quem faltou, quem nao entendeu, quem quer
revisar antes da prova.
"""

import logging
import os

from cupcam.ia.chat import MODELO_PADRAO, _enviar_ao_gemini, chave_configurada
from cupcam.persistencia import banco

logger = logging.getLogger("cupcam")

LIMITE_DE_TEXTO = 6000
_VARIAVEL_DA_CHAVE = "GEMINI_API_KEY"

# Cada formato e' um par (rotulo pra tela, instrucao pro modelo).
#
# As instrucoes descrevem a FORMA, nunca o publico. O prompt jamais diz "este
# aluno tem TDAH" — diz "escreva em blocos curtos". A diferenca importa: o
# modelo nao precisa saber o diagnostico de ninguem pra formatar um texto, e
# nao mandar o diagnostico e' a forma mais simples de ele nunca vazar no
# resultado.
FORMATOS = {
    "padrao": (
        "Resumo direto",
        "Escreva em parágrafos corridos, num tom claro e direto.",
    ),
    "blocos_curtos": (
        "Blocos curtos",
        "Divida em blocos bem curtos, cada um com um subtítulo de poucas "
        "palavras. Comece cada bloco pela ideia principal. Marque com "
        "'IMPORTANTE:' o que for essencial para entender o resto. Frases "
        "curtas, uma ideia por frase.",
    ),
    "linguagem_literal": (
        "Linguagem literal",
        "Escreva de forma literal e objetiva. NÃO use ironia, metáfora, "
        "figura de linguagem, expressão idiomática nem duplo sentido. Se um "
        "termo puder ser entendido de duas formas, escolha outro. Explique "
        "cada termo técnico na primeira vez que aparecer.",
    ),
    "passo_a_passo": (
        "Passo a passo",
        "Organize como uma sequência numerada de passos, do começo ao fim, "
        "como um roteiro de estudo. Cada passo diz uma coisa só.",
    ),
}

FORMATO_PADRAO = "padrao"


class ErroDeResumo(Exception):
    """Falha ao gerar o resumo. Mensagem FIXA, nunca str(erro) do SDK.

    Mesma regra de ia/chat.py: este texto chega ao navegador, e o erro cru do
    google-genai carrega o response_json inteiro da API do Google junto
    (OWASP A10:2025).
    """


def _texto_valido(bruto):
    texto = (bruto or "").strip()
    if texto.startswith("```"):
        linhas = [linha for linha in texto.splitlines() if not linha.startswith("```")]
        texto = "\n".join(linhas).strip()
    return texto[:LIMITE_DE_TEXTO]


def _montar_prompt(conteudo, formato, turma=None, materia=None, data=None):
    """Prompt do resumo pro aluno.

    A materia-prima e' o CONTEUDO JA REGISTRADO da aula (feature C), nunca a
    transcricao crua. Isso e' deliberado: a transcricao tem a fala do professor
    inteira, com o que ele errou e retomou, a conversa paralela e o nome de
    quem ele chamou. O registro ja' e' a destilacao pedagogica daquilo.
    """
    _rotulo, instrucao = FORMATOS[formato]

    partes = [
        "Você escreve um resumo de aula para o ALUNO estudar.",
        "",
        "Quem vai ler é um estudante que esteve nessa aula, ou que faltou e "
        "quer saber o que perdeu. Fale direto com ele.",
        "",
        f"Formato: {instrucao}",
        "",
        "Regras que você não pode quebrar:",
        "",
        "1. Use APENAS o que está no registro abaixo. NÃO acrescente matéria "
        "que não foi dada, mesmo que você conheça o assunto e a continuação "
        "pareça óbvia. O aluno vai estudar por isso.",
        "2. NÃO invente exemplo, exercício, data nem definição que não esteja "
        "no registro.",
        "3. NÃO mencione nenhuma pessoa — nem o professor, nem colegas, nem "
        "quem faltou ou participou.",
        "4. NÃO fale de comportamento, atenção, frequência nem nota.",
        "5. Se o registro for curto demais para um resumo útil, escreva o "
        "pouco que há e diga que a aula tem pouco material registrado. Não "
        "encha com frase genérica.",
        "6. Não escreva introdução do tipo 'Aqui está o resumo'. Comece pelo "
        "conteúdo.",
        "",
    ]

    identificacao = []
    if turma:
        identificacao.append(f"Turma: {turma}")
    if materia:
        identificacao.append(f"Matéria: {materia}")
    if data:
        identificacao.append(f"Data da aula: {data}")
    if identificacao:
        partes.extend(identificacao)
        partes.append("")

    partes.append("Registro da aula:")
    partes.append("")

    topicos = [t for t in (conteudo.get("topicos") or []) if t]
    if topicos:
        partes.append(f"Tópicos: {', '.join(topicos)}")
    resumo = (conteudo.get("resumo") or "").strip()
    if resumo:
        partes.append(f"Resumo do professor: {resumo}")
    ate_onde = (conteudo.get("ate_onde") or "").strip()
    if ate_onde:
        partes.append(f"A aula parou em: {ate_onde}")

    return "\n".join(partes).strip()


def _contexto_da_sessao(sessao_id):
    """Turma, materia e data da aula — so' pra situar o aluno no prompt.

    Tudo opcional: sessao sem aula agendada nao tem materia, e isso nao impede
    o resumo. Devolve dict vazio quando a sessao nao existe.
    """
    with banco.get_connection() as conn:
        linha = conn.execute(
            """SELECT t.nome AS turma, m.nome AS materia,
                      s.iniciada_em AS data
                 FROM sessoes s
                 LEFT JOIN turmas t ON t.id = s.turma_id
                 LEFT JOIN aulas a ON a.id = s.aula_id
                 LEFT JOIN materias m ON m.id = a.materia_id
                WHERE s.id = ?""",
            (sessao_id,),
        ).fetchone()
    if linha is None:
        return {}
    contexto = dict(linha)
    if contexto.get("data"):
        # So' a data, sem hora: o horario em que a aula rodou nao diz nada ao
        # aluno, e o modelo repete o que recebe (bug real de 06/08/2026, em que
        # ele copiou o timestamp inteiro pro texto).
        contexto["data"] = str(contexto["data"])[:10]
    return contexto


def gerar_resumo_da_aula(sessao_id, formato=FORMATO_PADRAO, enviar=None):
    """Resumo de UMA aula, no formato pedido.

    Devolve dict com `texto`, `formato`, `rotulo` e `modelo`. NAO grava nada e
    NAO publica: quem decide o que a turma le e' o professor.

    Levanta ErroDeResumo quando a aula nao tem conteudo registrado — sem
    material, um "resumo" seria invencao pura, e o aluno estudaria por ele.
    """
    if formato not in FORMATOS:
        raise ErroDeResumo(
            f"formato desconhecido: {formato!r}. "
            f"Use um de: {', '.join(FORMATOS)}"
        )

    if not chave_configurada():
        raise ErroDeResumo(
            "A chave da IA não está configurada. Sem ela não dá para gerar o "
            "resumo."
        )

    conteudo = banco.buscar_conteudo_da_sessao(sessao_id)
    if conteudo is None or not (conteudo.get("topicos") or conteudo.get("resumo")):
        raise ErroDeResumo(
            "Esta aula não tem conteúdo registrado. Sem material, qualquer "
            "resumo seria invenção — e o aluno estudaria por ele."
        )

    # `buscar_conteudo_da_sessao` devolve so' o conteudo: turma, materia e data
    # vivem em `sessoes`/`aulas`. Sao opcionais no prompt (servem pra situar o
    # aluno), entao a falta de qualquer uma nao impede o resumo.
    contexto = _contexto_da_sessao(sessao_id)

    prompt = _montar_prompt(
        conteudo,
        formato,
        turma=contexto.get("turma"),
        materia=contexto.get("materia"),
        data=contexto.get("data"),
    )

    enviar = enviar or _enviar_ao_gemini
    try:
        bruto = enviar(prompt, MODELO_PADRAO, os.environ[_VARIAVEL_DA_CHAVE].strip())
    except Exception as erro:
        logger.warning("[ia] falha ao gerar o resumo pro aluno: %r", erro)
        raise ErroDeResumo(
            "Não foi possível gerar o resumo agora. Tente de novo em alguns "
            "instantes."
        ) from erro

    texto = _texto_valido(bruto)
    if not texto:
        raise ErroDeResumo("O modelo devolveu um resumo vazio.")

    return {
        "sessao_id": sessao_id,
        "formato": formato,
        "rotulo": FORMATOS[formato][0],
        "texto": texto,
        "modelo": MODELO_PADRAO,
        "publicado": False,
    }


def listar_formatos():
    """Formatos disponiveis, pra tela montar o seletor.

    Devolve rotulo e descricao — nunca o publico-alvo. A tela nao deve dizer
    "formato pra TDAH": ela diz "blocos curtos". O aluno escolhe o que funciona
    pra ele sem precisar se declarar, e um colega que olhe a tela por cima do
    ombro nao le diagnostico nenhum.
    """
    return [
        {"id": chave, "rotulo": rotulo, "descricao": instrucao}
        for chave, (rotulo, instrucao) in FORMATOS.items()
    ]
