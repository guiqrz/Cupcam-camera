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

Escopo do v1 (fechado com o usuario): cadastrar e editar aluno, e listar
turmas. Editar NUNCA troca o RA (ver editar_aluno) — so' a tela de
Administracao corrige RA. Deletar por voz continua de fora — errar um delete
apaga historico de presenca.
"""

from cupcam.ia.ferramentas import aluno, consulta, turma

# Nome da ferramenta -> funcao que a executa. E' a fonte da verdade: as
# declaracoes mandadas ao modelo sao conferidas contra este dict no teste, pra
# nao existir ferramenta declarada que nao roda (nem o contrario).
EXECUTORES = {
    "listar_turmas": consulta._listar_turmas,
    "listar_alunos": consulta._listar_alunos,
    "buscar_aluno": consulta._buscar_aluno,
    "ver_grade": consulta._ver_grade,
    "cadastrar_alunos": aluno._cadastrar_alunos,
    "editar_aluno": aluno._editar_aluno,
    "criar_turma": turma._criar_turma,
}

# Quem recebe os arquivos anexados a' mensagem. Fica explicito (e nao "toda
# ferramenta ganha anexos") pra uma ferramenta futura nao passar a receber a
# foto do aluno sem que alguem tenha decidido isso.
FERRAMENTAS_COM_ANEXO = {"cadastrar_alunos", "editar_aluno"}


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
            "name": "cadastrar_alunos",
            "description": (
                "Cadastra um ou vários alunos. Mande TODOS numa única chamada, "
                "com a lista completa — nunca uma chamada por aluno. Chame "
                "primeiro SEM confirmado: a ferramenta devolve o campo "
                "'resumo', que você mostra ao professor LITERALMENTE, e só "
                "então chame de novo com confirmado=true. NUNCA invente RA, "
                "nome ou turma — se faltar algum, pergunte. Ao final, diga que "
                "cadastrou APENAS os alunos que voltaram no campo 'gravados', "
                "e informe os de 'falharam' com o motivo. Não use para alterar "
                "um aluno que já existe: para isso existe editar_aluno."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "alunos": {
                        "type": "array",
                        "description": "Todos os alunos a cadastrar, de uma vez só.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "ra": {
                                    "type": "string",
                                    "description": (
                                        "RA (registro do aluno), exatamente "
                                        "como o professor informou. "
                                        "Obrigatório e nunca inventado nem "
                                        "deduzido do padrão dos outros."
                                    ),
                                },
                                "nome": {
                                    "type": "string",
                                    "description": "Nome completo do aluno.",
                                },
                                "turma": {
                                    "type": "string",
                                    "description": (
                                        "Nome da turma, como aparece em "
                                        "listar_turmas."
                                    ),
                                },
                                "foto": {
                                    "type": "string",
                                    "description": (
                                        "Nome do arquivo, entre os anexados "
                                        "nesta mensagem, que contém o rosto "
                                        "DESTE aluno. Se o nome não "
                                        "identificar a pessoa (por exemplo "
                                        "'IMG_2024.jpg'), PERGUNTE ao "
                                        "professor de quem é cada foto — "
                                        "nunca adivinhe pela ordem dos "
                                        "anexos. Associar errado põe o rosto "
                                        "de um aluno no registro de outro, e "
                                        "o erro só aparece semanas depois, na "
                                        "chamada. Omita para cadastrar sem "
                                        "foto."
                                    ),
                                },
                            },
                            "required": ["ra", "nome", "turma"],
                        },
                    },
                    "confirmado": {
                        "type": "boolean",
                        "description": (
                            "true apenas depois que o professor confirmou a "
                            "lista inteira nesta conversa."
                        ),
                    },
                },
                "required": ["alunos"],
            },
        },
        {
            "name": "editar_aluno",
            "description": (
                "Altera o nome, a turma e/ou a foto de um aluno JÁ cadastrado, "
                "identificado pelo RA. Omita os campos que não mudam — campo "
                "omitido significa manter, nunca apagar. NÃO troca o RA: se o "
                "professor pedir isso, explique que a correção de RA é feita "
                "pela tela de Administração, porque o RA amarra o histórico de "
                "presença. Chame primeiro sem confirmado, mostre o campo "
                "'resumo' literalmente e só então chame com confirmado=true. "
                "Não use para cadastrar aluno novo: para isso existe "
                "cadastrar_alunos."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "ra": {
                        "type": "string",
                        "description": (
                            "RA do aluno a alterar. Use buscar_aluno se não souber."
                        ),
                    },
                    "nome": {
                        "type": "string",
                        "description": "Nome novo. Omita para manter o atual.",
                    },
                    "turma": {
                        "type": "string",
                        "description": (
                            "Nome da turma nova. Omita para manter a atual."
                        ),
                    },
                    "foto": {
                        "type": "string",
                        "description": (
                            "Nome do arquivo anexado nesta mensagem que passa a "
                            "ser o rosto deste aluno. Só preencha quando tiver "
                            "certeza de quem é a foto. Omita para manter a foto "
                            "atual."
                        ),
                    },
                    "confirmado": {
                        "type": "boolean",
                        "description": (
                            "true apenas depois que o professor confirmou as "
                            "alterações nesta conversa."
                        ),
                    },
                },
                "required": ["ra"],
            },
        },
        {
            "name": "criar_turma",
            "description": (
                "Cria uma turma NOVA junto com a primeira aula da grade dela. "
                "Todos os campos são obrigatórios: sem dia e horário a câmera "
                "nunca detecta a turma automaticamente. Se o professor não "
                "informou algum deles, NÃO chame esta ferramenta: pergunte a "
                "ele o que falta. Preencher um dia ou horário que ele não "
                "disse cria uma grade errada, e turma com grade errada nunca é "
                "detectada na aula. Chame primeiro sem confirmado, mostre o "
                "campo 'resumo' literalmente e só então chame com "
                "confirmado=true. Não use para adicionar mais uma aula a uma "
                "turma que já existe — isso é feito pela tela de Administração."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "nome": {
                        "type": "string",
                        "description": "Nome da turma, por exemplo '3A'.",
                    },
                    "sala": {
                        "type": "string",
                        "description": (
                            "Identificador da sala onde a turma tem aula, como "
                            "o professor informou. Nunca inventado: se ele não "
                            "disse a sala, pergunte ao professor."
                        ),
                    },
                    "dia_semana": {
                        "type": "string",
                        "description": (
                            "Dia da semana da aula, por extenso: domingo, "
                            "segunda, terça, quarta, quinta, sexta ou sábado. "
                            "Nunca inventado: se o professor não disse o dia, "
                            "pergunte ao professor em vez de escolher um."
                        ),
                    },
                    "hora_inicio": {
                        "type": "string",
                        "description": (
                            "Hora de início no formato HH:MM, por exemplo "
                            "'07:30'. Nunca inventada: se o professor não disse "
                            "o horário, pergunte ao professor."
                        ),
                    },
                    "hora_fim": {
                        "type": "string",
                        "description": (
                            "Hora de término no formato HH:MM, por exemplo "
                            "'08:20'. Nunca inventada: se o professor não disse "
                            "até que horas vai a aula, pergunte ao professor — "
                            "não deduza a partir da hora de início."
                        ),
                    },
                    "materia": {
                        "type": "string",
                        "description": (
                            "Nome da matéria da aula. Nunca inventada: se o "
                            "professor não disse qual é, pergunte ao professor. "
                            "Se ela não estiver cadastrada, a aula é criada sem "
                            "matéria e você avisa o professor — a ferramenta "
                            "não cria matéria nova."
                        ),
                    },
                    "confirmado": {
                        "type": "boolean",
                        "description": (
                            "true apenas depois que o professor confirmou "
                            "nesta conversa."
                        ),
                    },
                },
                "required": ["nome", "sala", "dia_semana", "hora_inicio", "hora_fim"],
            },
        },
    ]
