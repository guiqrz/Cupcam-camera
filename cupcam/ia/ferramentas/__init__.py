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
apaga historico de presenca. Leitura do conteudo das aulas entrou em 06/08/2026
para a feature E (material do aluno).
"""

import logging

from cupcam.gestao import escopo as esc

from cupcam.ia.ferramentas import (
    agenda, aluno, consulta, exercicios, historico, material, material_adaptado,
    planejamento, plano_de_aula, turma,
)
from cupcam.ia.ferramentas.exercicios import (
    MAXIMO_DE_QUESTOES as MAXIMO_DE_QUESTOES_PARA_DECLARACAO,
    _QUANTIDADE_PADRAO,
)
from cupcam.ia.ferramentas.material import (
    QUANTIDADE_MAXIMA as QUANTIDADE_MAXIMA_DO_MATERIAL,
    QUANTIDADE_PADRAO as QUANTIDADE_PADRAO_DO_MATERIAL,
)

logger = logging.getLogger(__name__)

# Nome da ferramenta -> funcao que a executa. E' a fonte da verdade: as
# declaracoes mandadas ao modelo sao conferidas contra este dict no teste, pra
# nao existir ferramenta declarada que nao roda (nem o contrario).
EXECUTORES = {
    "listar_turmas": consulta._listar_turmas,
    "listar_alunos": consulta._listar_alunos,
    "buscar_aluno": consulta._buscar_aluno,
    "ver_grade": consulta._ver_grade,
    "buscar_conteudo_das_aulas": material._buscar_conteudo_das_aulas,
    "cadastrar_alunos": aluno._cadastrar_alunos,
    "editar_aluno": aluno._editar_aluno,
    "criar_turma": turma._criar_turma,
    "adicionar_aulas": turma._adicionar_aulas,
    "gerenciar_agenda": agenda._gerenciar_agenda,
    "gerenciar_plano": planejamento._gerenciar_plano,
    "gerenciar_lembretes": planejamento._gerenciar_lembretes,
    "consultar_historico": historico._consultar_historico,
    "gerar_material_adaptado": material_adaptado._gerar_material_adaptado,
    "listar_assuntos": exercicios._listar_assuntos,
    "buscar_questoes": exercicios._buscar_questoes,
    "montar_lista_de_exercicios": exercicios._montar_lista_de_exercicios,
    "preparar_planejamento": plano_de_aula._preparar_planejamento,
    "salvar_planos_de_aula": plano_de_aula._salvar_planos_de_aula,
}

# Descricao do parametro `sala`, identica nas 6 ferramentas que resolvem turma
# por nome. Uma constante, e nao seis copias do texto: e' instrucao de
# comportamento pro modelo, e seis copias divergem na primeira vez que alguem
# ajustar a frase em cinco lugares e esquecer o sexto.
#
# Existe por um beco sem saida achado contra o Gemini real em 07/08/2026: a
# recusa por ambiguidade mostrava a sala de cada turma candidata, mas nao havia
# parametro nenhum onde devolver essa sala — o professor respondia "a da
# sala_8A" e recebia a mesma pergunta de volta, indefinidamente.
_DESCRICAO_DA_SALA = (
    "Sala da turma, e SÓ quando precisar desempatar. Se uma chamada anterior "
    "recusou dizendo que o nome bate com mais de uma turma, mostre as salas ao "
    "professor, pergunte qual é, e chame de novo com a sala que ele responder. "
    "Nunca inventada e nunca deduzida: fora do caso de desempate, omita este "
    "campo."
)

# Quem recebe os arquivos anexados a' mensagem. Fica explicito (e nao "toda
# ferramenta ganha anexos") pra uma ferramenta futura nao passar a receber a
# foto do aluno sem que alguem tenha decidido isso.
FERRAMENTAS_COM_ANEXO = {"cadastrar_alunos", "editar_aluno"}

# Quem GRAVA no banco. Serve pra API saber quando descartar os anexos
# pendentes: so' depois de uma escrita bem-sucedida.
#
# A distincao nao e' cosmetica. A primeira versao descartava em qualquer
# ok=true, e o proprio fluxo do cadastro se sabotava: antes de propor, o modelo
# chama buscar_aluno pra checar RA duplicado, e aquele ok=true jogava a foto
# fora ANTES de o professor confirmar — reproduzindo exatamente o bug que os
# pendentes existiam pra corrigir.
FERRAMENTAS_QUE_ESCREVEM = {
    "cadastrar_alunos",
    "editar_aluno",
    "criar_turma",
    "adicionar_aulas",
    # Escrevem em algumas acoes e so leem em outras. Entram na lista pelo
    # que PODEM fazer.
    "gerenciar_agenda",
    "gerenciar_plano",
    "gerenciar_lembretes",
}

# Quem NAO pode gravar sem o professor confirmar antes.
#
# Ate' aqui cada ferramenta checava `argumentos["confirmado"]` no proprio corpo.
# Funciona, mas a garantia depende de quem escreve a proxima lembrar de fazer o
# mesmo — e o Cup AI vai ganhar ferramentas que criam evento, remarcam aula e
# sobrescrevem plano. Uma ferramenta nova que esquecesse a linha gravaria direto,
# sem nada quebrando e sem ninguem notando ate' o dado errado aparecer na tela.
#
# Aqui a trava e' do EXECUTOR: mesmo que a funcao esqueca, a escrita nao passa.
# A checagem interna continua valendo — ela e' quem monta o `resumo` do que sera'
# gravado. Esta e' a rede embaixo, nao a substituta.
#
# O criterio de quem entra e' o do usuario (05/09/2026): **so' o que e' dificil
# de desfazer**. Criar vai direto — um evento a mais o professor apaga numa
# tecla; sobrescrever o plano que ele passou a noite escrevendo, nao.
ACOES_QUE_EXIGEM_CONFIRMACAO = {
    "cadastrar_alunos",
    "editar_aluno",
    "criar_turma",
    "adicionar_aulas",
}

# As tres ferramentas com parametro `acao` ficam FORA da lista acima de
# proposito: nelas a confirmacao e' decidida por ACAO, dentro da propria
# ferramenta, seguindo o mesmo criterio de "so' o que nao tem volta".
#
#   gerenciar_agenda      apagar e editar pedem; criar e listar, nao
#   gerenciar_plano       escrever pede (sobrescreve); ver, nao
#   gerenciar_lembretes   apagar pede; criar, concluir e listar, nao
#
# A trava do executor e' por FERRAMENTA e nao sabe distinguir a acao — inclui-las
# aqui exigiria confirmar ate' pra LISTAR, que e' atrito sem protecao nenhuma e
# ensina o professor a confirmar no automatico.


# Ferramentas por papel (subprojetos B+C, 03/10/2026).
#
# Professor: tudo, menos o cadastro da escola (aluno e turma sao da
# coordenacao). Coordenacao: so' o que a tela Coordenacao mostra -- turmas,
# alunos, grade (so' horario) -- mais a agenda e os lembretes dela. Nada de
# sessao, historico, conteudo de aula, plano ou material: a coordenacao nao
# entra nas telas do professor, e o chat seria uma porta lateral pra elas.
# Admin: todas.
_SO_DA_COORDENACAO = frozenset({"cadastrar_alunos", "editar_aluno", "criar_turma"})
_DA_COORDENACAO = frozenset({
    "listar_turmas", "listar_alunos", "buscar_aluno", "ver_grade",
    "cadastrar_alunos", "editar_aluno", "criar_turma", "adicionar_aulas",
    "gerenciar_agenda", "gerenciar_lembretes",
})
RECUSA_DO_PAPEL = "Esta conta não tem acesso a essa ação."


def ferramentas_do_papel(papel):
    """Nomes das ferramentas que `papel` pode usar."""
    if papel == "admin":
        return frozenset(EXECUTORES)
    if papel == "coordenacao":
        return _DA_COORDENACAO
    return frozenset(EXECUTORES) - _SO_DA_COORDENACAO


def _liberadas_agora():
    """Ferramentas do escopo em curso; todas quando nao ha' escopo (antes dos papeis)."""
    escopo = esc.escopo_atual()
    if escopo is None:
        return frozenset(EXECUTORES)
    return ferramentas_do_papel(escopo.papel)


def _gravou_sem_confirmacao(nome, argumentos, resultado):
    """True quando a ferramenta diz ter gravado sem o professor ter confirmado.

    A checagem e' feita DEPOIS de executar, e nao antes, de proposito: e' a
    propria ferramenta que valida os dados e monta o `resumo` do que sera'
    gravado. Barrar na entrada devolveria uma recusa seca, sem o resumo que o
    professor precisa ler pra decidir — trocaria uma trava por uma tela pior.

    O que se verifica aqui e' o RESULTADO: `ok=True` sem `confirmado` significa
    que a ferramenta gravou pulando a etapa de proposta.
    """
    if nome not in ACOES_QUE_EXIGEM_CONFIRMACAO:
        return False
    if (argumentos or {}).get("confirmado"):
        return False
    return bool(isinstance(resultado, dict) and resultado.get("ok"))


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
    # Defesa extra: a ferramenta fora do papel nem e' declarada ao modelo, mas
    # ele pode inventar o nome.
    if nome not in _liberadas_agora():
        return {"ok": False, "erro": RECUSA_DO_PAPEL}

    if nome in FERRAMENTAS_COM_ANEXO:
        resultado = executor(argumentos or {}, anexos=anexos, **extras)
    else:
        resultado = executor(argumentos or {})

    # Rede embaixo da checagem que cada ferramenta ja faz. Se uma delas gravar
    # sem confirmacao, o pedido nao passa daqui — e o log grita, porque isso e'
    # defeito de codigo nosso, nao erro do professor nem do modelo.
    if _gravou_sem_confirmacao(nome, argumentos, resultado):
        logger.error(
            "[ia] %s gravou sem confirmacao do professor — resposta descartada", nome
        )
        return {
            "ok": False,
            "erro": (
                "esta ação precisa da confirmação do professor antes de gravar. "
                "Mostre a ele o que será feito e chame de novo com "
                "confirmado=true depois que ele confirmar."
            ),
        }
    return resultado


# --- Declaracoes pro modelo --------------------------------------------------

# Uma aula da grade. Compartilhado por criar_turma e adicionar_aulas: sao a
# mesma coisa (um horario na semana), e duas copias divergiriam na primeira
# correcao feita so' de um lado.
#
# As proibicoes de inventar ficam em CADA campo, e nao so' na descricao da
# ferramenta: em 04/08/2026 o modelo preencheu "terça 07:00-12:00 Biologia"
# num pedido que so' trazia nome e sala, porque nada no campo dizia o
# contrario. Numa grade lida de arquivo o risco e' maior ainda — uma linha
# borrada vira horario plausivel.
_SCHEMA_DAS_AULAS = {
    "type": "array",
    "description": (
        "Aulas da grade semanal. Cada item é um horário fixo da semana. Só "
        "inclua aulas que o professor informou (falando, ou num arquivo que "
        "ele anexou). Se alguma linha do arquivo estiver ilegível ou "
        "incompleta, pergunte a ele em vez de completar."
    ),
    "items": {
        "type": "object",
        "properties": {
            "dia_semana": {
                "type": "string",
                "description": (
                    "Dia da semana, por extenso: domingo, segunda, terça, "
                    "quarta, quinta, sexta ou sábado. Nunca inventado."
                ),
            },
            "hora_inicio": {
                "type": "string",
                "description": (
                    "Hora de início no formato HH:MM, por exemplo '07:30'. "
                    "Nunca inventada."
                ),
            },
            "hora_fim": {
                "type": "string",
                "description": (
                    "Hora de término no formato HH:MM, por exemplo '08:20'. "
                    "Nunca inventada, e nunca deduzida a partir da hora de "
                    "início."
                ),
            },
            "materia": {
                "type": "string",
                "description": (
                    "Nome da matéria da aula. Opcional. Nunca inventada: se "
                    "não estiver dito, deixe em branco. Se a matéria não "
                    "estiver cadastrada, a aula entra sem matéria e você avisa "
                    "o professor — a ferramenta não cria matéria nova."
                ),
            },
        },
        "required": ["dia_semana", "hora_inicio", "hora_fim"],
    },
}


def declaracoes():
    """Schema das ferramentas, no formato que o SDK do Gemini espera.

    Dicts simples (nao types.FunctionDeclaration) pra este modulo nao importar o
    SDK: os testes rodam sem `google-genai` instalado, e a conversao acontece em
    chat.py, que ja e' quem fala com a rede.

    As descricoes sao instrucao de comportamento, nao so' documentacao — e' o
    texto que o modelo le pra decidir quando chamar e o que NAO fazer.
    """
    liberadas = _liberadas_agora()
    todas = [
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
                    "sala": {"type": "string", "description": _DESCRICAO_DA_SALA},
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
                    "sala": {"type": "string", "description": _DESCRICAO_DA_SALA},
                },
                "required": ["turma"],
            },
        },
        {
            "name": "buscar_conteudo_das_aulas",
            "description": (
                "Traz o que foi ensinado nas últimas aulas de uma turma: "
                "tópicos, resumo e até onde cada aula foi. Use quando o "
                "professor pedir material de estudo para os alunos — resumo, "
                "slide, lista de revisão, material para quem faltou ou para a "
                "prova. Chame esta ferramenta ANTES de escrever qualquer "
                "material: sem ela você não tem acesso ao conteúdo das aulas. "
                "Monte o material USANDO APENAS o que ela devolver. NÃO invente "
                "assunto, exercício ou explicação que não esteja nos registros, "
                "mesmo que você conheça a matéria e a continuação pareça óbvia "
                "— este material vai para o ALUNO estudar, e um assunto "
                "inventado vira matéria que ele estuda à toa. Se vier "
                "'aulas_sem_registro', DIGA ao professor quais aulas ficaram de "
                "fora, com as datas, antes de entregar o material. Escreva "
                "para o aluno ler: linguagem direta, sem jargão de diário de "
                "classe, e cite as datas das aulas de onde o material saiu."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "turma": {
                        "type": "string",
                        "description": (
                            "Nome da turma, como aparece em listar_turmas. "
                            "Nunca inventado: se o professor não disse de qual "
                            "turma é o material, pergunte."
                        ),
                    },
                    "quantidade": {
                        "type": "integer",
                        "description": (
                            "Quantas aulas para trás incluir, contando da mais "
                            f"recente. Padrão {QUANTIDADE_PADRAO_DO_MATERIAL}, "
                            f"máximo {QUANTIDADE_MAXIMA_DO_MATERIAL}. Use o "
                            "número que o professor disse ('as últimas 3 "
                            "aulas'). São as últimas aulas que aconteceram — "
                            "se alguma não tiver conteúdo registrado, ela volta "
                            "em 'aulas_sem_registro' e nenhuma aula mais antiga "
                            "entra no lugar dela. Nunca inventado: se o "
                            "professor não disse quantas aulas, omita este "
                            "campo (o padrão entra sozinho) ou pergunte — nunca "
                            "escolha um número por conta própria."
                        ),
                    },
                    "sessao_ids": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": (
                            "Ids das aulas que o professor ANEXOU nesta "
                            "mensagem. Use SEMPRE que houver aula anexada e o "
                            "pedido for material de estudo: o material sai do "
                            "conteúdo registrado dessas aulas, e não do texto "
                            "da transcrição delas. Os ids aparecem no bloco de "
                            "aulas anexadas do contexto — nunca invente um id, "
                            "e nunca use ids de aulas que o professor não "
                            "anexou. Quando usar este campo, NÃO mande "
                            "'quantidade': as aulas já estão escolhidas."
                        ),
                    },
                    "sala": {"type": "string", "description": _DESCRICAO_DA_SALA},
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
                                "sala": {
                                    "type": "string",
                                    "description": _DESCRICAO_DA_SALA,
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
                    "sala": {
                        "type": "string",
                        "description": (
                            "Sala da turma NOVA (o destino da troca). "
                            + _DESCRICAO_DA_SALA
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
                "Cria uma turma NOVA. A grade de aulas é opcional aqui: se o "
                "professor não informou os horários, crie a turma sem `aulas` "
                "e PERGUNTE se ele quer montar a grade agora ou depois. "
                "Avise que, enquanto não houver aula cadastrada, a câmera não "
                "detecta a turma sozinha — ela descobre a turma cruzando sala "
                "e horário. Nunca invente dia, horário ou matéria que ele não "
                "disse: grade errada faz a câmera não detectar a turma na "
                "aula. Chame primeiro sem confirmado, mostre o campo 'resumo' "
                "literalmente e só então chame com confirmado=true. Para pôr "
                "aulas numa turma que JÁ existe, use adicionar_aulas."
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
                    "aulas": _SCHEMA_DAS_AULAS,
                    "confirmado": {
                        "type": "boolean",
                        "description": (
                            "true apenas depois que o professor confirmou "
                            "nesta conversa."
                        ),
                    },
                },
                "required": ["nome", "sala"],
            },
        },
        {
            "name": "adicionar_aulas",
            "description": (
                "Põe uma ou mais aulas na grade de uma turma que JÁ existe. "
                "É por aqui que se cadastra a grade inteira da semana, numa "
                "chamada só, inclusive quando o professor manda a grade num "
                "arquivo ou tabela anexada. Cada aula é gravada "
                "separadamente: se uma bater com o horário de outra turma na "
                "mesma sala, só ela é recusada e as outras entram — diga ao "
                "professor exatamente quais entraram e quais não. Chame "
                "primeiro sem confirmado, mostre o campo 'resumo' "
                "literalmente e só então chame com confirmado=true. Nunca "
                "invente dia, horário ou matéria: se o arquivo estiver "
                "ilegível ou faltar informação, pergunte ao professor."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "turma": {
                        "type": "string",
                        "description": (
                            "Nome da turma que vai receber as aulas, como está "
                            "cadastrada. Use listar_turmas se não tiver certeza."
                        ),
                    },
                    "sala": {"type": "string", "description": _DESCRICAO_DA_SALA},
                    "aulas": _SCHEMA_DAS_AULAS,
                    "confirmado": {
                        "type": "boolean",
                        "description": (
                            "true apenas depois que o professor confirmou "
                            "nesta conversa."
                        ),
                    },
                },
                "required": ["turma", "aulas"],
            },
        },
        {
            "name": "gerenciar_agenda",
            "description": (
                "Eventos com DATA da agenda do professor: prova, nota, aula "
                "cancelada e atividade extra. Use para qualquer pedido sobre "
                "marcar, remarcar, consultar ou desmarcar algo num dia "
                "específico ('marca prova de biologia dia 20', 'o que tenho "
                "essa semana?', 'cancela a aula de sexta'). "
                "NÃO use para o horário fixo da semana — a grade que se repete "
                "toda semana é criada por adicionar_aulas. "
                "Para apagar ou editar, chame primeiro SEM confirmado, mostre "
                "o campo 'resumo' ao professor literalmente e só então chame "
                "de novo com confirmado=true. Criar não precisa disso."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "acao": {
                        "type": "string",
                        "enum": ["listar", "criar", "editar", "apagar"],
                        "description": (
                            "O que fazer. 'listar' não altera nada e pode ser "
                            "usada livremente para conferir antes de agir."
                        ),
                    },
                    "evento_id": {
                        "type": "integer",
                        "description": (
                            "Qual evento editar ou apagar. Obrigatório nessas "
                            "duas ações. Descubra com 'listar' — nunca "
                            "adivinhe o número."
                        ),
                    },
                    "data": {
                        "type": "string",
                        "description": (
                            "Dia do evento, AAAA-MM-DD. Converta o que o "
                            "professor disser ('dia 20', 'sexta que vem') "
                            "usando a data de hoje, que está no início desta "
                            "conversa. Se a data ficar ambígua, pergunte."
                        ),
                    },
                    "tipo": {
                        "type": "string",
                        "enum": ["nota", "prova", "cancelada", "extra"],
                        "description": (
                            "'prova' para avaliação, 'cancelada' para aula que "
                            "não vai acontecer (exige aula_id), 'extra' para "
                            "atividade fora da rotina, 'nota' para lembrete "
                            "com data. Nunca inventado."
                        ),
                    },
                    "titulo": {
                        "type": "string",
                        "description": (
                            "Título curto, como o professor diria. Não invente "
                            "detalhe que ele não falou."
                        ),
                    },
                    "descricao": {
                        "type": "string",
                        "description": (
                            "Detalhe opcional. Em 'editar', omitir este campo "
                            "MANTÉM o que já estava — não o apaga."
                        ),
                    },
                    "turma": {
                        "type": "string",
                        "description": (
                            "Turma do evento, como está cadastrada. Omita para "
                            "evento PESSOAL (reunião, médico, formação): a "
                            "agenda aceita evento sem turma de propósito."
                        ),
                    },
                    "sala": {"type": "string", "description": _DESCRICAO_DA_SALA},
                    "aula_id": {
                        "type": "integer",
                        "description": (
                            "Qual aula da grade o evento afeta. Obrigatório "
                            "para tipo 'cancelada'. Descubra com ver_grade."
                        ),
                    },
                    "inicio": {
                        "type": "string",
                        "description": (
                            "Só em 'listar': início do período, AAAA-MM-DD. "
                            "Sem ele, olha de um mês atrás até três à frente."
                        ),
                    },
                    "fim": {
                        "type": "string",
                        "description": "Só em 'listar': fim do período, AAAA-MM-DD.",
                    },
                    "confirmado": {
                        "type": "boolean",
                        "description": (
                            "true apenas depois que o professor confirmou "
                            "nesta conversa. Necessário para 'apagar' e "
                            "'editar'."
                        ),
                    },
                },
                "required": ["acao"],
            },
        },
        {
            "name": "gerenciar_plano",
            "description": (
                "O plano de UM ENCONTRO de uma aula: o que o professor vai "
                "dar naquele dia. Use para ler ('o que eu planejei pra "
                "terça?') e para escrever ('anota que na terça eu vou dar "
                "fotossíntese').\n"
                "A grade se repete toda semana, mas o plano NÃO: ele pertence "
                "a uma aula E a uma data. Sem data, cai na próxima ocorrência "
                "daquela aula — se o professor falar de um dia específico, "
                "passe a data.\n"
                "Escrever SOBRESCREVE o que estava lá, sem como recuperar. "
                "Chame primeiro sem confirmado, mostre o campo 'resumo' ao "
                "professor literalmente e só então chame com confirmado=true."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "acao": {
                        "type": "string",
                        "enum": ["ver", "escrever"],
                        "description": "'ver' não altera nada.",
                    },
                    "aula_id": {
                        "type": "integer",
                        "description": (
                            "Qual aula da grade. Descubra com ver_grade — "
                            "nunca adivinhe o número."
                        ),
                    },
                    "data": {
                        "type": "string",
                        "description": (
                            "Dia do encontro, AAAA-MM-DD. Converta o que o "
                            "professor disser usando a data de hoje, que está "
                            "no início desta conversa. Omitir cai na próxima "
                            "ocorrência da aula."
                        ),
                    },
                    "plano": {
                        "type": "string",
                        "description": (
                            "O texto do plano, só em 'escrever'. Escreva o "
                            "que o professor ditou, sem completar com "
                            "conteúdo que ele não falou."
                        ),
                    },
                    "confirmado": {
                        "type": "boolean",
                        "description": (
                            "true apenas depois que o professor confirmou "
                            "nesta conversa. Necessário para 'escrever'."
                        ),
                    },
                },
                "required": ["acao", "aula_id"],
            },
        },
        {
            "name": "gerenciar_lembretes",
            "description": (
                "Lembretes soltos do professor — recados para ele mesmo, sem "
                "turma nem aula ('lembrar de levar os cadernos', 'falar com a "
                "coordenação'). Use para listar, criar, marcar como feito e "
                "apagar.\n"
                "Não confunda com gerenciar_agenda: lembrete é anotação solta; "
                "o que acontece num DIA (prova, reunião marcada) é evento de "
                "agenda.\n"
                "Criar e concluir vão direto. Apagar exige confirmação, porque "
                "some com o texto — quando ele só quer tirar da lista, prefira "
                "'concluir', que mantém o registro."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "acao": {
                        "type": "string",
                        "enum": ["listar", "criar", "concluir", "apagar"],
                        "description": "'listar' não altera nada.",
                    },
                    "lembrete_id": {
                        "type": "integer",
                        "description": (
                            "Qual lembrete concluir ou apagar. Descubra com "
                            "'listar' — nunca adivinhe o número."
                        ),
                    },
                    "texto": {
                        "type": "string",
                        "description": (
                            "O lembrete, em 'criar'. Como o professor disse, "
                            "sem floreio."
                        ),
                    },
                    "data": {
                        "type": "string",
                        "description": (
                            "Prazo opcional do lembrete, AAAA-MM-DD. Só "
                            "quando ele mencionar um dia."
                        ),
                    },
                    "feito": {
                        "type": "boolean",
                        "description": (
                            "Em 'concluir': true marca como feito (padrão), "
                            "false reabre um lembrete já concluído."
                        ),
                    },
                    "incluir_feitos": {
                        "type": "boolean",
                        "description": (
                            "Em 'listar': por padrão só vêm os pendentes, que "
                            "é o que responde 'o que falta?'. true traz também "
                            "os já concluídos."
                        ),
                    },
                    "confirmado": {
                        "type": "boolean",
                        "description": (
                            "true apenas depois que o professor confirmou "
                            "nesta conversa. Necessário para 'apagar'."
                        ),
                    },
                },
                "required": ["acao"],
            },
        },
        {
            "name": "consultar_historico",
            "description": (
                "O passado das aulas de uma turma: frequência ou números da "
                "aula. Use para 'quantos faltaram nas últimas aulas?', 'como "
                "foi o engajamento dessa turma?', 'quem tem faltado muito?'.\n"
                "Para o CONTEÚDO dado (matéria, tópicos), use "
                "buscar_conteudo_das_aulas — esta ferramenta não traz isso.\n"
                "REGRA QUE NÃO SE NEGOCIA: engajamento e comportamento são "
                "COLETIVOS e anônimos. Não existe atenção por aluno neste "
                "sistema. Nunca atribua comportamento a uma pessoa, e nunca "
                "cruze a frequência com os números da turma — dizer que a aula "
                "rendeu menos porque fulano faltou é exatamente o que estes "
                "dados não permitem. Presença é individual e serve de apoio ao "
                "professor, nunca para ranquear ou pressionar aluno."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "tipo": {
                        "type": "string",
                        "enum": ["presenca", "insight"],
                        "description": (
                            "'presenca' traz quantos vieram e quem faltou, por "
                            "aula. 'insight' traz os números coletivos da "
                            "turma (engajamento, quedas de atenção), sem "
                            "nenhum aluno."
                        ),
                    },
                    "turma": {
                        "type": "string",
                        "description": (
                            "Nome da turma, como está cadastrada. Use "
                            "listar_turmas se não tiver certeza. Nunca "
                            "inventado."
                        ),
                    },
                    "sala": {"type": "string", "description": _DESCRICAO_DA_SALA},
                    "quantidade": {
                        "type": "integer",
                        "description": (
                            "Quantas aulas para trás. Padrão 5, máximo 20 — "
                            "pedir tudo enche a conversa e não responde melhor."
                        ),
                    },
                },
                "required": ["tipo", "turma"],
            },
        },
        {
            "name": "gerar_material_adaptado",
            "description": (
                "Material de estudo das últimas aulas, adaptado ao apoio de UM "
                "aluno específico. Use quando o professor pedir material para "
                "um aluno com ficha de apoio ('faz um resumo adaptado pro "
                "aluno tal', 'material pro RA 123 que tem laudo').\n"
                "UM ALUNO POR VEZ. Nunca gere para vários, nem para 'todos da "
                "turma que têm ficha' — isso seria exportação em massa de dado "
                "de saúde. Se pedirem em lote, recuse e explique.\n"
                "A ferramenta devolve o conteúdo das aulas e a ficha; QUEM "
                "ESCREVE É VOCÊ, na conversa.\n"
                "REGRA ABSOLUTA: o texto que você escrever NUNCA pode "
                "mencionar o diagnóstico, a sigla, nem paráfrase que permita "
                "identificá-lo — o material vai para o ALUNO ler, e ele não "
                "pode descobrir o próprio laudo assim, nem um colega deduzi-lo "
                "se o papel circular. Use a ficha só para decidir o FORMATO "
                "(texto mais curto, passo a passo, exemplo concreto). Não "
                "escreva o nome nem o RA no corpo do material.\n"
                "Nunca junte isso com presença, engajamento ou comportamento."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "ra": {
                        "type": "string",
                        "description": (
                            "RA do aluno, exatamente como o professor informou. "
                            "Nunca inventado, nunca deduzido do nome — use "
                            "buscar_aluno se ele deu só o nome."
                        ),
                    },
                    "quantidade": {
                        "type": "integer",
                        "description": (
                            "Quantas aulas para trás entram no material. "
                            "Padrão 3. Conta aulas que ACONTECERAM, não aulas "
                            "com conteúdo registrado."
                        ),
                    },
                },
                "required": ["ra"],
            },
        },
        {
            "name": "listar_assuntos",
            "description": (
                "Mostra a lista FIXA de assuntos de uma matéria, pra você "
                "traduzir o que o professor disse ('função quadrática', "
                "'parábola') pro nome oficial que buscar_questoes aceita. Use "
                "antes de buscar_questoes quando não tiver certeza do nome "
                "exato do assunto."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "materia": {
                        "type": "string",
                        "description": (
                            "Nome da matéria, por exemplo 'Matemática' ou "
                            "'Física'. Se não estiver na lista fixa, a "
                            "ferramenta devolve as matérias válidas."
                        ),
                    },
                },
                "required": ["materia"],
            },
        },
        {
            "name": "buscar_questoes",
            "description": (
                "Busca questões REAIS de vestibular (ENEM, Fuvest, Unicamp) "
                "no banco, pelos assuntos pedidos. Nunca escreva uma questão. "
                "Se `assuntos_sem_questao` vier preenchido, DIGA ao professor "
                "quais assuntos ficaram sem questão; não complete com questão "
                "de outro assunto sem avisar. Se o banco estiver vazio, diga "
                "isso ao professor em vez de inventar questão.\n"
                "Com aulas anexadas, tire os assuntos do conteúdo registrado "
                "dessas aulas (buscar_conteudo_das_aulas) e declare aula sem "
                "registro."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "assuntos": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Assuntos a buscar, no nome oficial (use "
                            "listar_assuntos se não tiver certeza do nome). "
                            "Obrigatório, pelo menos 1."
                        ),
                    },
                    "materia": {
                        "type": "string",
                        "description": (
                            "Matéria dos assuntos. Opcional, mas recomendado: "
                            "sem ela, um nome de assunto igual em duas "
                            "matérias pode buscar questão da matéria errada."
                        ),
                    },
                    "vestibulares": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["enem", "fuvest", "unicamp"]},
                        "description": (
                            "Filtra por vestibular. Omita para buscar nos "
                            "três."
                        ),
                    },
                    "ano_de": {
                        "type": "integer",
                        "description": "Ano mínimo da prova. Omita para não filtrar.",
                    },
                    "ano_ate": {
                        "type": "integer",
                        "description": "Ano máximo da prova. Omita para não filtrar.",
                    },
                    "quantidade": {
                        "type": "integer",
                        "description": (
                            f"Quantas questões trazer. Padrão {_QUANTIDADE_PADRAO}, "
                            f"máximo {MAXIMO_DE_QUESTOES_PARA_DECLARACAO} — acima "
                            "disso a busca corta no máximo e avisa."
                        ),
                    },
                    "excluir_ids": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": (
                            "Ids de questões a NÃO trazer de novo. Use pra "
                            "trocar uma questão que o professor não gostou, "
                            "sem repetir a mesma na busca seguinte."
                        ),
                    },
                },
                "required": ["assuntos"],
            },
        },
        {
            "name": "montar_lista_de_exercicios",
            "description": (
                "Grava uma lista de exercícios NOVA com as questões "
                "escolhidas, nunca escritas por você. Use só ids que "
                "buscar_questoes devolveu. Ordene da mais direta para a mais "
                "trabalhosa pelo que o enunciado mostra, sem afirmar "
                "dificuldade como dado. Para trocar ou tirar questões, "
                "busque de novo com excluir_ids e monte uma lista nova."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "titulo": {
                        "type": "string",
                        "description": (
                            "Título curto da lista, como o professor diria "
                            "('Revisão de funções', 'Lista pra prova de "
                            "sexta'). Opcional."
                        ),
                    },
                    "questao_ids": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": (
                            "Ids das questões, NA ORDEM que devem aparecer na "
                            "lista. Só ids que buscar_questoes devolveu, sem "
                            "repetir nenhum, de 1 a "
                            f"{MAXIMO_DE_QUESTOES_PARA_DECLARACAO}."
                        ),
                    },
                },
                "required": ["questao_ids"],
            },
        },
        {
            "name": "preparar_planejamento",
            "description": (
                "Lê o histórico de cada turma para montar um plano de aula: próxima "
                "aula na grade, onde a turma parou, engajamento COLETIVO e trechos "
                "das últimas transcrições (uso interno: nunca copie trechos para o "
                "plano). Chame ANTES de escrever qualquer plano."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "turma_ids": {"type": "array", "items": {"type": "integer"},
                                  "description": "Ids das turmas (use listar_turmas)."},
                    "tema": {"type": "string", "description": "O que o professor vai ensinar."},
                    "data": {"type": "string", "description": "AAAA-MM-DD, se o professor disse o dia. Opcional."},
                },
                "required": ["turma_ids", "tema"],
            },
        },
        {
            "name": "salvar_planos_de_aula",
            "description": (
                "Grava os planos de aula, UM POR TURMA, no formato do plano formal da "
                "escola. Cria sempre planos novos (ajuste = plano novo). Use aula_id e "
                "data que preparar_planejamento devolveu em proxima_aula."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "planos": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "turma_id": {"type": "integer"},
                                "aula_id": {"type": "integer"},
                                "data": {"type": "string", "description": "AAAA-MM-DD"},
                                "tema": {"type": "string"},
                                "campos": {
                                    "type": "object",
                                    "properties": {
                                        "objetivos": {"type": "array", "items": {"type": "string"}},
                                        "habilidades_bncc": {"type": "array", "items": {
                                            "type": "object",
                                            "properties": {"codigo": {"type": "string"}, "descricao": {"type": "string"}},
                                        }},
                                        "conteudos": {"type": "array", "items": {"type": "string"}},
                                        "metodologia": {"type": "array", "items": {
                                            "type": "object",
                                            "properties": {
                                                "etapa": {"type": "string"},
                                                "minutos": {"type": "integer"},
                                                "descricao": {"type": "string"},
                                            },
                                        }},
                                        "recursos": {"type": "array", "items": {"type": "string"}},
                                        "avaliacao": {"type": "string"},
                                        "recomendacoes": {"type": "array", "items": {
                                            "type": "object",
                                            "properties": {
                                                "texto": {"type": "string"},
                                                "base": {"type": "string", "enum": ["onde_parou", "engajamento", "transcricao"]},
                                            },
                                        }},
                                    },
                                },
                            },
                            "required": ["turma_id", "tema", "campos"],
                        },
                    },
                },
                "required": ["planos"],
            },
        },
    ]
    # Papeis (03/10/2026): ferramenta fora do papel nem chega ao modelo.
    return [d for d in todas if d["name"] in liberadas]
