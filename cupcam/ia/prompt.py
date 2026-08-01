"""Monta o prompt do chat sobre uma aula.

Funcao PURA de proposito: montar prompt e' a parte que da' pra testar de
verdade, e ela nao precisa de rede nem de chave de API.

Uma aula de 50 min tem ~9 mil tokens de texto, o que cabe folgado no contexto —
por isso o v1 manda a transcricao inteira em vez de fazer busca semantica.
"""

# ~120 mil caracteres deixa margem larga pro limite de contexto do modelo, mesmo
# contando a pergunta e as instrucoes. Aula normal nao chega perto.
LIMITE_CARACTERES_CONTEXTO = 120000


def montar_prompt_da_aula(pergunta, transcricao, turma=None, materia=None, data=None):
    """Prompt pro modelo responder sobre UMA aula.

    turma/materia/data sao opcionais: sessao sem aula agendada nao tem materia
    nem horario, e o prompt nao pode escrever "None" pro modelo ler.
    """
    contexto = transcricao
    aviso_corte = ""
    if len(contexto) > LIMITE_CARACTERES_CONTEXTO:
        # Fica com o FIM: o professor costuma perguntar sobre o que foi dito por
        # ultimo ("o que prometi pra proxima?"), e o comeco da aula e' chamada.
        contexto = contexto[-LIMITE_CARACTERES_CONTEXTO:]
        aviso_corte = (
            "\n\nAVISO: a transcrição foi longa e você está vendo apenas o "
            "trecho final da aula.\n"
        )

    identificacao = []
    if turma:
        identificacao.append(f"turma {turma}")
    if materia:
        identificacao.append(f"matéria {materia}")
    if data:
        identificacao.append(f"em {data}")
    cabecalho = f" ({', '.join(identificacao)})" if identificacao else ""

    return (
        "Você é um assistente do professor. Abaixo está a transcrição automática "
        f"de uma aula{cabecalho}.\n\n"
        "Regras da sua resposta:\n"
        "- Responda apenas com base na transcrição. Se a informação não estiver "
        "lá, diga que não encontrou na aula em vez de supor.\n"
        "- A transcrição é automática e pode conter erros de reconhecimento; "
        "quando um trecho parecer incorreto, diga isso.\n"
        "- Responda em português do Brasil, de forma direta.\n"
        f"{aviso_corte}"
        f"\n--- TRANSCRIÇÃO ---\n{contexto}\n--- FIM DA TRANSCRIÇÃO ---\n\n"
        f"Pergunta do professor: {pergunta}"
    )


_INSTRUCOES_DO_ASSISTENTE = (
    "Você é o Cup AI, assistente do professor no CUPCAM.\n\n"
    "Regras da sua resposta:\n"
    "- Responda em português do Brasil, de forma direta.\n"
    "- Quando houver aula anexada, baseie-se nela. Se a informação não estiver "
    "lá, diga que não encontrou em vez de supor.\n"
    "- As transcrições são automáticas e podem conter erros de reconhecimento; "
    "quando um trecho parecer incorreto, diga isso.\n"
    "- Nunca comente o desempenho de alunos individualmente: os dados de "
    "comportamento da turma são coletivos e anônimos.\n"
)


def _bloco_de_aulas(aulas):
    """Transcricoes anexadas, numeradas e cortadas pelo limite de contexto.

    O limite e' dividido entre as aulas pra que anexar 3 aulas nao estoure o
    contexto — cada uma fica com uma fatia.
    """
    if not aulas:
        return "\nNenhuma aula anexada a esta conversa.\n"

    fatia = LIMITE_CARACTERES_CONTEXTO // len(aulas)
    partes = []

    for indice, aula in enumerate(aulas, start=1):
        texto = aula.get("texto") or ""
        aviso = ""
        if len(texto) > fatia:
            # Fica com o FIM, mesma razao de montar_prompt_da_aula: o professor
            # pergunta sobre o que foi dito por ultimo.
            texto = texto[-fatia:]
            aviso = " (apenas o trecho final)"

        identificacao = ", ".join(
            parte
            for parte in (
                f"turma {aula['turma']}" if aula.get("turma") else "",
                f"matéria {aula['materia']}" if aula.get("materia") else "",
                f"em {aula['data']}" if aula.get("data") else "",
            )
            if parte
        )
        cabecalho = f" ({identificacao})" if identificacao else ""

        partes.append(
            f"\n--- AULA {indice}{cabecalho}{aviso} ---\n{texto}\n"
            f"--- FIM DA AULA {indice} ---\n"
        )

    return "".join(partes)


def _bloco_de_historico(historico):
    """Conversa anterior, ja cortada na janela por quem chamou."""
    if not historico:
        return ""

    linhas = [
        f"{'Professor' if m['papel'] == 'professor' else 'Assistente'}: {m['texto']}"
        for m in historico
    ]
    return "\n--- CONVERSA ATÉ AQUI ---\n" + "\n".join(linhas) + "\n--- FIM ---\n"


def montar_prompt_do_assistente(pergunta, historico=None, aulas=None):
    """Prompt do Cup AI: instrucoes + aulas anexadas + historico + pergunta."""
    return (
        _INSTRUCOES_DO_ASSISTENTE
        + _bloco_de_aulas(aulas)
        + _bloco_de_historico(historico)
        + f"\nPergunta do professor: {pergunta}"
    )
