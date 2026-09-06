"""Testes da ferramenta gerenciar_agenda (Cup AI, fatia 1).

A camada de negocio (cupcam/gestao/agenda.py) ja tem os proprios testes. Aqui
o que se prova e' a FRONTEIRA: qual acao pede confirmacao, o que o professor le
antes de confirmar, e o que acontece quando o modelo manda argumento faltando
ou inventado.
"""

import pytest

import cupcam.gestao.agenda as gestao_agenda
import cupcam.gestao.turmas as gestao_turmas
from cupcam.ia import ferramentas


def executar(**argumentos):
    """Passa pelo executor de verdade, nao pela funcao direto.

    E' o executor que aplica a trava central de confirmacao, entao testar por
    fora dele provaria menos do que parece.
    """
    return ferramentas.executar("gerenciar_agenda", argumentos)


@pytest.fixture
def turma(banco):
    return gestao_turmas.cadastrar_turma("9A", "sala_9A")


# --- Criar: vai direto, porque desfazer e' um apagar -------------------------


def test_criar_grava_sem_pedir_confirmacao(banco):
    resultado = executar(
        acao="criar", data="2026-09-20", tipo="prova", titulo="Prova de biologia"
    )

    assert resultado["ok"] is True
    eventos = gestao_agenda.listar_eventos("2026-09-01", "2026-09-30")
    assert [evento["titulo"] for evento in eventos] == ["Prova de biologia"]


def test_criar_sem_turma_e_evento_pessoal(banco):
    """Reuniao, medico, formacao. A agenda aceita isso de proposito."""
    executar(acao="criar", data="2026-09-20", tipo="nota", titulo="Reunião")

    evento = gestao_agenda.listar_eventos("2026-09-20", "2026-09-20")[0]
    assert evento["turma_id"] is None


def test_criar_com_turma_amarra_o_evento_nela(turma):
    executar(
        acao="criar",
        data="2026-09-20",
        tipo="prova",
        titulo="Prova",
        turma="9A",
    )

    evento = gestao_agenda.listar_eventos("2026-09-20", "2026-09-20")[0]
    assert evento["turma_id"] == turma


def test_data_invalida_devolve_a_mensagem_da_gestao(banco):
    """A mensagem especifica e' o que diz ao professor o que corrigir — um erro
    generico o deixaria sem saber se o problema foi a data ou o tipo."""
    resultado = executar(
        acao="criar", data="20 de setembro", tipo="prova", titulo="Prova"
    )

    assert resultado["ok"] is False
    assert "data" in resultado["erro"].lower()


def test_cancelada_sem_aula_e_recusada(turma):
    """'cancelada' risca uma aula da grade: sem saber QUAL, o evento nao existe."""
    resultado = executar(
        acao="criar", data="2026-09-20", tipo="cancelada", titulo="Feriado", turma="9A"
    )

    assert resultado["ok"] is False


# --- Apagar: confirmacao, porque leva os anexos junto ------------------------


def test_apagar_primeiro_propoe_e_nao_apaga_nada(banco):
    evento_id = gestao_agenda.criar_evento("2026-09-20", "prova", "Prova")

    resultado = executar(acao="apagar", evento_id=evento_id)

    assert resultado["ok"] is False
    assert resultado["precisa_confirmacao"] is True
    assert "Prova" in resultado["resumo"]
    assert gestao_agenda.buscar_evento(evento_id) is not None


def test_apagar_confirmado_apaga(banco):
    evento_id = gestao_agenda.criar_evento("2026-09-20", "prova", "Prova")

    resultado = executar(acao="apagar", evento_id=evento_id, confirmado=True)

    assert resultado["ok"] is True
    assert gestao_agenda.buscar_evento(evento_id) is None


def test_a_proposta_de_apagar_avisa_dos_anexos(banco):
    """O evento o professor remarca de cabeca; o arquivo anexado nao volta.

    Sem este aviso ele confirmaria sem saber que esta apagando o material.
    """
    evento_id = gestao_agenda.criar_evento("2026-09-20", "prova", "Prova")
    gestao_agenda.anexar_link(evento_id, "https://exemplo.com/prova.pdf")

    resultado = executar(acao="apagar", evento_id=evento_id)

    assert "1 anexo(s)" in resultado["resumo"]
    assert "não há como recuperá-los" in resultado["resumo"]


def test_apagar_evento_que_nao_existe_avisa(banco):
    resultado = executar(acao="apagar", evento_id=9999, confirmado=True)

    assert resultado["ok"] is False
    assert "9999" in resultado["erro"]


def test_apagar_sem_id_pergunta_qual(banco):
    resultado = executar(acao="apagar")

    assert resultado["ok"] is False
    assert "evento_id" in resultado["erro"]


# --- Editar: confirmacao, porque e' substituicao TOTAL -----------------------


def test_editar_mostra_o_antes_e_o_depois(banco):
    """`editar_evento` limpa o campo omitido. Sem ver os dois lados, o professor
    confirmaria sem notar o que vai sumir."""
    evento_id = gestao_agenda.criar_evento(
        "2026-09-20", "prova", "Prova de biologia", descricao="cap. 4 e 5"
    )

    resultado = executar(acao="editar", evento_id=evento_id, data="2026-09-27")

    assert resultado["precisa_confirmacao"] is True
    assert "ANTES" in resultado["resumo"] and "DEPOIS" in resultado["resumo"]
    assert "2026-09-20" in resultado["resumo"]
    assert "2026-09-27" in resultado["resumo"]


def test_editar_preserva_o_que_nao_foi_informado(banco):
    """A ferramenta preenche os campos omitidos com o valor ATUAL.

    Repassar None faria a substituicao total da gestao apagar titulo e
    descricao de um pedido que so' queria mudar a data.
    """
    evento_id = gestao_agenda.criar_evento(
        "2026-09-20", "prova", "Prova de biologia", descricao="cap. 4 e 5"
    )

    executar(acao="editar", evento_id=evento_id, data="2026-09-27", confirmado=True)

    evento = gestao_agenda.buscar_evento(evento_id)
    assert evento["data"] == "2026-09-27"
    assert evento["titulo"] == "Prova de biologia"
    assert evento["descricao"] == "cap. 4 e 5"


def test_editar_evento_inexistente_avisa_antes_de_propor(banco):
    resultado = executar(acao="editar", evento_id=9999, data="2026-09-27")

    assert resultado["ok"] is False
    assert "9999" in resultado["erro"]


# --- Listar: leitura pura ----------------------------------------------------


def test_listar_devolve_os_eventos_do_periodo(banco):
    gestao_agenda.criar_evento("2026-09-20", "prova", "Prova")
    gestao_agenda.criar_evento("2026-09-25", "nota", "Entrega")

    resultado = executar(acao="listar", inicio="2026-09-01", fim="2026-09-30")

    assert resultado["ok"] is True
    assert resultado["quantidade"] == 2


def test_listar_sem_periodo_usa_uma_janela_util(banco):
    """Sem periodo, cobre de um mes atras a tres a frente — a prova do fim do
    bimestre e' justamente o caso que motiva perguntar."""
    resultado = executar(acao="listar")

    assert resultado["ok"] is True
    assert resultado["inicio"] < resultado["fim"]


def test_listar_nao_exige_confirmacao(banco):
    """Pedir 'posso?' pra uma leitura ensina o professor a confirmar no
    automatico — e' assim que a confirmacao perde valor onde importa."""
    resultado = executar(acao="listar")

    assert "precisa_confirmacao" not in resultado


# --- Entrada torta do modelo -------------------------------------------------


def test_acao_desconhecida_lista_as_validas(banco):
    resultado = executar(acao="remarcar")

    assert resultado["ok"] is False
    for acao in ("listar", "criar", "editar", "apagar"):
        assert acao in resultado["erro"]


def test_sem_acao_nao_estoura(banco):
    resultado = executar(data="2026-09-20")

    assert resultado["ok"] is False


def test_turma_que_nao_existe_e_recusada_sem_criar_nada(banco):
    """Criar o evento numa turma errada seria pior que recusar: ele apareceria
    na agenda de outra turma sem ninguem entender por que."""
    resultado = executar(
        acao="criar",
        data="2026-09-20",
        tipo="prova",
        titulo="Prova",
        turma="turma que nao existe",
    )

    assert resultado["ok"] is False
    assert gestao_agenda.listar_eventos("2026-09-01", "2026-09-30") == []
