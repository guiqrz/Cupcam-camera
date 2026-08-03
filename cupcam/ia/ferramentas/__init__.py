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

from cupcam.ia.ferramentas import aluno, consulta

# Nome da ferramenta -> funcao que a executa. E' a fonte da verdade: as
# declaracoes mandadas ao modelo sao conferidas contra este dict no teste, pra
# nao existir ferramenta declarada que nao roda (nem o contrario).
EXECUTORES = {
    "listar_turmas": consulta._listar_turmas,
    "listar_alunos": consulta._listar_alunos,
    "buscar_aluno": consulta._buscar_aluno,
    "ver_grade": consulta._ver_grade,
    "cadastrar_aluno": aluno._cadastrar_aluno,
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
            "name": "listar_alunos",
            "description": (
                "Lista os alunos de uma turma, com RA e nome. Use quando o "
                "professor perguntar quem está numa turma, ou antes de editar "
                "um aluno, para achar o RA certo. Não use para procurar um "
                "aluno específico pelo nome — para isso existe buscar_aluno."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "turma": {
                        "type": "string",
                        "description": "Nome da turma, como aparece em listar_turmas.",
                    },
                },
                "required": ["turma"],
            },
        },
        {
            "name": "buscar_aluno",
            "description": (
                "Encontra alunos por nome (parcial, sem precisar de acento) ou "
                "por RA exato, e diz em que turma cada um está. Use SEMPRE "
                "antes de cadastrar, para saber se o RA já existe — cadastrar "
                "um RA existente sobrescreve o aluno anterior. Se voltar mais "
                "de um aluno, PERGUNTE ao professor qual é, mostrando RA e "
                "turma de cada um; nunca escolha sozinho."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "termo": {
                        "type": "string",
                        "description": (
                            "Nome (ou parte dele) ou o RA exato do aluno "
                            "procurado."
                        ),
                    },
                },
                "required": ["termo"],
            },
        },
        {
            "name": "ver_grade",
            "description": (
                "Mostra as aulas já cadastradas de uma turma: dia, horário e "
                "matéria. Use antes de criar uma turma na mesma sala, para "
                "saber quais horários já estão ocupados."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "turma": {
                        "type": "string",
                        "description": "Nome da turma, como aparece em listar_turmas.",
                    },
                },
                "required": ["turma"],
            },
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
