"""Testes das ferramentas que o Cup AI pode executar (tool calling).

O que estes testes existem pra impedir, em uma frase: o assistente dizer que
cadastrou sem ter cadastrado. Foi exatamente isso que o usuario viu em
02/08/2026 — sem ferramenta, "adicionei" e' so' a continuacao plausivel da
conversa, nunca um fato.

Os casos do cadastro de aluno em si (recusas, confirmacao, foto) migraram pra
tests/ferramentas/test_aluno.py como lista de um item, quando o cadastro
virou em lote (Task 4 do plano de 03/08/2026). Este arquivo ficou so' com o
que nao e' especifico do cadastro: leitura (listar_turmas), ferramenta
desconhecida e a paridade declaracao/executor.
"""

import pytest

import cupcam.ia.ferramentas as ferramentas
import cupcam.persistencia.banco as banco


# --- Helpers -----------------------------------------------------------------

def _criar_turma(nome="3A", sala_id="sala_32A"):
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", (nome, sala_id)
        )
        return cursor.lastrowid


# --- Listar turmas -----------------------------------------------------------

def test_listar_turmas_devolve_nome_e_id(banco_temporario):
    """A IA precisa disso pra traduzir "3A" no turma_id que o banco usa."""
    turma_id = _criar_turma("3A")

    resultado = ferramentas.executar("listar_turmas", {})

    assert resultado["ok"] is True
    assert {"id": turma_id, "nome": "3A", "sala": "sala_32A"} in resultado["turmas"]


def test_listar_turmas_sem_turma_nenhuma_nao_quebra(banco_temporario):
    resultado = ferramentas.executar("listar_turmas", {})

    assert resultado["ok"] is True
    assert resultado["turmas"] == []


def test_ferramenta_desconhecida_recusa(banco_temporario):
    """Modelo pedindo ferramenta que nao existe nao pode virar excecao 500."""
    resultado = ferramentas.executar("deletar_tudo", {})

    assert resultado["ok"] is False
    assert "erro" in resultado


# --- Declaracoes mandadas ao modelo ------------------------------------------

def test_declaracoes_cobrem_as_ferramentas_executaveis(banco_temporario):
    """Toda ferramenta declarada ao modelo precisa existir de verdade.

    Declarar uma que nao existe faz o modelo pedir algo que sempre falha; ter
    uma que nao foi declarada e' codigo morto.
    """
    declaradas = {d["name"] for d in ferramentas.declaracoes()}

    assert declaradas == set(ferramentas.EXECUTORES)


def test_declaracao_de_cadastro_exige_a_lista_de_alunos(banco_temporario):
    """O schema e' a primeira defesa: o modelo ja ve que a lista e' obrigatoria."""
    declaracao = next(
        d for d in ferramentas.declaracoes() if d["name"] == "cadastrar_alunos"
    )

    obrigatorios = declaracao["parameters_json_schema"]["required"]
    assert obrigatorios == ["alunos"]

    item = declaracao["parameters_json_schema"]["properties"]["alunos"]["items"]
    assert set(item["required"]) == {"ra", "nome", "turma"}


def test_declaracao_avisa_para_perguntar_de_quem_e_a_foto(banco_temporario):
    """O comportamento pedido pelo usuario em 03/08/2026 vive na descricao da
    ferramenta: nome de arquivo que nao identifica a pessoa => pergunte."""
    declaracao = next(
        d for d in ferramentas.declaracoes() if d["name"] == "cadastrar_alunos"
    )

    item = declaracao["parameters_json_schema"]["properties"]["alunos"]["items"]
    texto = item["properties"]["foto"]["description"]
    assert "pergunte" in texto.lower()


def test_declaracao_avisa_para_mandar_todos_numa_unica_chamada(banco_temporario):
    """A razao de existir do lote: 30 alunos nao podem virar 30 chamadas."""
    declaracao = next(
        d for d in ferramentas.declaracoes() if d["name"] == "cadastrar_alunos"
    )

    assert "única chamada" in declaracao["description"]
