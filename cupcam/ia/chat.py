"""Chat sobre UMA aula, via Gemini.

Escopo do v1: a transcricao daquela aula, inteira, no prompt. Sem historico de
conversa e sem busca semantica — "com base nas ultimas 3 aulas" e' etapa
seguinte, e exige acumular transcricao antes de dar pra testar de verdade.

Chave SEMPRE do ambiente, nunca de config.py: chave em codigo versionado vaza no
primeiro push.

Modelo: Flash-Lite. Resumir transcricao nao precisa de raciocinio pesado, e
gastar a cota do Pro nisso seria desperdicio de um limite escasso.
"""

import os

from cupcam.ia import preferencias
from cupcam.ia.prompt import (
    montar_prompt_da_aula,
    montar_prompt_do_assistente,
    montar_prompt_do_resumo,
)

# ID VERSIONADO de proposito. O plano original pedia "gemini-flash-lite-latest",
# que NAO EXISTE: conferido em 30/07/2026 na doc oficial (ai.google.dev), a
# familia Flash-Lite nao tem alias "-latest" — so' "gemini-flash-latest" (Flash
# normal) tem. Um alias inventado passa em todo teste com duble e so' quebra na
# primeira chamada real, com 404 do modelo.
#
# gemini-3.5-flash-lite: GA, free tier, 1.048.576 tokens de entrada — folga de
# sobra pra uma aula de 50 min (~9 mil tokens).
#
# Ao trocar de versao, confira em ai.google.dev/gemini-api/docs/models: a
# familia muda rapido e modelo antigo e' desligado (o 2.0-flash-lite saiu em
# 01/06/2026).
MODELO_PADRAO = "gemini-3.5-flash-lite"
_VARIAVEL_DA_CHAVE = "GEMINI_API_KEY"


class ErroDeChat(Exception):
    """Falha ao responder. A API devolve isto como 4xx/5xx com a mensagem."""


def chave_configurada():
    """True se existe chave no ambiente. O app usa pra esconder/avisar na tela."""
    return bool(os.environ.get(_VARIAVEL_DA_CHAVE, "").strip())


def _enviar_ao_gemini(prompt, modelo, chave, arquivos=None):
    """Chamada real. Import tardio: sem chave ninguem precisa do SDK instalado.

    `arquivos` viram partes inline (base64) na mesma requisicao — e' assim que o
    Gemini le PDF e imagem sem a gente extrair texto no servidor.
    """
    from google import genai
    from google.genai import types

    cliente = genai.Client(api_key=chave)

    partes = [prompt]
    for arquivo in arquivos or []:
        partes.append(
            types.Part.from_bytes(
                data=arquivo["dados"], mime_type=arquivo["tipo_mime"]
            )
        )

    resposta = cliente.models.generate_content(model=modelo, contents=partes)
    return resposta.text


# Teto de idas e voltas com ferramenta numa mesma pergunta. Cadastrar 3 alunos
# gasta ~7 passos (listar turmas + propor e gravar cada um), entao 12 da' folga
# sem deixar um modelo em loop consumir a cota inteira.
MAXIMO_PASSOS_DE_FERRAMENTA = 12


def _criar_resposta_do_gemini(cliente, modelo, conversa, configuracao):
    """Uma ida ao modelo. Isolado pro teste substituir sem tocar no loop.

    O valor do loop de ferramentas esta na ORQUESTRACAO (executar, devolver o
    resultado, respeitar o teto), e e' isso que precisa de teste — nao o cliente
    HTTP do SDK.
    """
    return cliente.models.generate_content(
        model=modelo, contents=conversa, config=configuracao
    )


def _enviar_com_ferramentas(prompt, modelo, chave, arquivos=None, executar=None):
    """Igual a _enviar_ao_gemini, mas deixa o modelo EXECUTAR ferramentas.

    Function calling MANUAL (nao o automatico do SDK) de proposito: a confirmacao
    do professor antes de gravar e o teto de passos precisam ficar sob controle
    deste codigo, nao de um loop interno do SDK.

    O ciclo e' o da doc oficial do google-genai: manda o pedido com as
    `tools`; se a resposta trouxer `function_calls`, executa cada uma, devolve o
    resultado como Part.from_function_response e pergunta de novo. Termina
    quando o modelo responde texto — ou seja, a frase final dele e' escrita
    DEPOIS de ver o retorno real da ferramenta.

    Devolve (texto, acoes), onde `acoes` sao as ferramentas efetivamente
    executadas — a API usa isso pra a tela saber que algo mudou no banco.
    """
    from google import genai
    from google.genai import types

    from cupcam.ia import ferramentas as modulo_de_ferramentas

    executar = executar or modulo_de_ferramentas.executar
    cliente = genai.Client(api_key=chave)

    ferramenta = types.Tool(
        function_declarations=[
            types.FunctionDeclaration(**declaracao)
            for declaracao in modulo_de_ferramentas.declaracoes()
        ]
    )
    configuracao = types.GenerateContentConfig(tools=[ferramenta])

    partes = [types.Part.from_text(text=prompt)]
    for arquivo in arquivos or []:
        partes.append(
            types.Part.from_bytes(data=arquivo["dados"], mime_type=arquivo["tipo_mime"])
        )
    conversa = [types.Content(role="user", parts=partes)]

    acoes = []
    for _ in range(MAXIMO_PASSOS_DE_FERRAMENTA):
        resposta = _criar_resposta_do_gemini(cliente, modelo, conversa, configuracao)

        chamadas = resposta.function_calls
        if not chamadas:
            return resposta.text, acoes

        # A fala do modelo (com os pedidos de ferramenta) precisa entrar no
        # historico antes das respostas, senao a proxima requisicao fica com
        # resultado sem pergunta.
        conversa.append(resposta.candidates[0].content)

        respostas = []
        for chamada in chamadas:
            # Os anexos vao junto: e' assim que a foto anexada no chat chega a'
            # ferramenta de cadastro, referenciada pelo nome do arquivo.
            resultado = executar(
                chamada.name, dict(chamada.args or {}), anexos=arquivos
            )
            acoes.append({"ferramenta": chamada.name, "resultado": resultado})
            respostas.append(
                types.Part.from_function_response(
                    name=chamada.name, response=resultado
                )
            )
        # role="user", nao "tool": a doc do SDK mostra "tool", mas a API do
        # Gemini REJEITA esse papel com 400 INVALID_ARGUMENT ("Role 'tool' is
        # not supported") — visto na primeira chamada real, em 03/08/2026. Os
        # papeis aceitos sao SYSTEM/USER/MODEL e afins; o retorno de ferramenta
        # entra como uma fala do usuario contendo a function_response.
        conversa.append(types.Content(role="user", parts=respostas))

    # Estourou o teto: o modelo ficou pedindo ferramenta sem concluir. As acoes
    # ja executadas sao reais e vao junto — o professor precisa saber o que foi
    # gravado antes de a conversa ser interrompida.
    raise ErroDeChat(
        "o assistente não concluiu a ação depois de várias tentativas. "
        "Verifique na tela de Administração o que foi cadastrado."
    )


def responder(pergunta, transcricao, turma=None, materia=None, data=None, enviar=None):
    """Responde a pergunta do professor sobre aquela aula.

    `enviar` e' injetavel pro teste rodar sem rede e sem chave real.
    """
    if not chave_configurada():
        raise ErroDeChat(
            "chat não configurado: defina GEMINI_API_KEY no .env para usar o assistente"
        )
    if not (transcricao or "").strip():
        raise ErroDeChat("esta aula está sem transcrição para conversar")

    enviar = enviar or _enviar_ao_gemini
    prompt = montar_prompt_da_aula(
        pergunta, transcricao, turma=turma, materia=materia, data=data
    )

    try:
        texto = enviar(prompt, MODELO_PADRAO, os.environ[_VARIAVEL_DA_CHAVE].strip())
    except Exception as erro:
        raise ErroDeChat(f"falha ao consultar o assistente: {erro}") from erro

    return {"resposta": texto, "modelo": MODELO_PADRAO}


def responder_na_conversa(
    pergunta, historico=None, aulas=None, arquivos=None, enviar=None
):
    """Responde dentro de uma conversa do Cup AI.

    Diferente de responder(): aqui a pergunta pode vir SEM aula anexada — o
    professor conversa sobre o que quiser. O modelo vem da preferencia, lida
    agora e nao na inicializacao, pra a troca pela tela valer sem reiniciar.

    `arquivos` sao dicts {nome, tipo_mime, dados} ja lidos em memoria.

    E' o unico caminho com FERRAMENTAS ligadas: aqui o professor pede acoes
    ("cadastre esses alunos"), enquanto responder()/resumir_aula() so' leem uma
    transcricao. Devolve tambem `acoes` — o que foi de fato executado no banco,
    pra a tela poder recarregar a lista de alunos.
    """
    if not chave_configurada():
        raise ErroDeChat(
            "chat não configurado: defina GEMINI_API_KEY no .env para usar o assistente"
        )
    if not (pergunta or "").strip():
        raise ErroDeChat("escreva uma pergunta")

    enviar = enviar or _enviar_com_ferramentas
    modelo = preferencias.ler_modelo()
    # Os NOMES dos anexos vao no texto do prompt (os bytes vao a' parte, na
    # requisicao): sem isso o modelo nao tem como citar o arquivo certo ao
    # dizer de quem e' cada foto.
    texto_do_prompt = montar_prompt_do_assistente(
        pergunta,
        historico=historico,
        aulas=aulas,
        anexos=[a.get("nome") for a in arquivos or [] if a.get("nome")],
    )

    try:
        resultado = enviar(
            texto_do_prompt, modelo, os.environ[_VARIAVEL_DA_CHAVE].strip(), arquivos
        )
    except ErroDeChat:
        # Ja e' a mensagem pronta pro professor (ex.: teto de passos estourado).
        raise
    except Exception as erro:
        raise ErroDeChat(f"falha ao consultar o assistente: {erro}") from erro

    # `enviar` injetado nos testes (e o _enviar_ao_gemini simples) devolve so' o
    # texto; o caminho com ferramentas devolve (texto, acoes). Aceitar os dois
    # mantem os testes existentes validos sem duble de ferramenta.
    if isinstance(resultado, tuple):
        texto, acoes = resultado
    else:
        texto, acoes = resultado, []

    return {"resposta": texto, "modelo": modelo, "acoes": acoes}


def resumir_aula(transcricao, turma=None, materia=None, data=None, enviar=None):
    """Resumo da aula pro botao do relatorio.

    Usa o modelo escolhido pelo professor (lido AGORA, nao na inicializacao),
    igual a `responder_na_conversa` — trocar o modelo na tela vale aqui tambem.

    Transcricao vazia levanta ErroDeChat em vez de chamar o modelo: sem texto
    ele inventaria uma aula inteira, que e' o pior resultado possivel num
    resumo que o professor vai ler como registro do que aconteceu.
    """
    if not chave_configurada():
        raise ErroDeChat(
            "assistente não configurado: defina GEMINI_API_KEY no .env para gerar o resumo"
        )
    if not (transcricao or "").strip():
        raise ErroDeChat("esta aula está sem transcrição para resumir")

    enviar = enviar or _enviar_ao_gemini
    modelo = preferencias.ler_modelo()
    prompt = montar_prompt_do_resumo(
        transcricao, turma=turma, materia=materia, data=data
    )

    try:
        texto = enviar(prompt, modelo, os.environ[_VARIAVEL_DA_CHAVE].strip())
    except Exception as erro:
        raise ErroDeChat(f"falha ao gerar o resumo: {erro}") from erro

    return {"resumo": texto, "modelo": modelo}


def enviar_imagem(prompt, imagem, tipo_mime, modelo=None, enviar=None):
    """Manda UMA imagem com um prompt e devolve o texto da resposta.

    Existe pro modo Lousa, que precisa de uma coisa que o resto do modulo nao
    dava: uma pergunta sobre imagem, sem conversa, sem transcricao e sem
    ferramentas. Reusa `_enviar_ao_gemini`, que ja sabe mandar bytes inline —
    e' a mesma costura pela qual o cadastro por voz manda a foto do aluno.

    `enviar` injetavel pelo mesmo motivo de resumir_aula: deixa o teste rodar
    sem rede. Lembrando que duble NAO valida contrato de API — esta funcao
    precisa ser exercitada contra o Gemini real antes de ser dada por pronta.
    """
    if not chave_configurada():
        raise ErroDeChat(
            "assistente não configurado: defina GEMINI_API_KEY no .env para ler o quadro"
        )
    if not imagem:
        raise ErroDeChat("não há imagem para ler")

    enviar = enviar or _enviar_ao_gemini
    modelo = modelo or preferencias.ler_modelo()
    arquivos = [{"dados": imagem, "tipo_mime": tipo_mime}]

    try:
        return enviar(
            prompt, modelo, os.environ[_VARIAVEL_DA_CHAVE].strip(), arquivos
        )
    except Exception as erro:
        raise ErroDeChat(f"falha ao ler a imagem: {erro}") from erro
