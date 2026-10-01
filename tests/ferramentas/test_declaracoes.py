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


def test_a_lista_de_ferramentas_e_fechada():
    """A lista fechada. "Checar se o RA existe" continua NAO sendo ferramenta
    propria — buscar_aluno responde isso quando recebe o RA como termo.

    adicionar_aulas entrou em 04/08/2026: o professor pediu pra cadastrar a
    grade de uma turma ja criada e o assistente respondeu que nao era possivel.

    buscar_conteudo_das_aulas entrou em 06/08/2026: leitura pura do material
    das ultimas aulas, pro Cup AI gerar conteudo do aluno sem inventar.

    gerenciar_agenda, gerenciar_plano e gerenciar_lembretes entraram em
    06/09/2026 (fatia 1 do agente): a camada de negocio das tres ja existia e
    era usada pelas telas, e o professor podia marcar prova, escrever plano e
    anotar lembrete clicando, mas nao pedindo na conversa.

    gerar_material_adaptado entrou por ultimo, e e' a de maior risco: leva a
    ficha de apoio (dado de saude) ao modelo, atravessando a trava 3 do
    fichas.py com autorizacao explicita do dono em 05/09/2026 e sete travas
    substitutas — ver tests/ferramentas/test_material_adaptado.py.

    consultar_historico entrou junto: presenca e numeros coletivos da aula.
    O CONTEUDO dado continua em buscar_conteudo_das_aulas, que tem travas
    proprias (feature E, material do aluno).

    Cada uma e' UMA ferramenta com parametro `acao`, e nao tres ou quatro
    separadas — cada declaracao custa ~367 tokens, e o modelo escolhe pior entre
    muitas ferramentas quase iguais do que entre uma com acoes nomeadas.

    listar_assuntos, buscar_questoes e montar_lista_de_exercicios entraram em
    27/09/2026 (Task 7 da lista de exercicios): as duas primeiras nunca chamam
    IA, so' leem o banco de questoes (mesmo principio de
    buscar_conteudo_das_aulas); a terceira so' grava ids que buscar_questoes
    ja devolveu, nunca escreve uma questao.

    preparar_planejamento e salvar_planos_de_aula entraram em 29/09/2026
    (planejamento de aula): a primeira so' le o historico COLETIVO da turma,
    a segunda so' CRIA planos — gravar na agenda e' botao do professor.
    """
    assert {d["name"] for d in ferramentas.declaracoes()} == {
        "listar_turmas", "listar_alunos", "buscar_aluno", "ver_grade",
        "buscar_conteudo_das_aulas",
        "cadastrar_alunos", "editar_aluno", "criar_turma", "adicionar_aulas",
        "gerenciar_agenda", "gerenciar_plano", "gerenciar_lembretes",
        "consultar_historico", "gerar_material_adaptado",
        "listar_assuntos", "buscar_questoes", "montar_lista_de_exercicios",
        "preparar_planejamento", "salvar_planos_de_aula",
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

    Vale pras DUAS ferramentas que gravam grade. Com a leitura de grade por
    arquivo anexado, o risco cresceu: uma linha borrada da planilha vira
    horario plausivel com a mesma facilidade com que um pedido incompleto
    virava.
    """
    por_nome = {d["name"]: d for d in ferramentas.declaracoes()}

    # A sala continua morando na propria criar_turma: e' identidade da turma,
    # nao item de grade.
    sala = por_nome["criar_turma"]["parameters_json_schema"]["properties"]["sala"]
    assert "nunca invent" in sala["description"].lower()
    assert "pergunte ao professor" in sala["description"].lower()

    # Os campos da aula vivem no schema compartilhado, e as DUAS ferramentas
    # que gravam grade precisam carregar a proibicao — uma delas sem a trava
    # seria o caminho por onde o horario inventado voltaria.
    for ferramenta in ("criar_turma", "adicionar_aulas"):
        propriedades = por_nome[ferramenta]["parameters_json_schema"]["properties"]
        campos = propriedades["aulas"]["items"]["properties"]
        for campo in ("dia_semana", "hora_inicio", "hora_fim", "materia"):
            descricao = campos[campo]["description"].lower()
            assert "nunca invent" in descricao, (
                f"Campo {campo!r} de {ferramenta} nao proibe o modelo de "
                "inventar. Sem essa instrucao ele preenche o dado que faltou "
                "em vez de perguntar ao professor — visto na API real em "
                "04/08/2026."
            )


def test_o_cadastro_de_um_aluno_so_nao_existe_mais():
    """Duas ferramentas quase iguais fariam o modelo escolher errado; a lista
    de um item da' a mesma tela do v1."""
    assert "cadastrar_aluno" not in ferramentas.EXECUTORES
    assert "cadastrar_aluno" not in {d["name"] for d in ferramentas.declaracoes()}


def test_buscar_conteudo_das_aulas_esta_declarada():
    nomes = {d["name"] for d in ferramentas.declaracoes()}
    assert "buscar_conteudo_das_aulas" in nomes
    assert "buscar_conteudo_das_aulas" in ferramentas.EXECUTORES


def test_buscar_conteudo_das_aulas_nao_escreve_no_banco():
    """Leitura pura: sem portao de confirmacao e sem anexo.

    Se ela entrasse em FERRAMENTAS_QUE_ESCREVEM, um ok=True dela descartaria os
    anexos pendentes de um cadastro em andamento.
    """
    assert "buscar_conteudo_das_aulas" not in ferramentas.FERRAMENTAS_QUE_ESCREVEM
    assert "buscar_conteudo_das_aulas" not in ferramentas.FERRAMENTAS_COM_ANEXO


def test_declaracao_do_material_proibe_completar_o_conteudo():
    """A proibicao mora no SCHEMA, nao so' no prompt de sistema.

    Licao de 04/08/2026: o modelo inventou uma grade inteira porque nada NO
    CAMPO dizia o contrario.
    """
    declaracao = next(
        d for d in ferramentas.declaracoes()
        if d["name"] == "buscar_conteudo_das_aulas"
    )
    descricao = declaracao["description"].lower()
    assert "não invente" in descricao or "nao invente" in descricao
    assert "aulas_sem_registro" in descricao


def test_campo_quantidade_proibe_o_modelo_de_escolher_sozinho():
    """Mesmo padrao de test_campos_da_grade_proibem_o_modelo_de_inventar,
    aplicado ao campo 'quantidade' de buscar_conteudo_das_aulas.

    Todo outro campo fabricavel do arquivo ('sala', 'dia_semana',
    'hora_inicio', 'hora_fim', 'materia', 'ra') ja' carrega "Nunca
    inventado(a)" na propria descricao. 'quantidade' era a excecao: o codigo
    se defende (_quantidade_valida corta fora de 1-10), mas a licao de
    04/08/2026 foi que proibicao so' no prompt de sistema nao impede o
    modelo de preencher um campo que ninguem pediu — a trava tem que estar
    em duas camadas.
    """
    declaracao = next(
        d for d in ferramentas.declaracoes()
        if d["name"] == "buscar_conteudo_das_aulas"
    )
    campo = declaracao["parameters_json_schema"]["properties"]["quantidade"]
    descricao = campo["description"].lower()

    assert "nunca invent" in descricao, (
        "Campo 'quantidade' de buscar_conteudo_das_aulas nao proibe o "
        "modelo de inventar. Sem essa instrucao ele pode preencher um "
        "numero que o professor nao pediu, em vez de omitir o campo (o "
        "padrao entra sozinho) ou perguntar."
    )


# --- Trava central de confirmacao (06/09/2026) -------------------------------
#
# Cada ferramenta ja checava `argumentos["confirmado"]` no proprio corpo. A
# garantia dependia de quem escreve a PROXIMA lembrar de fazer igual — e o Cup
# AI vai ganhar ferramentas que criam evento, remarcam aula e sobrescrevem
# plano. Uma que esquecesse a linha gravaria direto, sem nada quebrar, ate o
# dado errado aparecer na tela.


def test_toda_ferramenta_que_exige_confirmacao_tambem_escreve():
    """Exigir confirmacao de uma LEITURA seria so' atrito.

    Pedir "posso?" pra listar turmas nao protege ninguem e ensina o professor a
    confirmar no automatico — que e' como a confirmacao perde o valor onde ela
    importa.
    """
    assert ferramentas.ACOES_QUE_EXIGEM_CONFIRMACAO <= ferramentas.FERRAMENTAS_QUE_ESCREVEM


def test_toda_ferramenta_que_escreve_esta_declarada_ao_modelo():
    """Trava contra a lista envelhecer: ferramenta nova que grava e nao entra em
    ACOES_QUE_EXIGEM_CONFIRMACAO passaria despercebida."""
    declaradas = {d["name"] for d in ferramentas.declaracoes()}
    assert ferramentas.ACOES_QUE_EXIGEM_CONFIRMACAO <= declaradas


def test_gravar_sem_confirmacao_e_barrado_pelo_executor(monkeypatch):
    """O caso que a trava existe pra pegar.

    Simula uma ferramenta que ESQUECEU de checar `confirmado` e gravou direto.
    Antes desta rede, o ok=true passaria e o modelo anunciaria ao professor um
    cadastro que ele nunca autorizou.
    """
    monkeypatch.setitem(
        ferramentas.EXECUTORES,
        "cadastrar_alunos",
        lambda argumentos, anexos=None, **extras: {"ok": True, "gravados": ["123"]},
    )

    resultado = ferramentas.executar("cadastrar_alunos", {"itens": [{"ra": "123"}]})

    assert resultado["ok"] is False
    assert "confirmação do professor" in resultado["erro"]
    assert "gravados" not in resultado


def test_com_confirmacao_a_escrita_passa(monkeypatch):
    monkeypatch.setitem(
        ferramentas.EXECUTORES,
        "cadastrar_alunos",
        lambda argumentos, anexos=None, **extras: {"ok": True, "gravados": ["123"]},
    )

    resultado = ferramentas.executar(
        "cadastrar_alunos", {"itens": [{"ra": "123"}], "confirmado": True}
    )

    assert resultado["ok"] is True
    assert resultado["gravados"] == ["123"]


def test_a_proposta_sem_confirmacao_atravessa_intacta(monkeypatch):
    """A trava olha ok=True, nao a ausencia de `confirmado`.

    A PROPOSTA (ok=False + resumo) e' justamente o caminho correto, e barra-la
    deixaria o professor sem o texto que ele precisa ler pra decidir.
    """
    proposta = {"ok": False, "precisa_confirmacao": True, "resumo": "Vou cadastrar 1"}
    monkeypatch.setitem(
        ferramentas.EXECUTORES,
        "cadastrar_alunos",
        lambda argumentos, anexos=None, **extras: proposta,
    )

    resultado = ferramentas.executar("cadastrar_alunos", {"itens": []})

    assert resultado == proposta
    assert resultado["resumo"] == "Vou cadastrar 1"


def test_leitura_nao_e_afetada_pela_trava(monkeypatch):
    """Consulta devolve ok=True sem confirmacao nenhuma, e tem que continuar."""
    monkeypatch.setitem(
        ferramentas.EXECUTORES,
        "listar_turmas",
        lambda argumentos: {"ok": True, "turmas": ["9A"]},
    )

    resultado = ferramentas.executar("listar_turmas", {})

    assert resultado["ok"] is True
