"""Ferramentas que o Cup AI pode EXECUTAR de verdade (tool calling).

Por que este modulo existe: em 02/08/2026 o professor pediu ao assistente que
cadastrasse tres alunos, e o modelo respondeu que tinha cadastrado — sem ter
cadastrado nada. Isso nao e' um bug de prompt: um modelo sem ferramenta so'
produz texto, entao "adicionei" e' a continuacao plausivel da conversa, nunca
um fato. A correcao e' dar a ele funcoes que escrevem no banco e fazer a
resposta depender do RETORNO delas.

Desenho, em tres regras:

1. NUNCA inventar dado. Faltando RA, nome ou turma, a ferramenta recusa e diz o
   que falta — decisao explicita do usuario em 03/08/2026. O RA e' chave
   primaria do aluno em chamada/presenca/historico: um RA inventado grava
   presenca na pessoa errada e da' trabalho manual pra desfazer.

2. NUNCA gravar sem confirmacao. Cadastro guarda nome e RA de MENOR DE IDADE, e
   o CLAUDE.md manda parar antes de qualquer uso novo de dado individual. A
   primeira chamada devolve uma PROPOSTA; so' a segunda, com confirmado=True,
   escreve. O professor confirma o que viu.

3. NUNCA reimplementar a regra de negocio. Quem grava e' cupcam.gestao.alunos,
   ja testado e ja usado pela tela de Administracao e pela pasta entrada/. Aqui
   e' so' a fronteira: validar, traduzir turma -> id e formatar o retorno pro
   modelo.

Escopo do v1 (fechado com o usuario): cadastrar aluno e listar turmas. Deletar e
editar por voz ficam de fora — errar um delete apaga historico de presenca.
"""

from cupcam.gestao import alunos as gestao_alunos
from cupcam.persistencia.banco import get_connection

# Campos que o professor PRECISA fornecer. Nenhum deles tem default nem e'
# deduzido: e' o contrato de "a IA nao inventa dado de aluno".
_CAMPOS_OBRIGATORIOS = ("ra", "nome", "turma")


def _texto(valor):
    """Normaliza um campo vindo do modelo: str limpa, ou "" se ausente/vazio.

    Fala transcrita costuma trazer espaco sobrando, e o modelo as vezes manda
    None ou numero no lugar de string. String vazia (ou so' espaco) e' tratada
    como campo FALTANDO, nao como valor.
    """
    if valor is None:
        return ""
    return str(valor).strip()


def _buscar_turma_por_nome(nome):
    """turma_id pelo nome, sem diferenciar maiuscula. None se nao existir.

    Case-insensitive porque o professor fala "3a" e a turma esta cadastrada como
    "3A" — recusar por causa disso seria pedantismo, nao seguranca.
    """
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id FROM turmas WHERE lower(nome) = lower(?)", (nome,)
        ).fetchone()
    return linha["id"] if linha else None


# --- Executores --------------------------------------------------------------

def _listar_turmas(_argumentos):
    """Turmas cadastradas, pro modelo traduzir "3A" no id que o banco usa.

    Tambem serve pra ele responder "essa turma nao existe, as que existem sao
    X e Y" em vez de so' recusar.
    """
    with get_connection() as conn:
        linhas = conn.execute("SELECT id, nome FROM turmas ORDER BY nome").fetchall()
    return {
        "ok": True,
        "turmas": [{"id": linha["id"], "nome": linha["nome"]} for linha in linhas],
    }


def _achar_anexo(nome_pedido, anexos):
    """Acha o anexo pelo nome do arquivo, sem diferenciar maiuscula.

    A IA copia o nome do jeito que leu ("ANA.JPG" vs "ana.jpg"), e reprovar por
    causa disso seria pedantismo. None quando nao existe — e' o caso de a IA ter
    inventado um anexo que o professor nao mandou.
    """
    alvo = nome_pedido.lower()
    for anexo in anexos or []:
        if _texto(anexo.get("nome")).lower() == alvo:
            return anexo
    return None


def _cadastrar_aluno(
    argumentos, anexos=None, gerar_embedding=None, gerar_thumb=None
):
    """Cadastra um aluno — em duas etapas: propor, depois gravar.

    `anexos` sao os arquivos que o professor mandou na mensagem. A foto NAO vem
    por voz: a IA a referencia pelo NOME DO ARQUIVO, no campo "foto". Como nome
    de arquivo quase nunca identifica a pessoa ("IMG_2024.jpg"), a declaracao
    manda a IA PERGUNTAR de quem e' cada foto antes de decidir — decisao do
    usuario em 03/08/2026. Associar errado poria o rosto de um aluno no RA de
    outro, e o erro so' apareceria semanas depois, na chamada.

    `gerar_embedding`/`gerar_thumb` sao injetaveis pro teste nao precisar de uma
    foto real nem carregar o insightface.

    Retorno, sempre um dict com "ok" (o modelo le isso pra saber o que dizer):
      - ok=False + "faltando": campos que o professor precisa informar
      - ok=False + "precisa_confirmacao" + "proposta": mostre e peca o "pode"
      - ok=False + "erro": turma/foto invalida ou falha na gravacao
      - ok=True: gravado de verdade, com "sem_foto" e "aviso"
    """
    dados = {campo: _texto(argumentos.get(campo)) for campo in _CAMPOS_OBRIGATORIOS}

    faltando = [campo for campo in _CAMPOS_OBRIGATORIOS if not dados[campo]]
    if faltando:
        return {
            "ok": False,
            "faltando": faltando,
            "erro": (
                "faltam dados obrigatórios: "
                + ", ".join(faltando)
                + ". Peça ao professor — não invente nenhum deles, "
                "principalmente o RA."
            ),
        }

    # A turma e' resolvida ANTES da confirmacao: nao faz sentido o professor
    # confirmar um cadastro que vai falhar de qualquer jeito.
    turma_id = _buscar_turma_por_nome(dados["turma"])
    if turma_id is None:
        return {
            "ok": False,
            "erro": (
                f"a turma {dados['turma']!r} não está cadastrada. Use "
                "listar_turmas para ver as que existem e confirme com o professor."
            ),
        }

    # A foto tambem e' resolvida ANTES da confirmacao: o professor precisa ver
    # QUAL arquivo vai virar o rosto daquele RA pra poder confirmar a associacao.
    nome_da_foto = _texto(argumentos.get("foto"))
    anexo = None
    if nome_da_foto:
        anexo = _achar_anexo(nome_da_foto, anexos)
        if anexo is None:
            disponiveis = [_texto(a.get("nome")) for a in anexos or []]
            return {
                "ok": False,
                "erro": (
                    f"não há nenhum anexo chamado {nome_da_foto!r} nesta "
                    + (
                        f"mensagem. Anexos recebidos: {', '.join(disponiveis)}."
                        if disponiveis
                        else "mensagem — o professor não anexou nenhuma foto."
                    )
                    + " Não invente o nome do arquivo: pergunte ao professor."
                ),
            }

    if not argumentos.get("confirmado"):
        proposta = dict(dados)
        if nome_da_foto:
            proposta["foto"] = nome_da_foto
        return {
            "ok": False,
            "precisa_confirmacao": True,
            "proposta": proposta,
            "erro": (
                "nada foi gravado ainda. Mostre estes dados ao professor "
                + (
                    "— incluindo de qual foto é o rosto — "
                    if nome_da_foto
                    else ""
                )
                + "e chame de novo com confirmado=true somente depois que ele "
                "confirmar."
            ),
        }

    # A foto vira embedding + miniatura ANTES de gravar o aluno: assim uma foto
    # ilegivel ou sem rosto recusa o cadastro inteiro, em vez de deixar o aluno
    # gravado e a foto perdida em silencio — o professor acharia que a camera
    # vai reconhece-lo, e so' descobriria na proxima aula.
    embedding = thumb = None
    if anexo is not None:
        gerar_embedding = gerar_embedding or gestao_alunos.gerar_embedding_de_bytes
        gerar_thumb = gerar_thumb or gestao_alunos.gerar_thumbnail_de_bytes
        try:
            embedding = gerar_embedding(anexo["dados"])
            thumb = gerar_thumb(anexo["dados"])
        except Exception as erro:
            return {
                "ok": False,
                "erro": (
                    f"não deu para usar a foto {nome_da_foto!r}: {erro} "
                    "O aluno NÃO foi cadastrado. Peça outra foto, com o rosto "
                    "visível e apenas uma pessoa."
                ),
            }

    try:
        # Sem foto o aluno existe e entra na chamada, mas so' e' RECONHECIDO
        # pela camera depois que alguem anexar a foto (aqui ou pela tela de
        # Administracao).
        turma_anterior = gestao_alunos.cadastrar_aluno_por_id(
            dados["ra"], dados["nome"], turma_id, embedding=embedding, thumb=thumb
        )
    except Exception as erro:
        # Devolve o erro em vez de propagar: o modelo consegue explicar a falha
        # ao professor, enquanto uma excecao aqui derrubaria a conversa inteira.
        return {"ok": False, "erro": f"não foi possível cadastrar: {erro}"}

    return {
        "ok": True,
        "ra": dados["ra"],
        "nome": dados["nome"],
        "turma": dados["turma"],
        "turma_anterior": turma_anterior,
        "sem_foto": anexo is None,
        "aviso": (
            "Aluno cadastrado sem foto: ele aparece na chamada, mas a câmera "
            "ainda não o reconhece. O professor precisa anexar a foto pela tela "
            "de Administração."
            if anexo is None
            else (
                f"Aluno cadastrado com a foto {nome_da_foto!r}: a câmera já "
                "consegue reconhecê-lo na chamada."
            )
        ),
    }


# Nome da ferramenta -> funcao que a executa. E' a fonte da verdade: as
# declaracoes mandadas ao modelo sao conferidas contra este dict no teste, pra
# nao existir ferramenta declarada que nao roda (nem o contrario).
EXECUTORES = {
    "listar_turmas": _listar_turmas,
    "cadastrar_aluno": _cadastrar_aluno,
}

# Quem recebe os arquivos anexados a' mensagem. Fica explicito (e nao "toda
# ferramenta ganha anexos") pra uma ferramenta futura nao passar a receber a
# foto do aluno sem que alguem tenha decidido isso.
FERRAMENTAS_COM_ANEXO = {"cadastrar_aluno"}


def executar(nome, argumentos, anexos=None, **extras):
    """Roda uma ferramenta pedida pelo modelo. Nunca levanta excecao.

    Ferramenta desconhecida vira {"ok": False, "erro": ...} em vez de erro 500:
    o modelo pode alucinar um nome de funcao, e isso e' um caso a explicar, nao
    uma falha do servidor.

    `anexos` sao os arquivos da mensagem do professor; so' as ferramentas que os
    aceitam os recebem. `extras` existe pro teste injetar as funcoes de foto.
    """
    executor = EXECUTORES.get(nome)
    if executor is None:
        return {"ok": False, "erro": f"ferramenta {nome!r} não existe"}
    if nome in FERRAMENTAS_COM_ANEXO:
        return executor(argumentos or {}, anexos=anexos, **extras)
    return executor(argumentos or {})


# --- Declaracoes pro modelo --------------------------------------------------

def declaracoes():
    """Schema das ferramentas, no formato que o SDK do Gemini espera.

    Dicts simples (nao types.FunctionDeclaration) pra este modulo nao importar o
    SDK: os testes rodam sem `google-genai` instalado, e a conversao acontece em
    chat.py, que ja e' quem fala com a rede.

    As descricoes sao instrucao de comportamento, nao so' documentacao — e' o
    texto que o modelo le pra decidir quando chamar e o que NAO fazer.
    """
    return [
        {
            "name": "listar_turmas",
            "description": (
                "Lista as turmas cadastradas com id e nome. Use antes de "
                "cadastrar um aluno, para confirmar que a turma que o professor "
                "citou existe."
            ),
            "parameters_json_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "cadastrar_aluno",
            "description": (
                "Cadastra um aluno no sistema. Chame SEM confirmado (ou com "
                "confirmado=false) primeiro: a ferramenta devolve a proposta, "
                "você mostra ao professor e só chama de novo com "
                "confirmado=true depois que ele confirmar. NUNCA invente o RA, "
                "o nome ou a turma — se faltar algum, pergunte ao professor. "
                "Só diga que o aluno foi cadastrado se a ferramenta responder "
                "ok=true. A foto não é cadastrada por aqui."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "ra": {
                        "type": "string",
                        "description": (
                            "RA (registro do aluno), exatamente como o professor "
                            "informou. Obrigatório e nunca inventado."
                        ),
                    },
                    "nome": {
                        "type": "string",
                        "description": "Nome completo do aluno.",
                    },
                    "turma": {
                        "type": "string",
                        "description": "Nome da turma, como aparece em listar_turmas.",
                    },
                    "foto": {
                        "type": "string",
                        "description": (
                            "Nome do arquivo, entre os anexados nesta mensagem, "
                            "que contém o rosto DESTE aluno. Só preencha quando "
                            "tiver certeza de quem é a foto. Se o nome do "
                            "arquivo não identificar a pessoa (por exemplo "
                            "'IMG_2024.jpg', 'foto1.png'), PERGUNTE ao "
                            "professor de quem é cada foto antes de cadastrar — "
                            "nunca adivinhe pela ordem dos anexos. Associar a "
                            "foto errada põe o rosto de um aluno no registro de "
                            "outro, e a chamada passa a marcar a pessoa errada. "
                            "Omita este campo para cadastrar sem foto."
                        ),
                    },
                    "confirmado": {
                        "type": "boolean",
                        "description": (
                            "true apenas depois que o professor confirmou "
                            "explicitamente estes dados nesta conversa."
                        ),
                    },
                },
                "required": ["ra", "nome", "turma"],
            },
        },
    ]
