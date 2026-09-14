"""Testes de gerenciar_plano e gerenciar_lembretes (Cup AI, fatia 1).

A gestao (planos.py, lembretes.py) tem os proprios testes. Aqui se prova a
FRONTEIRA: o que sobrescreve pede confirmacao, o que e' reversivel nao, e o que
o professor le antes de decidir.
"""

import pytest

import cupcam.gestao.lembretes as gestao_lembretes
import cupcam.gestao.planos as gestao_planos
import cupcam.gestao.turmas as gestao_turmas
import cupcam.persistencia.banco as _banco
from cupcam.ia import ferramentas


def plano(**argumentos):
    return ferramentas.executar("gerenciar_plano", argumentos)


def lembretes(**argumentos):
    return ferramentas.executar("gerenciar_lembretes", argumentos)


@pytest.fixture
def aula(banco):
    """Uma aula de terca, pra escrever plano em cima."""
    turma_id = gestao_turmas.cadastrar_turma("9A", "sala_9A")
    with _banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) "
            "VALUES (?, 2, '08:00', '09:40')",
            (turma_id,),
        )
        return cursor.lastrowid


# --- Plano: escrever SOBRESCREVE, entao confirma -----------------------------


def test_escrever_plano_primeiro_propoe_e_nao_grava(aula):
    resultado = plano(
        acao="escrever", aula_id=aula, data="2026-09-08", plano="fotossíntese"
    )

    assert resultado["ok"] is False
    assert resultado["precisa_confirmacao"] is True
    assert gestao_planos.buscar_plano(aula, data="2026-09-08") == ""


def test_escrever_plano_confirmado_grava(aula):
    plano(
        acao="escrever",
        aula_id=aula,
        data="2026-09-08",
        plano="fotossíntese",
        confirmado=True,
    )

    assert gestao_planos.buscar_plano(aula, data="2026-09-08") == "fotossíntese"


def test_a_proposta_avisa_que_vai_substituir_um_plano_existente(aula):
    """O texto anterior nao existe em lugar nenhum depois da gravacao.

    Sem este aviso o professor confirmaria sem saber que esta apagando o que
    escreveu no domingo.
    """
    gestao_planos.definir_plano(aula, "plano antigo", data="2026-09-08")

    resultado = plano(
        acao="escrever", aula_id=aula, data="2026-09-08", plano="plano novo"
    )

    assert "SUBSTITUÍDO" in resultado["resumo"]
    assert "plano antigo" in resultado["resumo"]
    assert "plano novo" in resultado["resumo"]


def test_a_proposta_de_encontro_vazio_nao_inventa_aviso_de_substituicao(aula):
    """Encontro sem plano e' o caso NORMAL — a maior parte nunca recebe plano.

    Avisar de substituicao ali seria mentira, e assustaria a' toa.
    """
    resultado = plano(
        acao="escrever", aula_id=aula, data="2026-09-08", plano="fotossíntese"
    )

    assert "SUBSTITUÍDO" not in resultado["resumo"]
    assert "(vazio)" in resultado["resumo"]


def test_a_proposta_diz_a_data_em_que_vai_gravar(aula):
    """A grade se repete toda semana; o plano nao.

    Gravar na data errada poe o material numa terca que nao e' a que ele quis.
    """
    resultado = plano(
        acao="escrever", aula_id=aula, data="2026-09-08", plano="fotossíntese"
    )

    assert "2026-09-08" in resultado["resumo"]


def test_sem_data_a_proposta_diz_que_cai_na_proxima_ocorrencia(aula):
    """O professor precisa saber que nao escolheu dia nenhum."""
    resultado = plano(acao="escrever", aula_id=aula, plano="fotossíntese")

    assert "próxima ocorrência" in resultado["resumo"]


def test_ver_plano_nao_pede_confirmacao(aula):
    gestao_planos.definir_plano(aula, "fotossíntese", data="2026-09-08")

    resultado = plano(acao="ver", aula_id=aula, data="2026-09-08")

    assert resultado["ok"] is True
    assert resultado["plano"] == "fotossíntese"
    assert resultado["tem_plano"] is True


def test_ver_plano_de_encontro_vazio_nao_e_erro(aula):
    resultado = plano(acao="ver", aula_id=aula, data="2026-09-08")

    assert resultado["ok"] is True
    assert resultado["plano"] == ""
    assert resultado["tem_plano"] is False


def test_plano_de_aula_inexistente_avisa(banco):
    resultado = plano(acao="ver", aula_id=9999)

    assert resultado["ok"] is False
    assert "9999" in resultado["erro"]


def test_escrever_plano_vazio_e_recusado(aula):
    """Apagar plano por omissao seria destruicao silenciosa."""
    resultado = plano(acao="escrever", aula_id=aula, plano="")

    assert resultado["ok"] is False


def test_plano_sem_aula_id_pergunta_qual(banco):
    resultado = plano(acao="escrever", plano="fotossíntese")

    assert resultado["ok"] is False
    assert "aula_id" in resultado["erro"]


# --- Lembretes: criar e concluir vao direto, apagar confirma -----------------


def test_criar_lembrete_vai_direto(banco):
    """Lembrete e' curto e criado aos montes — confirmar cada um vira ruido."""
    resultado = lembretes(acao="criar", texto="levar os cadernos")

    assert resultado["ok"] is True
    assert [item["texto"] for item in gestao_lembretes.listar()] == [
        "levar os cadernos"
    ]


def test_criar_lembrete_vazio_e_recusado(banco):
    resultado = lembretes(acao="criar", texto="   ")

    assert resultado["ok"] is False
    assert gestao_lembretes.listar() == []


def test_concluir_vai_direto_porque_da_pra_desmarcar(banco):
    lembrete_id = gestao_lembretes.criar("levar os cadernos")

    resultado = lembretes(acao="concluir", lembrete_id=lembrete_id)

    assert resultado["ok"] is True
    assert gestao_lembretes.listar()[0]["feito"] is True


def test_concluir_com_feito_false_reabre(banco):
    lembrete_id = gestao_lembretes.criar("levar os cadernos")
    gestao_lembretes.atualizar(lembrete_id, feito=True)

    resultado = lembretes(acao="concluir", lembrete_id=lembrete_id, feito=False)

    assert resultado["ok"] is True
    assert gestao_lembretes.listar()[0]["feito"] is False


def test_concluir_lembrete_inexistente_avisa_sem_estourar(banco):
    """`atualizar` LEVANTA quando o id nao existe — a ferramenta traduz isso
    num erro que o modelo sabe explicar, em vez de derrubar a conversa."""
    resultado = lembretes(acao="concluir", lembrete_id=9999)

    assert resultado["ok"] is False


def test_apagar_lembrete_primeiro_propoe(banco):
    lembrete_id = gestao_lembretes.criar("levar os cadernos")

    resultado = lembretes(acao="apagar", lembrete_id=lembrete_id)

    assert resultado["precisa_confirmacao"] is True
    assert "levar os cadernos" in resultado["resumo"]
    assert len(gestao_lembretes.listar()) == 1


def test_a_proposta_de_apagar_sugere_concluir(banco):
    """Quando ele so' quer tirar da lista, concluir mantem o registro."""
    lembrete_id = gestao_lembretes.criar("levar os cadernos")

    resultado = lembretes(acao="apagar", lembrete_id=lembrete_id)

    assert "feito" in resultado["resumo"].lower()


def test_apagar_confirmado_apaga(banco):
    lembrete_id = gestao_lembretes.criar("levar os cadernos")

    resultado = lembretes(acao="apagar", lembrete_id=lembrete_id, confirmado=True)

    assert resultado["ok"] is True
    assert gestao_lembretes.listar() == []


def test_listar_esconde_os_feitos_por_padrao(banco):
    """A pergunta e' "o que falta?" — o que ele ja resolveu enterra o resto."""
    gestao_lembretes.criar("pendente")
    feito_id = gestao_lembretes.criar("já feito")
    gestao_lembretes.atualizar(feito_id, feito=True)

    resultado = lembretes(acao="listar")

    assert [item["texto"] for item in resultado["lembretes"]] == ["pendente"]


def test_listar_com_incluir_feitos_traz_tudo(banco):
    gestao_lembretes.criar("pendente")
    feito_id = gestao_lembretes.criar("já feito")
    gestao_lembretes.atualizar(feito_id, feito=True)

    resultado = lembretes(acao="listar", incluir_feitos=True)

    assert resultado["quantidade"] == 2


def test_acao_desconhecida_lista_as_validas(banco):
    resultado = lembretes(acao="deletar")

    assert resultado["ok"] is False
    for acao in ("listar", "criar", "concluir", "apagar"):
        assert acao in resultado["erro"]
