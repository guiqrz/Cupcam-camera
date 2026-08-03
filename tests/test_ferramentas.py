"""Testes das ferramentas que o Cup AI pode executar (tool calling).

O que estes testes existem pra impedir, em uma frase: o assistente dizer que
cadastrou sem ter cadastrado. Foi exatamente isso que o usuario viu em
02/08/2026 — sem ferramenta, "adicionei" e' so' a continuacao plausivel da
conversa, nunca um fato.

Por isso os testes cobrem tanto o caminho feliz quanto as recusas: campo
faltando, RA inventado, turma que nao existe e gravacao sem confirmacao.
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


def _alunos_no_banco():
    with banco.get_connection() as conn:
        return conn.execute("SELECT ra, nome, turma_id FROM alunos ORDER BY ra").fetchall()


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


# --- Cadastro: as recusas (o coracao da feature) -----------------------------

def test_cadastro_sem_ra_recusa_e_diz_o_que_falta(banco_temporario):
    """RA e' chave primaria do aluno em chamada/presenca/historico.

    A IA NAO pode invental-lo: um RA errado grava presenca na pessoa errada. A
    decisao do usuario em 03/08/2026 foi explicita — faltando dado, a IA avisa
    o que falta.
    """
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno", {"nome": "Ana Souza", "turma": "3A", "confirmado": True}
    )

    assert resultado["ok"] is False
    assert "ra" in resultado["faltando"]
    assert _alunos_no_banco() == []


def test_cadastro_sem_nome_recusa(banco_temporario):
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno", {"ra": "2024001", "turma": "3A", "confirmado": True}
    )

    assert resultado["ok"] is False
    assert "nome" in resultado["faltando"]
    assert _alunos_no_banco() == []


def test_cadastro_sem_turma_recusa(banco_temporario):
    resultado = ferramentas.executar(
        "cadastrar_aluno", {"ra": "2024001", "nome": "Ana Souza", "confirmado": True}
    )

    assert resultado["ok"] is False
    assert "turma" in resultado["faltando"]
    assert _alunos_no_banco() == []


def test_cadastro_lista_todos_os_campos_que_faltam_de_uma_vez(banco_temporario):
    """Pedir um campo por vez faria o professor conversar 3 turnos por aluno."""
    resultado = ferramentas.executar("cadastrar_aluno", {"confirmado": True})

    assert resultado["ok"] is False
    assert set(resultado["faltando"]) == {"ra", "nome", "turma"}


def test_cadastro_sem_confirmacao_nao_grava(banco_temporario):
    """Nome e RA de menor de idade: nada e' gravado sem "pode" explicito.

    A IA propoe, o professor confirma. Sem isso, uma frase ambigua no chat
    viraria escrita no banco.
    """
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno", {"ra": "2024001", "nome": "Ana Souza", "turma": "3A"}
    )

    assert resultado["ok"] is False
    assert resultado["precisa_confirmacao"] is True
    assert _alunos_no_banco() == []


def test_proposta_sem_confirmacao_mostra_o_que_seria_gravado(banco_temporario):
    """O professor confirma o que VIU — a proposta volta com os dados."""
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno", {"ra": "2024001", "nome": "Ana Souza", "turma": "3A"}
    )

    assert resultado["proposta"] == {
        "ra": "2024001",
        "nome": "Ana Souza",
        "turma": "3A",
    }


def test_cadastro_em_turma_inexistente_recusa(banco_temporario):
    """Turma errada = aluno invisivel na chamada. Melhor recusar que adivinhar."""
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno",
        {"ra": "2024001", "nome": "Ana Souza", "turma": "9Z", "confirmado": True},
    )

    assert resultado["ok"] is False
    assert "9Z" in resultado["erro"]
    assert _alunos_no_banco() == []


def test_ferramenta_desconhecida_recusa(banco_temporario):
    """Modelo pedindo ferramenta que nao existe nao pode virar excecao 500."""
    resultado = ferramentas.executar("deletar_tudo", {})

    assert resultado["ok"] is False
    assert "erro" in resultado


# --- Cadastro: o caminho feliz -----------------------------------------------

def test_cadastro_confirmado_grava_de_verdade(banco_temporario):
    """O teste que prova que "cadastrei" deixou de ser texto e virou escrita."""
    turma_id = _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno",
        {"ra": "2024001", "nome": "Ana Souza", "turma": "3A", "confirmado": True},
    )

    assert resultado["ok"] is True
    alunos = _alunos_no_banco()
    assert len(alunos) == 1
    assert alunos[0]["ra"] == "2024001"
    assert alunos[0]["nome"] == "Ana Souza"
    assert alunos[0]["turma_id"] == turma_id


def test_cadastro_avisa_que_o_aluno_ficou_sem_foto(banco_temporario):
    """Sem foto o aluno entra na chamada mas NAO e' reconhecido pela camera.

    O professor precisa saber disso na hora, senao descobre na proxima aula
    quando a chamada automatica nao acha o aluno.
    """
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno",
        {"ra": "2024001", "nome": "Ana Souza", "turma": "3A", "confirmado": True},
    )

    assert resultado["sem_foto"] is True
    assert "foto" in resultado["aviso"].lower()


def test_turma_e_encontrada_sem_diferenciar_maiuscula(banco_temporario):
    """O professor fala "3a", a turma esta cadastrada como "3A"."""
    turma_id = _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno",
        {"ra": "2024001", "nome": "Ana Souza", "turma": "3a", "confirmado": True},
    )

    assert resultado["ok"] is True
    assert _alunos_no_banco()[0]["turma_id"] == turma_id


def test_cadastrar_o_mesmo_ra_duas_vezes_nao_duplica(banco_temporario):
    """RA e' chave: o segundo cadastro atualiza, nao cria um aluno fantasma."""
    _criar_turma("3A")
    dados = {"ra": "2024001", "nome": "Ana Souza", "turma": "3A", "confirmado": True}
    ferramentas.executar("cadastrar_aluno", dados)

    ferramentas.executar("cadastrar_aluno", {**dados, "nome": "Ana Souza Lima"})

    alunos = _alunos_no_banco()
    assert len(alunos) == 1
    assert alunos[0]["nome"] == "Ana Souza Lima"


def test_campos_em_branco_contam_como_faltando(banco_temporario):
    """String vazia ou so' espaco nao e' dado — e' campo faltando."""
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno",
        {"ra": "   ", "nome": "", "turma": "3A", "confirmado": True},
    )

    assert resultado["ok"] is False
    assert set(resultado["faltando"]) == {"ra", "nome"}


def test_espacos_em_volta_do_dado_sao_removidos(banco_temporario):
    """Fala transcrita costuma vir com espaco sobrando."""
    _criar_turma("3A")

    ferramentas.executar(
        "cadastrar_aluno",
        {"ra": " 2024001 ", "nome": " Ana Souza ", "turma": " 3A ", "confirmado": True},
    )

    assert _alunos_no_banco()[0]["ra"] == "2024001"


# --- Declaracoes mandadas ao modelo ------------------------------------------

def test_declaracoes_cobrem_as_ferramentas_executaveis(banco_temporario):
    """Toda ferramenta declarada ao modelo precisa existir de verdade.

    Declarar uma que nao existe faz o modelo pedir algo que sempre falha; ter
    uma que nao foi declarada e' codigo morto.
    """
    declaradas = {d["name"] for d in ferramentas.declaracoes()}

    assert declaradas == set(ferramentas.EXECUTORES)


def test_declaracao_de_cadastro_exige_ra_nome_e_turma(banco_temporario):
    """O schema e' a primeira defesa: o modelo ja ve que os 3 sao obrigatorios."""
    declaracao = next(
        d for d in ferramentas.declaracoes() if d["name"] == "cadastrar_aluno"
    )

    obrigatorios = declaracao["parameters_json_schema"]["required"]
    assert set(obrigatorios) == {"ra", "nome", "turma"}


# --- Foto anexada no chat ----------------------------------------------------
# A foto nao vem "por voz": ela chega como anexo da mensagem. A ferramenta a
# referencia pelo NOME DO ARQUIVO, entao e' a IA quem declara de quem e' cada
# foto — e ela so' pode declarar depois de perguntar ao professor, porque nome
# de arquivo ("IMG_2024.jpg") quase nunca identifica a pessoa.

def _foto_falsa(nome="ana.jpg"):
    """Anexo no formato que a API monta: {nome, tipo_mime, dados}."""
    return {"nome": nome, "tipo_mime": "image/jpeg", "dados": b"bytes-da-foto"}


def test_cadastro_sem_foto_continua_funcionando(banco_temporario):
    """Anexo e' opcional: cadastro sem foto e' o caminho ja existente."""
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno",
        {"ra": "2024001", "nome": "Ana Souza", "turma": "3A", "confirmado": True},
    )

    assert resultado["ok"] is True
    assert resultado["sem_foto"] is True


def test_foto_citada_que_nao_foi_anexada_recusa(banco_temporario):
    """A IA nao pode inventar um anexo que o professor nao mandou."""
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno",
        {
            "ra": "2024001",
            "nome": "Ana Souza",
            "turma": "3A",
            "foto": "inexistente.jpg",
            "confirmado": True,
        },
        anexos=[_foto_falsa("ana.jpg")],
    )

    assert resultado["ok"] is False
    assert "inexistente.jpg" in resultado["erro"]
    assert _alunos_no_banco() == []


def test_foto_sem_rosto_recusa_e_nao_grava_o_aluno(banco_temporario):
    """Foto ilegivel ou sem rosto: nao cadastra pela metade.

    Gravar o aluno e perder a foto em silencio deixaria o professor achando que
    a camera vai reconhece-lo — e o erro so' apareceria na proxima aula.
    """
    _criar_turma("3A")

    def _explodir(_dados):
        raise ValueError("nao foi possivel ler a imagem enviada.")

    resultado = ferramentas.executar(
        "cadastrar_aluno",
        {
            "ra": "2024001",
            "nome": "Ana Souza",
            "turma": "3A",
            "foto": "ana.jpg",
            "confirmado": True,
        },
        anexos=[_foto_falsa("ana.jpg")],
        gerar_embedding=_explodir,
    )

    assert resultado["ok"] is False
    assert "rosto" in resultado["erro"].lower() or "imagem" in resultado["erro"].lower()
    assert _alunos_no_banco() == []


def test_foto_valida_grava_embedding_e_miniatura(banco_temporario):
    """Caminho feliz: o aluno passa a ser reconhecido pela camera."""
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno",
        {
            "ra": "2024001",
            "nome": "Ana Souza",
            "turma": "3A",
            "foto": "ana.jpg",
            "confirmado": True,
        },
        anexos=[_foto_falsa("ana.jpg")],
        gerar_embedding=lambda dados: b"embedding-falso",
        gerar_thumb=lambda dados: b"thumb-falsa",
    )

    assert resultado["ok"] is True
    assert resultado["sem_foto"] is False
    with banco.get_connection() as conn:
        face = conn.execute(
            "SELECT aluno_ra FROM faces_cadastradas WHERE aluno_ra = ?", ("2024001",)
        ).fetchone()
        thumb = conn.execute(
            "SELECT foto_thumb FROM alunos WHERE ra = ?", ("2024001",)
        ).fetchone()
    assert face is not None
    assert thumb["foto_thumb"] == b"thumb-falsa"


def test_nome_do_arquivo_e_comparado_sem_diferenciar_maiuscula(banco_temporario):
    """A IA copia o nome do anexo do jeito que leu; case nao pode reprovar."""
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno",
        {
            "ra": "2024001",
            "nome": "Ana Souza",
            "turma": "3A",
            "foto": "ANA.JPG",
            "confirmado": True,
        },
        anexos=[_foto_falsa("ana.jpg")],
        gerar_embedding=lambda dados: b"embedding-falso",
        gerar_thumb=lambda dados: b"thumb-falsa",
    )

    assert resultado["ok"] is True


def test_proposta_com_foto_mostra_qual_arquivo_sera_usado(banco_temporario):
    """O professor confirma a associacao foto->aluno que ele esta VENDO.

    E' a defesa contra trocar o rosto de um aluno pelo de outro: o erro so'
    apareceria semanas depois, na chamada marcando a pessoa errada.
    """
    _criar_turma("3A")

    resultado = ferramentas.executar(
        "cadastrar_aluno",
        {"ra": "2024001", "nome": "Ana Souza", "turma": "3A", "foto": "ana.jpg"},
        anexos=[_foto_falsa("ana.jpg")],
    )

    assert resultado["precisa_confirmacao"] is True
    assert resultado["proposta"]["foto"] == "ana.jpg"


def test_declaracao_avisa_para_perguntar_de_quem_e_a_foto(banco_temporario):
    """O comportamento pedido pelo usuario em 03/08/2026 vive na descricao da
    ferramenta: nome de arquivo que nao identifica a pessoa => pergunte."""
    declaracao = next(
        d for d in ferramentas.declaracoes() if d["name"] == "cadastrar_aluno"
    )

    texto = declaracao["parameters_json_schema"]["properties"]["foto"]["description"]
    assert "pergunte" in texto.lower()
