"""Travas de contrato do conjunto de ferramentas do Cup AI.

Estas testes nao implementam novas ferramentas — elas ja' foram escritas nas
Tasks 3-6. O objetivo aqui e' garantir que o conjunto fica coeso:
- Toda declaracao tem um executor e vice-versa
- Sao exatamente as 7 ferramentas do escopo (nao mais, nao menos)
- Nenhuma ferramenta de delecao entrou
- Anexos sao restritos aos casos certos
- Ferramenta desconhecida nao derruba a conversa
- Ferramentas de escrita exigem confirmacao
- A ferramenta antiga "cadastrar_aluno" sumiu para de verdade

Se um teste falhar, e' uma inconsistencia real deixada por uma task anterior:
corrigir em cupcam/ia/ferramentas/__init__.py e anotar o que estava errado.
"""

import cupcam.ia.ferramentas as ferramentas


def test_toda_declaracao_tem_executor_e_vice_versa():
    """Fonte unica da verdade: declaracao sem executor faz o modelo chamar uma
    funcao que nao roda; executor sem declaracao e' codigo morto."""
    nomes_declarados = {d["name"] for d in ferramentas.declaracoes()}

    assert nomes_declarados == set(ferramentas.EXECUTORES)


def test_sao_as_sete_ferramentas_do_escopo():
    """Sete, nao oito: "checar se o RA existe" nao virou ferramenta propria —
    buscar_aluno responde isso quando recebe o RA como termo."""
    assert {d["name"] for d in ferramentas.declaracoes()} == {
        "listar_turmas", "listar_alunos", "buscar_aluno", "ver_grade",
        "cadastrar_alunos", "editar_aluno", "criar_turma",
    }


def test_nenhuma_ferramenta_de_delecao_foi_declarada():
    """Deletar apaga historico de presenca e ficou FORA por decisao do usuario.

    Nao e' so' "deletar" e "excluir": um dev futuro poderia nomear uma
    ferramenta "remover_aluno" ou "apagar_turma" sem conhecer a convencao.
    Esta lista protege contra o vocabulario plausivel de delecao em portugues.
    Nenhuma lista fecha 100%, mas estas 4 cobrem o que se usaria aqui.
    """
    palavras_delecao = {"deletar", "excluir", "remover", "apagar"}

    nomes_declarados = {d["name"] for d in ferramentas.declaracoes()}
    for nome in nomes_declarados:
        palavras_no_nome = nome.lower().split("_")
        assert not any(
            palavra in palavras_delecao for palavra in palavras_no_nome
        ), f"Ferramenta {nome!r} foi declarada com palavra de delecao"

    for nome in ferramentas.EXECUTORES:
        palavras_no_nome = nome.lower().split("_")
        assert not any(
            palavra in palavras_delecao for palavra in palavras_no_nome
        ), f"Executor {nome!r} foi registrado com palavra de delecao"


def test_ferramentas_com_anexo_sao_apenas_as_que_aceitam_foto():
    assert ferramentas.FERRAMENTAS_COM_ANEXO == {"cadastrar_alunos", "editar_aluno"}


def test_ferramenta_desconhecida_nao_derruba_a_conversa():
    """Ferramenta que o modelo alucinou nao derruba a conversa.

    A resposta deve ser um dict com ok=False e um campo erro nao-vazio que
    MENCIONA O NOME DA FERRAMENTA. Sem mencionar, o modelo nao consegue
    explicar ao professor o que deu errado — essencial pro assistente ser
    util. Usamos um nome inventado e distintivo na chamada pra poder verificar
    que ele aparece no texto do erro.
    """
    nome_inventado = "ferramenta_que_ninguem_criou_xyz123"
    resposta = ferramentas.executar(nome_inventado, {})

    assert resposta["ok"] is False
    assert "erro" in resposta, "Resposta de ferramenta desconhecida nao tem campo 'erro'"
    assert resposta["erro"], "Campo 'erro' nao pode estar vazio"
    assert nome_inventado in resposta["erro"], (
        f"Erro nao menciona o nome da ferramenta {nome_inventado!r}: "
        f"{resposta['erro']!r}"
    )


def test_declaracoes_de_escrita_exigem_confirmado():
    """Ferramentas de escrita nao podem rodar sem confirmacao do professor.

    Verifica que TODAS as 3 ferramentas de escrita do escopo existem, sao
    declaradas e exigem o campo confirmado. O loop com `if` nao valida
    presenca: se uma das 3 for renomeada ou sumir, o teste passa falsamente.
    Por isso acumulamos os nomes encontrados e comparamos com o conjunto
    esperado no final.
    """
    ferramentas_escrita_esperadas = {"cadastrar_alunos", "editar_aluno", "criar_turma"}
    declaracoes = ferramentas.declaracoes()
    nomes_declarados = {d["name"] for d in declaracoes}

    # Valida que todas as ferramentas esperadas foram declaradas.
    ferramentas_faltando = ferramentas_escrita_esperadas - nomes_declarados
    assert not ferramentas_faltando, (
        f"Ferramentas de escrita faltando em declaracoes(): {ferramentas_faltando}"
    )

    # Agora valida que cada uma tem o campo "confirmado".
    mapa_declaracoes = {d["name"]: d for d in declaracoes}
    for nome in ferramentas_escrita_esperadas:
        propriedades = mapa_declaracoes[nome]["parameters_json_schema"]["properties"]
        assert "confirmado" in propriedades, (
            f"Ferramenta {nome!r} nao tem campo 'confirmado' na declaracao"
        )


def test_campos_da_grade_proibem_o_modelo_de_inventar():
    """Nenhum campo da grade pode ficar sem a proibicao explicita de inventar.

    Visto na API real em 04/08/2026: pedindo "crie a turma X na sala Y" —
    sem dizer dia nem horario — o modelo preencheu "terca 07:00-12:00
    Biologia" sozinho. So' o campo 'sala' trazia "Nunca inventado" na
    descricao; os da grade nao traziam, e sao obrigatorios, entao o modelo
    completou em vez de perguntar.

    O portao de confirmacao mostra a invencao antes de gravar, entao nada e'
    gravado as escondidas. Mas grade errada e' cara de um jeito silencioso: a
    camera descobre a turma cruzando SALA + HORARIO, entao um dia inventado
    faz a turma nunca ser detectada — e o professor so' percebe na aula.

    A validacao de _criar_turma ja' recusa campo vazio; esta trava e' pro
    passo ANTERIOR, onde o modelo decide o que mandar.
    """
    declaracao = next(
        d for d in ferramentas.declaracoes() if d["name"] == "criar_turma"
    )
    propriedades = declaracao["parameters_json_schema"]["properties"]

    campos_da_grade = ("sala", "dia_semana", "hora_inicio", "hora_fim", "materia")
    for campo in campos_da_grade:
        descricao = propriedades[campo]["description"].lower()
        assert "nunca invent" in descricao, (
            f"Campo {campo!r} de criar_turma nao proibe o modelo de inventar. "
            "Sem essa instrucao o modelo preenche o dado que faltou em vez de "
            "perguntar ao professor."
        )
        assert "pergunte ao professor" in descricao, (
            f"Campo {campo!r} de criar_turma nao diz ao modelo o que fazer "
            "quando o dado falta. Proibir de inventar sem dar a saida deixa o "
            "modelo escolher sozinho."
        )


def test_o_cadastro_de_um_aluno_so_nao_existe_mais():
    """Duas ferramentas quase iguais fariam o modelo escolher errado; a lista
    de um item da' a mesma tela do v1."""
    assert "cadastrar_aluno" not in ferramentas.EXECUTORES
    assert "cadastrar_aluno" not in {d["name"] for d in ferramentas.declaracoes()}
