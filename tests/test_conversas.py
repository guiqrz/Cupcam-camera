"""Testes do CRUD de conversa do Cup AI."""

import pytest

from cupcam.ia import conversas
from cupcam.persistencia import banco


@pytest.fixture(autouse=True)
def _banco(banco_temporario):
    banco.inicializar_banco()


def test_titulo_vem_da_primeira_pergunta():
    titulo = conversas.titulo_da_pergunta("quais temas eu cobri hoje?")
    assert titulo == "quais temas eu cobri hoje?"


def test_titulo_longo_e_cortado():
    pergunta = "a" * 200
    titulo = conversas.titulo_da_pergunta(pergunta)
    assert len(titulo) <= conversas.TITULO_MAX_CARACTERES
    assert titulo.endswith("…")


def test_titulo_de_pergunta_vazia_tem_padrao():
    assert conversas.titulo_da_pergunta("   ") == "Nova conversa"


def test_criar_e_buscar_conversa():
    conversa_id = conversas.criar_conversa("resuma a aula")
    conversa = conversas.buscar_conversa(conversa_id)
    assert conversa["titulo"] == "resuma a aula"
    assert conversa["mensagens"] == []


def test_buscar_conversa_inexistente_devolve_none():
    assert conversas.buscar_conversa(9999) is None


def test_mensagens_voltam_em_ordem_cronologica():
    conversa_id = conversas.criar_conversa("oi")
    conversas.adicionar_mensagem(conversa_id, "professor", "primeira")
    conversas.adicionar_mensagem(conversa_id, "assistente", "segunda")
    conversas.adicionar_mensagem(conversa_id, "professor", "terceira")

    mensagens = conversas.buscar_conversa(conversa_id)["mensagens"]
    assert [m["texto"] for m in mensagens] == ["primeira", "segunda", "terceira"]
    assert [m["papel"] for m in mensagens] == ["professor", "assistente", "professor"]


def test_papel_invalido_e_recusado():
    conversa_id = conversas.criar_conversa("oi")
    with pytest.raises(ValueError):
        conversas.adicionar_mensagem(conversa_id, "sistema", "texto")


def test_historico_corta_na_janela():
    """Conversa longa nao manda tudo pro modelo — so' as ultimas mensagens."""
    conversa_id = conversas.criar_conversa("oi")
    for i in range(40):
        conversas.adicionar_mensagem(conversa_id, "professor", f"pergunta {i}")

    historico = conversas.historico_para_prompt(conversa_id)
    assert len(historico) == conversas.JANELA_MENSAGENS
    # Fica com as MAIS RECENTES, e em ordem cronologica.
    assert historico[-1]["texto"] == "pergunta 39"
    assert historico[0]["texto"] == "pergunta 20"


def test_historico_curto_volta_inteiro():
    conversa_id = conversas.criar_conversa("oi")
    conversas.adicionar_mensagem(conversa_id, "professor", "unica")
    assert len(conversas.historico_para_prompt(conversa_id)) == 1


def test_listar_traz_a_movimentada_recentemente_primeiro():
    """Mensagem nova traz a conversa pro topo da lista.

    O timestamp tem resolucao de 1 segundo, entao as duas conversas nascem
    empatadas em atualizada_em. Empurramos a PRIMEIRA pro futuro na marra em vez
    de dormir 1s no teste — o que importa e' provar que atualizada_em manda na
    ordenacao, nao esperar o relogio.
    """
    primeira = conversas.criar_conversa("primeira")
    segunda = conversas.criar_conversa("segunda")

    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE conversas SET atualizada_em = datetime('now', 'localtime', '+1 hour') "
            "WHERE id = ?",
            (primeira,),
        )

    ids = [c["id"] for c in conversas.listar_conversas()]
    assert ids == [primeira, segunda]


def test_desempate_por_id_quando_o_instante_e_o_mesmo():
    """Duas conversas no mesmo segundo: a mais nova ganha pelo id."""
    antiga = conversas.criar_conversa("antiga")
    nova = conversas.criar_conversa("nova")

    with banco.get_connection() as conn:
        conn.execute("UPDATE conversas SET atualizada_em = '2026-01-01 10:00:00'")

    ids = [c["id"] for c in conversas.listar_conversas()]
    assert ids == [nova, antiga]


def test_apagar_conversa_leva_as_mensagens():
    conversa_id = conversas.criar_conversa("oi")
    conversas.adicionar_mensagem(conversa_id, "professor", "texto")

    assert conversas.apagar_conversa(conversa_id) is True
    assert conversas.buscar_conversa(conversa_id) is None
    with banco.get_connection() as conn:
        sobraram = conn.execute(
            "SELECT COUNT(*) AS n FROM conversa_mensagens WHERE conversa_id = ?",
            (conversa_id,),
        ).fetchone()["n"]
    assert sobraram == 0


def test_apagar_conversa_inexistente_devolve_false():
    assert conversas.apagar_conversa(9999) is False


def test_mensagem_guarda_o_rotulo_do_anexo():
    """So' o ROTULO, nunca o arquivo.

    Sem isto o professor reabria a conversa e nao lembrava o que tinha mandado
    pro assistente — a pergunta ficava sem o contexto que a gerou.
    """
    conversa_id = conversas.criar_conversa("sobre a prova")
    conversas.adicionar_mensagem(
        conversa_id, "professor", "faz questoes", anexos=["prova.pdf", "Aula 31/07"]
    )

    conversa = conversas.buscar_conversa(conversa_id)

    assert conversa["mensagens"][0]["anexos"] == ["prova.pdf", "Aula 31/07"]


def test_mensagem_sem_anexo_devolve_lista_vazia():
    """Lista vazia, nao None: a tela itera sem precisar checar nulo."""
    conversa_id = conversas.criar_conversa("oi")
    conversas.adicionar_mensagem(conversa_id, "professor", "tudo bem?")

    conversa = conversas.buscar_conversa(conversa_id)

    assert conversa["mensagens"][0]["anexos"] == []


def test_rotulo_com_o_separador_no_nome_do_arquivo():
    """Nome de arquivo com ' | ' quebraria a divisao na leitura.

    Documenta o limite conhecido do formato: o separador e' simples de
    proposito, e um nome assim e' raro — mas o teste registra o comportamento
    em vez de deixar a surpresa pro professor.
    """
    conversa_id = conversas.criar_conversa("teste")
    conversas.adicionar_mensagem(
        conversa_id, "professor", "olha isso", anexos=["a | b.pdf"]
    )

    conversa = conversas.buscar_conversa(conversa_id)

    assert conversa["mensagens"][0]["anexos"] == ["a", "b.pdf"]
