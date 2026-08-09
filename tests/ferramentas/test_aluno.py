"""Testes do cadastro de aluno em lote (substitui o cadastro de um so').

O que estes testes existem pra impedir, em uma frase: o assistente dizer que
cadastrou sem ter cadastrado — ou cadastrar so' metade da lista sem avisar.

Casos migrados de tests/test_ferramentas.py (cadastro singular), como lista de
um item: as travas que provavam (RA nao inventado, confirmacao obrigatoria,
foto sem rosto, anexo inexistente) continuam valendo no lote.
"""

import pytest

import cupcam.persistencia.banco as _banco
from cupcam.gestao import alunos, turmas
from cupcam.ia.ferramentas import aluno, consulta
from cupcam.persistencia.banco import get_connection


# --- Propor sem gravar --------------------------------------------------------

def test_lote_sem_confirmacao_nao_grava_nada(banco):
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos(
        {"alunos": [{"ra": "10234", "nome": "Ana Souza", "turma": "3A"}]}
    )

    assert resposta["precisa_confirmacao"] is True
    assert consulta._listar_alunos({"turma": "3A"})["alunos"] == []


def test_resumo_da_proposta_lista_todos_os_alunos(banco):
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "alunos": [
            {"ra": "10234", "nome": "Ana Souza", "turma": "3A"},
            {"ra": "10235", "nome": "Bruno Lima", "turma": "3A"},
        ]
    })

    assert "10234" in resposta["resumo"]
    assert "10235" in resposta["resumo"]
    assert "(sem foto)" in resposta["resumo"]


def test_resumo_da_proposta_mostra_o_nome_canonico_da_turma_nao_o_digitado(banco):
    """IMPORTANT 2 do review de 06/08/2026: o professor digitou (o modelo
    mandou) turma="8A", mas a turma cadastrada e' "Turma 8A". A tabela que o
    professor le antes de confirmar tem que mostrar "Turma 8A" — senao ele
    confirma "8A" e o aluno e' gravado numa turma com outro nome na tela,
    quebrando a garantia de formatar_tabela (mostrar o que SERA gravado).
    """
    turmas.cadastrar_turma("Turma 8A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "alunos": [{"ra": "10234", "nome": "Ana Souza", "turma": "8A"}],
    })

    assert "Turma 8A" in resposta["resumo"]
    assert resposta["proposta"][0]["turma"] == "Turma 8A"


# --- Caminho feliz -------------------------------------------------------------

def test_lote_confirmado_grava_todos(banco):
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [
            {"ra": "10234", "nome": "Ana Souza", "turma": "3A"},
            {"ra": "10235", "nome": "Bruno Lima", "turma": "3A"},
        ],
    })

    assert resposta["ok"] is True
    assert [a["ra"] for a in resposta["gravados"]] == ["10234", "10235"]
    assert resposta["falharam"] == []
    assert len(consulta._listar_alunos({"turma": "3A"})["alunos"]) == 2


def test_falha_em_um_aluno_nao_derruba_os_outros(banco):
    """Escolha do usuario (03/08): grava os que deram certo e diz quais falharam."""
    turmas.cadastrar_turma("3A", "sala-01")

    def gerar_embedding(dados):
        if dados == b"ruim":
            raise ValueError("nenhum rosto detectado")
        return b"embedding"

    resposta = aluno._cadastrar_alunos(
        {
            "confirmado": True,
            "alunos": [
                {"ra": "10234", "nome": "Ana Souza", "turma": "3A", "foto": "ana.jpg"},
                {"ra": "10236", "nome": "Carla Dias", "turma": "3A", "foto": "carla.jpg"},
            ],
        },
        anexos=[
            {"nome": "ana.jpg", "dados": b"boa"},
            {"nome": "carla.jpg", "dados": b"ruim"},
        ],
        gerar_embedding=gerar_embedding,
        gerar_thumb=lambda dados: b"thumb",
    )

    assert [a["ra"] for a in resposta["gravados"]] == ["10234"]
    assert resposta["falharam"][0]["ra"] == "10236"
    assert "rosto" in resposta["falharam"][0]["motivo"]
    assert [a["ra"] for a in consulta._listar_alunos({"turma": "3A"})["alunos"]] == ["10234"]


# --- Validacao roda ANTES de gravar qualquer um -------------------------------

def test_lote_com_um_aluno_sem_ra_recusa_a_lista_inteira_antes_de_gravar(banco):
    """Validacao roda ANTES de qualquer escrita: campo faltando e' erro do professor."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [
            {"ra": "10234", "nome": "Ana Souza", "turma": "3A"},
            {"nome": "Bruno Lima", "turma": "3A"},
        ],
    })

    assert resposta["ok"] is False
    assert "ra" in resposta["erro"]
    assert consulta._listar_alunos({"turma": "3A"})["alunos"] == []


def test_lote_vazio_recusa(banco):
    resposta = aluno._cadastrar_alunos({"confirmado": True, "alunos": []})

    assert resposta["ok"] is False


def test_turma_inexistente_recusa_antes_de_gravar(banco):
    """Lista com um aluno valido e outro de turma inexistente: nenhum e' gravado.

    Provar so' com um item nao bastaria — o teste de um so' item nao mostra
    que a validacao roda pra lista INTEIRA antes de qualquer escrita. Com dois
    alunos, o primeiro (valido) tambem precisa continuar de fora do banco: e'
    a diferenca entre "recusou" e "recusou sem deixar meia lista gravada".
    """
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [
            {"ra": "1", "nome": "Ana", "turma": "3A"},
            {"ra": "2", "nome": "Bruno", "turma": "9Z"},
        ],
    })

    assert resposta["ok"] is False
    assert "9Z" in resposta["erro"]
    assert consulta._listar_alunos({"turma": "3A"})["alunos"] == []


def test_foto_inexistente_recusa_quando_ha_MAIS_DE_UMA_anexada(banco):
    """Com duas fotos, o nome errado recusa: adivinhar gravaria a imagem de um
    aluno no cadastro de outro.

    Mudou em 04/08/2026: com UMA foto so' o nome deixou de ser exigido (ver
    test_foto_unica_com_nome_errado_ainda_cadastra). O modelo erra esse rotulo
    com frequencia, e ali nao ha ambiguidade a proteger.
    """
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos(
        {
            "confirmado": True,
            "alunos": [{"ra": "1", "nome": "Ana", "turma": "3A", "foto": "fantasma.jpg"}],
        },
        anexos=[{"nome": "ana.jpg", "dados": b"boa"}, {"nome": "bruno.jpg", "dados": b"boa"}],
    )

    assert resposta["ok"] is False
    assert "fantasma.jpg" in resposta["erro"]


def test_foto_unica_com_nome_errado_ainda_cadastra(banco):
    """O modelo erra o nome do arquivo, e a foto certa e' a unica que existe.

    Visto na API real duas vezes: "file_0.png" em 03/08/2026 e
    "input_file_0.png" em 04/08/2026, este ja com o nome verdadeiro escrito no
    prompt. Nos dois casos o professor anexou UMA foto, era a certa, e o
    cadastro falhava por causa do rotulo.
    """
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos(
        {
            "confirmado": True,
            "alunos": [
                {"ra": "1", "nome": "Ana", "turma": "3A", "foto": "input_file_0.png"}
            ],
        },
        anexos=[{"nome": "ana.jpg", "dados": b"boa"}],
        gerar_embedding=lambda dados: b"embedding",
        gerar_thumb=lambda dados: b"thumb",
    )

    assert resposta["ok"] is True
    assert resposta["gravados"][0]["ra"] == "1"


# --- Casos migrados de tests/test_ferramentas.py (cadastro singular) ----------
# Cada caso abaixo prova, como lista de UM item, a mesma trava que o teste
# antigo provava no cadastro singular. Mapeamento completo no relatorio da
# task (task-4-report.md).

def test_sem_ra_recusa_e_diz_o_que_falta(banco):
    """Antigo: test_cadastro_sem_ra_recusa_e_diz_o_que_falta."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [{"nome": "Ana Souza", "turma": "3A"}],
    })

    assert resposta["ok"] is False
    assert "ra" in resposta["erro"]
    assert consulta._listar_alunos({"turma": "3A"})["alunos"] == []


def test_sem_nome_recusa(banco):
    """Antigo: test_cadastro_sem_nome_recusa."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [{"ra": "2024001", "turma": "3A"}],
    })

    assert resposta["ok"] is False
    assert "nome" in resposta["erro"]
    assert consulta._listar_alunos({"turma": "3A"})["alunos"] == []


def test_sem_turma_recusa(banco):
    """Antigo: test_cadastro_sem_turma_recusa."""
    resposta = aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [{"ra": "2024001", "nome": "Ana Souza"}],
    })

    assert resposta["ok"] is False
    assert "turma" in resposta["erro"]


def test_lista_todos_os_campos_que_faltam_de_uma_vez(banco):
    """Antigo: test_cadastro_lista_todos_os_campos_que_faltam_de_uma_vez.

    Pedir um campo por vez faria o professor conversar 3 turnos por aluno.
    """
    resposta = aluno._cadastrar_alunos({"confirmado": True, "alunos": [{}]})

    assert resposta["ok"] is False
    for campo in ("ra", "nome", "turma"):
        assert campo in resposta["erro"]


def test_proposta_sem_confirmacao_mostra_o_que_seria_gravado(banco):
    """Antigo: test_proposta_sem_confirmacao_mostra_o_que_seria_gravado."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "alunos": [{"ra": "2024001", "nome": "Ana Souza", "turma": "3A"}],
    })

    assert resposta["proposta"] == [
        {"ra": "2024001", "nome": "Ana Souza", "turma": "3A", "foto": ""}
    ]


def test_confirmado_grava_de_verdade(banco):
    """Antigo: test_cadastro_confirmado_grava_de_verdade."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [{"ra": "2024001", "nome": "Ana Souza", "turma": "3A"}],
    })

    assert resposta["ok"] is True
    alunos_da_turma = consulta._listar_alunos({"turma": "3A"})["alunos"]
    assert alunos_da_turma == [{"ra": "2024001", "nome": "Ana Souza"}]


def test_avisa_que_o_aluno_ficou_sem_foto(banco):
    """Antigo: test_cadastro_avisa_que_o_aluno_ficou_sem_foto."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [{"ra": "2024001", "nome": "Ana Souza", "turma": "3A"}],
    })

    assert resposta["gravados"][0]["sem_foto"] is True
    assert "foto" in resposta["aviso"].lower()


def test_turma_e_encontrada_sem_diferenciar_maiuscula(banco):
    """Antigo: test_turma_e_encontrada_sem_diferenciar_maiuscula."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [{"ra": "2024001", "nome": "Ana Souza", "turma": "3a"}],
    })

    assert resposta["ok"] is True
    assert consulta._listar_alunos({"turma": "3A"})["alunos"] == [
        {"ra": "2024001", "nome": "Ana Souza"}
    ]


def test_cadastrar_o_mesmo_ra_duas_vezes_nao_duplica(banco):
    """Antigo: test_cadastrar_o_mesmo_ra_duas_vezes_nao_duplica."""
    turmas.cadastrar_turma("3A", "sala-01")
    dados = {"ra": "2024001", "nome": "Ana Souza", "turma": "3A"}
    aluno._cadastrar_alunos({"confirmado": True, "alunos": [dados]})

    aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [{**dados, "nome": "Ana Souza Lima"}],
    })

    alunos_da_turma = consulta._listar_alunos({"turma": "3A"})["alunos"]
    assert alunos_da_turma == [{"ra": "2024001", "nome": "Ana Souza Lima"}]


def test_campos_em_branco_contam_como_faltando(banco):
    """Antigo: test_campos_em_branco_contam_como_faltando."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [{"ra": "   ", "nome": "", "turma": "3A"}],
    })

    assert resposta["ok"] is False
    assert "ra" in resposta["erro"]


def test_espacos_em_volta_do_dado_sao_removidos(banco):
    """Antigo: test_espacos_em_volta_do_dado_sao_removidos."""
    turmas.cadastrar_turma("3A", "sala-01")

    aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [{"ra": " 2024001 ", "nome": " Ana Souza ", "turma": " 3A "}],
    })

    assert consulta._listar_alunos({"turma": "3A"})["alunos"] == [
        {"ra": "2024001", "nome": "Ana Souza"}
    ]


def _foto_falsa(nome="ana.jpg"):
    """Anexo no formato que a API monta: {nome, tipo_mime, dados}."""
    return {"nome": nome, "tipo_mime": "image/jpeg", "dados": b"bytes-da-foto"}


def test_sem_foto_continua_funcionando(banco):
    """Antigo: test_cadastro_sem_foto_continua_funcionando."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos({
        "confirmado": True,
        "alunos": [{"ra": "2024001", "nome": "Ana Souza", "turma": "3A"}],
    })

    assert resposta["ok"] is True
    assert resposta["gravados"][0]["sem_foto"] is True


def test_foto_citada_que_nao_foi_anexada_recusa(banco):
    """Antigo: test_foto_citada_que_nao_foi_anexada_recusa.

    Com DUAS fotos anexadas o nome volta a ser obrigatorio — ver
    test_foto_inexistente_recusa_quando_ha_MAIS_DE_UMA_anexada.
    """
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos(
        {
            "confirmado": True,
            "alunos": [{
                "ra": "2024001", "nome": "Ana Souza", "turma": "3A",
                "foto": "inexistente.jpg",
            }],
        },
        anexos=[_foto_falsa("ana.jpg"), _foto_falsa("bruno.jpg")],
    )

    assert resposta["ok"] is False
    assert "inexistente.jpg" in resposta["erro"]
    assert consulta._listar_alunos({"turma": "3A"})["alunos"] == []


def test_foto_sem_rosto_recusa_e_nao_grava_o_aluno(banco):
    """Antigo: test_foto_sem_rosto_recusa_e_nao_grava_o_aluno.

    No lote, uma foto ilegivel vai para "falharam" (nao derruba a lista) — mas
    a trava central e' a mesma do singular: o aluno NAO fica gravado sem foto
    em silencio.
    """
    turmas.cadastrar_turma("3A", "sala-01")

    def _explodir(_dados):
        raise ValueError("nao foi possivel ler a imagem enviada.")

    resposta = aluno._cadastrar_alunos(
        {
            "confirmado": True,
            "alunos": [{
                "ra": "2024001", "nome": "Ana Souza", "turma": "3A", "foto": "ana.jpg",
            }],
        },
        anexos=[_foto_falsa("ana.jpg")],
        gerar_embedding=_explodir,
    )

    assert resposta["gravados"] == []
    assert resposta["falharam"][0]["ra"] == "2024001"
    motivo = resposta["falharam"][0]["motivo"].lower()
    assert "rosto" in motivo or "imagem" in motivo
    assert consulta._listar_alunos({"turma": "3A"})["alunos"] == []


def test_foto_valida_grava_embedding_e_miniatura(banco):
    """Antigo: test_foto_valida_grava_embedding_e_miniatura."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos(
        {
            "confirmado": True,
            "alunos": [{
                "ra": "2024001", "nome": "Ana Souza", "turma": "3A", "foto": "ana.jpg",
            }],
        },
        anexos=[_foto_falsa("ana.jpg")],
        gerar_embedding=lambda dados: b"embedding-falso",
        gerar_thumb=lambda dados: b"thumb-falsa",
    )

    assert resposta["ok"] is True
    assert resposta["gravados"][0]["sem_foto"] is False
    with _banco.get_connection() as conn:
        face = conn.execute(
            "SELECT aluno_ra FROM faces_cadastradas WHERE aluno_ra = ?", ("2024001",)
        ).fetchone()
        thumb = conn.execute(
            "SELECT foto_thumb FROM alunos WHERE ra = ?", ("2024001",)
        ).fetchone()
    assert face is not None
    assert thumb["foto_thumb"] == b"thumb-falsa"


def test_nome_do_arquivo_e_comparado_sem_diferenciar_maiuscula(banco):
    """Antigo: test_nome_do_arquivo_e_comparado_sem_diferenciar_maiuscula."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos(
        {
            "confirmado": True,
            "alunos": [{
                "ra": "2024001", "nome": "Ana Souza", "turma": "3A", "foto": "ANA.JPG",
            }],
        },
        anexos=[_foto_falsa("ana.jpg")],
        gerar_embedding=lambda dados: b"embedding-falso",
        gerar_thumb=lambda dados: b"thumb-falsa",
    )

    assert resposta["ok"] is True


def test_proposta_com_foto_mostra_qual_arquivo_sera_usado(banco):
    """Antigo: test_proposta_com_foto_mostra_qual_arquivo_sera_usado."""
    turmas.cadastrar_turma("3A", "sala-01")

    resposta = aluno._cadastrar_alunos(
        {"alunos": [{
            "ra": "2024001", "nome": "Ana Souza", "turma": "3A", "foto": "ana.jpg",
        }]},
        anexos=[_foto_falsa("ana.jpg")],
    )

    assert resposta["precisa_confirmacao"] is True
    assert resposta["proposta"][0]["foto"] == "ana.jpg"


# --- Editar aluno (Task 5) -----------------------------------------------------
# O RA e' a chave do aluno em chamada/presenca/historico: estes testes provam
# que editar_aluno nunca o troca, mesmo confirmado, e que campo omitido
# significa "manter", nunca "apagar".

def test_editar_recusa_troca_de_ra_mesmo_confirmado(banco):
    """O RA amarra a presenca ja' gravada. Trocar por voz desamarraria o historico."""
    turma_id = turmas.cadastrar_turma("3A", "sala-01")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_id)

    resposta = aluno._editar_aluno(
        {"confirmado": True, "ra": "10234", "ra_novo": "99999"}
    )

    assert resposta["ok"] is False
    assert "RA" in resposta["erro"]
    assert consulta._buscar_aluno({"termo": "10234"})["alunos"][0]["nome"] == "Ana Souza"


def test_editar_sem_confirmacao_nao_grava(banco):
    turma_id = turmas.cadastrar_turma("3A", "sala-01")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_id)

    resposta = aluno._editar_aluno({"ra": "10234", "nome": "Ana Soares"})

    assert resposta["precisa_confirmacao"] is True
    assert consulta._buscar_aluno({"termo": "10234"})["alunos"][0]["nome"] == "Ana Souza"


def test_resumo_mostra_o_valor_antigo_e_o_novo(banco):
    turma_id = turmas.cadastrar_turma("3A", "sala-01")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_id)

    resposta = aluno._editar_aluno({"ra": "10234", "nome": "Ana Soares"})

    assert "Ana Souza" in resposta["resumo"]
    assert "Ana Soares" in resposta["resumo"]


def test_editar_so_o_nome_mantem_a_turma(banco):
    """Campo omitido significa "nao mexer", nunca "apagar"."""
    turma_a = turmas.cadastrar_turma("3A", "sala-01")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_a)

    aluno._editar_aluno({"confirmado": True, "ra": "10234", "nome": "Ana Soares"})

    achado = consulta._buscar_aluno({"termo": "10234"})["alunos"][0]
    assert achado["nome"] == "Ana Soares"
    assert achado["turma"] == "3A"


def test_mudar_de_turma(banco):
    turma_a = turmas.cadastrar_turma("3A", "sala-01")
    turmas.cadastrar_turma("3B", "sala-02")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_a)

    resposta = aluno._editar_aluno({"confirmado": True, "ra": "10234", "turma": "3B"})

    assert resposta["ok"] is True
    assert consulta._buscar_aluno({"termo": "10234"})["alunos"][0]["turma"] == "3B"


def test_mudar_de_turma_com_nome_parcial_mostra_o_canonico_no_resumo(banco):
    """Mesmo furo do IMPORTANT 2, agora em _editar_aluno: turma="8A" digitado,
    "Turma 8A" cadastrada — a tabela DE/PARA que o professor confirma tem que
    mostrar "Turma 8A" na coluna PARA, nao "8A"."""
    turma_a = turmas.cadastrar_turma("3A", "sala-01")
    turmas.cadastrar_turma("Turma 8A", "sala-02")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_a)

    resposta = aluno._editar_aluno({"ra": "10234", "turma": "8A"})

    assert "Turma 8A" in resposta["resumo"]
    mudanca_turma = next(m for m in resposta["proposta"]["mudancas"] if m[0] == "turma")
    assert mudanca_turma[2] == "Turma 8A"


def test_trocar_a_foto_nomeia_o_arquivo_na_proposta(banco):
    turma_id = turmas.cadastrar_turma("3A", "sala-01")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_id)

    resposta = aluno._editar_aluno(
        {"ra": "10234", "foto": "nova.jpg"},
        anexos=[{"nome": "nova.jpg", "dados": b"boa"}],
    )

    assert "nova.jpg" in resposta["resumo"]


def test_trocar_a_foto_grava_o_embedding_novo(banco):
    turma_id = turmas.cadastrar_turma("3A", "sala-01")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_id)

    resposta = aluno._editar_aluno(
        {"confirmado": True, "ra": "10234", "foto": "nova.jpg"},
        anexos=[{"nome": "nova.jpg", "dados": b"boa"}],
        gerar_embedding=lambda dados: b"embedding-novo",
        gerar_thumb=lambda dados: b"thumb-novo",
    )

    assert resposta["ok"] is True
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT embedding FROM faces_cadastradas WHERE aluno_ra = ?", ("10234",)
        ).fetchone()
    assert linha["embedding"] == b"embedding-novo"


def test_editar_aluno_inexistente_recusa(banco):
    resposta = aluno._editar_aluno({"confirmado": True, "ra": "00000", "nome": "X"})

    assert resposta["ok"] is False
    assert "00000" in resposta["erro"]


def test_editar_sem_nenhum_campo_recusa(banco):
    """Sem campo a mudar nao ha' o que confirmar — evita um "pode" vazio."""
    turma_id = turmas.cadastrar_turma("3A", "sala-01")
    alunos.cadastrar_aluno_por_id("10234", "Ana Souza", turma_id)

    resposta = aluno._editar_aluno({"ra": "10234"})

    assert resposta["ok"] is False
