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
    """Deletar apaga historico de presenca e ficou FORA por decisao do usuario."""
    nomes = {d["name"] for d in ferramentas.declaracoes()}

    assert not any("deletar" in nome or "excluir" in nome for nome in nomes)
    assert not any("deletar" in nome for nome in ferramentas.EXECUTORES)


def test_ferramentas_com_anexo_sao_apenas_as_que_aceitam_foto():
    assert ferramentas.FERRAMENTAS_COM_ANEXO == {"cadastrar_alunos", "editar_aluno"}


def test_ferramenta_desconhecida_nao_derruba_a_conversa():
    resposta = ferramentas.executar("apagar_tudo", {})

    assert resposta["ok"] is False
    assert "não existe" in resposta["erro"]


def test_declaracoes_de_escrita_exigem_confirmado():
    for declaracao in ferramentas.declaracoes():
        if declaracao["name"] in {"cadastrar_alunos", "editar_aluno", "criar_turma"}:
            propriedades = declaracao["parameters_json_schema"]["properties"]
            assert "confirmado" in propriedades


def test_o_cadastro_de_um_aluno_so_nao_existe_mais():
    """Duas ferramentas quase iguais fariam o modelo escolher errado; a lista
    de um item da' a mesma tela do v1."""
    assert "cadastrar_aluno" not in ferramentas.EXECUTORES
    assert "cadastrar_aluno" not in {d["name"] for d in ferramentas.declaracoes()}
