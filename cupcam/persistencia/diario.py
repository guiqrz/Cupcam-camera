"""Monta o texto do diario de classe (feature I).

Funcoes PURAS: recebem dicts prontos e devolvem string. Nao tocam no banco e nao
chamam a IA. Ficam num modulo proprio, e nao dentro de consultas.py, porque
formatar texto nao e' consultar — e' a parte que da' pra testar linha a linha
sem subir banco nenhum.

POR QUE NAO TEM IA AQUI
------------------------
O conteudo ja foi gerado pela feature C no encerramento da aula, e a chamada ja
existe no banco. Passar isso por um modelo de novo so' acrescentaria uma chance
de o texto divergir do que esta gravado — pagando por isso. Determinismo aqui e'
recurso, nao limitacao: o professor cola este texto no sistema da escola, e o
mesmo diario tem que sair igual toda vez que ele abrir a tela.

PRIVACIDADE — POR QUE OS NOMES DOS AUSENTES SAEM DAQUI
------------------------------------------------------
Este e' o unico artefato do CUPCAM que nasce pra SAIR do app: o professor copia
e cola no diario oficial da escola. Ele carrega os nomes de quem faltou, por
decisao explicita do usuario em 06/08/2026, e o CLAUDE.md registra a excecao.

Presenca individual ja e' dado permitido no projeto (a tela de Chamada mostra
por aluno; o proibido e' engajamento por pessoa). O que o diario acrescenta e'
o cruzamento com o conteudo dado — e por isso ele carrega SO' presenca e
conteudo. Nunca engajamento, nunca transcricao, nunca leitura de comportamento.
"""

# Cabecalho de cada bloco. Constantes e nao literais espalhados: o teste checa
# o texto, e um titulo mudado em dois lugares vira bug silencioso.
TITULO_CONTEUDO = "Conteúdo trabalhado"
TITULO_TOPICOS = "Tópicos"
TITULO_ATE_ONDE = "Onde a aula parou"
TITULO_PRESENCA = "Presença"
TITULO_AUSENTES = "Ausentes"


def _data_legivel(timestamp):
    """"2026-08-05 10:15:11" vira "05/08/2026". Vazio se nao der pra ler."""
    texto = (timestamp or "").strip()
    if not texto:
        return ""
    partes = texto.split(" ")[0].split("-")
    if len(partes) != 3:
        return texto
    ano, mes, dia = partes
    if not (len(ano) == 4 and mes.isdigit() and dia.isdigit()):
        return texto
    return f"{dia}/{mes}/{ano}"


def _linha_de_identificacao(sessao):
    """"Turma 8A · Biologia · 05/08/2026", pulando o que nao existir.

    Materia e' None quando a sessao nao tem aula vinculada (professor ligou a
    camera na mao) — nesse caso a linha sai sem ela em vez de sair com um "None"
    no meio do texto que vai pro diario oficial.
    """
    partes = [
        (sessao.get("turma") or "").strip(),
        (sessao.get("materia") or "").strip(),
        _data_legivel(sessao.get("iniciada_em")),
    ]
    return " · ".join(parte for parte in partes if parte)


def montar_texto_do_diario(sessao, conteudo, chamada):
    """O diario da aula, pronto pro professor copiar.

    `conteudo` e' None quando a aula nao tem registro (o pos-sessao nao rodou, ou
    a aula nao teve material nenhum). O diario continua sendo gerado: a presenca
    sozinha ja e' o que a escola cobra todo dia, e um diario sem conteudo e'
    melhor que nenhum.

    `chamada` e' a lista de buscar_chamada_da_sessao. Turma sem aluno cadastrado
    vira lista vazia, e o bloco de presenca diz isso em vez de afirmar "0 de 0".
    """
    linhas = []

    identificacao = _linha_de_identificacao(sessao)
    if identificacao:
        linhas.append(identificacao)
        linhas.append("")

    linhas.extend(_bloco_de_conteudo(conteudo))
    linhas.append("")
    linhas.extend(_bloco_de_presenca(chamada))

    return "\n".join(linhas).strip()


def _bloco_de_conteudo(conteudo):
    """Topicos, resumo e onde a aula parou. Diz quando nao ha registro."""
    if conteudo is None:
        return [
            f"{TITULO_CONTEUDO}:",
            "Não há registro do conteúdo desta aula.",
        ]

    topicos = [
        t.strip() for t in (conteudo.get("topicos") or [])
        if isinstance(t, str) and t.strip()
    ]
    resumo = (conteudo.get("resumo") or "").strip()
    ate_onde = (conteudo.get("ate_onde") or "").strip()

    # Registro que nasceu vazio (fonte 'nenhuma', ou aula sem conteudo
    # pedagogico). Dizer isso e' mais honesto que imprimir tres titulos vazios.
    if not topicos and not resumo and not ate_onde:
        return [
            f"{TITULO_CONTEUDO}:",
            "Não há registro do conteúdo desta aula.",
        ]

    linhas = [f"{TITULO_CONTEUDO}:"]
    if resumo:
        linhas.append(resumo)

    if topicos:
        linhas.append("")
        linhas.append(f"{TITULO_TOPICOS}: {', '.join(topicos)}")

    if ate_onde:
        linhas.append("")
        linhas.append(f"{TITULO_ATE_ONDE}: {ate_onde}")

    return linhas


def _bloco_de_presenca(chamada):
    """Contagem + nomes dos ausentes.

    Os PRESENTES saem so' como numero, os AUSENTES saem nominalmente: e' o que
    um diario de classe registra (quem faltou justifica falta), e listar a turma
    inteira encheria o texto sem acrescentar nada.
    """
    if not chamada:
        return [
            f"{TITULO_PRESENCA}:",
            "Nenhum aluno cadastrado nesta turma.",
        ]

    total = len(chamada)
    presentes = sum(1 for aluno in chamada if aluno.get("presente") == 1)
    ausentes = [
        (aluno.get("nome") or aluno.get("ra") or "").strip()
        for aluno in chamada
        if aluno.get("presente") != 1
    ]
    ausentes = [nome for nome in ausentes if nome]

    pct = round(100.0 * presentes / total)
    linhas = [
        f"{TITULO_PRESENCA}:",
        f"{presentes} de {total} alunos presentes ({pct}%).",
    ]

    if ausentes:
        linhas.append("")
        linhas.append(f"{TITULO_AUSENTES}: {', '.join(ausentes)}.")

    return linhas
