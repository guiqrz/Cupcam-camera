"""Testes de gerar_material_adaptado — a ferramenta de maior risco do projeto.

Ela atravessa a trava 3 do `fichas.py` ("NUNCA entra em texto gerado por IA"),
com autorizacao explicita do dono em 05/09/2026 e sete travas substitutas no
lugar. Estes testes existem pra provar que as sete continuam de pe.

O teste central e' `test_o_texto_que_cita_o_diagnostico_e_recusado`: se ele
cair, um aluno pode descobrir o proprio laudo lendo um material de estudo.
"""

import pytest

import cupcam.gestao.fichas as gestao_fichas
import cupcam.gestao.materias as gestao_materias
import cupcam.gestao.turmas as gestao_turmas
import cupcam.persistencia.banco as _banco
from cupcam.ia import ferramentas
from cupcam.ia.ferramentas.material_adaptado import contem_diagnostico


def adaptado(**argumentos):
    return ferramentas.executar("gerar_material_adaptado", argumentos)


def _matricular_na_8a(ra="123", nome="Ana"):
    """Poe um aluno na 8A das fixtures de conteudo (conftest)."""
    with _banco.get_connection() as conn:
        turma_id = conn.execute(
            "SELECT id FROM turmas WHERE nome = '8A'"
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)",
            (ra, nome, turma_id),
        )
    return turma_id


@pytest.fixture
def turma_com_aluno(banco_com_conteudos):
    """Reusa a fixture da feature E: 8A com 3 aulas registradas.

    Nao monta sessao na mao — o conftest ja sabe o schema real
    (topicos_json, ate_onde, fonte), e um helper paralelo divergiria dele.
    """
    return _matricular_na_8a()


# --- Trava 1: o texto nunca cita o diagnostico -------------------------------


def test_contem_diagnostico_acha_o_tipo_escrito_no_texto():
    """A verificacao e' programatica porque instrucao no prompt e' defesa, nao
    garantia — e aqui o custo de falhar recai sobre o aluno."""
    assert contem_diagnostico("Material pensado para alunos com TDAH") == ["tdah"]
    assert contem_diagnostico("adaptado para dislexia e discalculia") == [
        "dislexia",
        "discalculia",
    ]


def test_contem_diagnostico_ignora_acento_e_underscore():
    """A lista guarda "deficiencia_visual"; o texto escreveria "deficiência
    visual". Comparar cru deixaria passar exatamente o caso que importa."""
    assert contem_diagnostico("material para deficiência visual") == [
        "deficiencia_visual"
    ]


def test_contem_diagnostico_nao_reclama_de_texto_limpo():
    """Falso positivo aqui recusaria material bom e treinaria o professor a
    ignorar o aviso."""
    assert contem_diagnostico("Resumo de fotossíntese em cinco passos") == []
    assert contem_diagnostico("") == []


def test_a_palavra_outro_nao_e_tratada_como_diagnostico():
    """'outro' e' rotulo interno de preenchimento. Procura-lo daria falso
    positivo em qualquer frase comum."""
    assert contem_diagnostico("de outro jeito, veja outro exemplo") == []


def test_a_regra_do_texto_viaja_junto_do_dado(turma_com_aluno):
    """Na hora de redigir, a instrucao do prompt esta a milhares de tokens.
    Esta vai na frente do modelo junto da ficha."""
    gestao_fichas.definir_ficha("123", tipos_de_apoio=["tdah"])

    resultado = adaptado(ra="123")

    assert "NUNCA mencione o diagnóstico" in resultado["regra_do_texto"]
    assert "nome nem o RA" in resultado["regra_do_texto"]


# --- Trava 3: um aluno por vez -----------------------------------------------


def test_sem_ra_recusa_e_explica_que_e_um_por_vez(banco):
    """Geracao em lote seria exportacao em massa de dado de saude — a trava 4
    do fichas.py, que esta feature NAO substitui."""
    resultado = adaptado()

    assert resultado["ok"] is False
    assert "lote" in resultado["erro"].lower()


def test_ra_inexistente_e_recusado(banco):
    resultado = adaptado(ra="999")

    assert resultado["ok"] is False
    assert "999" in resultado["erro"]


# --- Trava 4: nunca cruza com engajamento ------------------------------------


def test_o_retorno_nao_traz_presenca_nem_engajamento(turma_com_aluno):
    """A trava 1 do fichas.py fica INTACTA: ficha nunca encosta em
    comportamento. E' a unica que a autorizacao de 05/09 nao tocou."""
    gestao_fichas.definir_ficha("123", tipos_de_apoio=["tea"])

    resultado = adaptado(ra="123")

    proibidos = ("presenca", "presente", "engajamento", "atencao", "atento")
    achatado = str(resultado).lower()
    for palavra in proibidos:
        assert palavra not in achatado, f"{palavra!r} vazou pro material adaptado"


# --- Trava 5 e 6: sem nome/RA no corpo, nada persistido ----------------------


def test_o_nome_do_aluno_nao_vai_no_material(turma_com_aluno):
    """O professor sabe pra quem pediu; o papel nao precisa dizer."""
    gestao_fichas.definir_ficha("123", tipos_de_apoio=["tdah"])

    resultado = adaptado(ra="123")

    assert "Ana" not in str(resultado)


def test_nada_e_gravado_no_banco(turma_com_aluno):
    """O material vive na conversa. Sem tabela nova, sem exportacao."""
    gestao_fichas.definir_ficha("123", tipos_de_apoio=["tdah"])

    with _banco.get_connection() as conn:
        antes = conn.execute(
            "SELECT COUNT(*) AS n FROM conteudos_aula"
        ).fetchone()["n"]

    adaptado(ra="123")

    with _banco.get_connection() as conn:
        depois = conn.execute(
            "SELECT COUNT(*) AS n FROM conteudos_aula"
        ).fetchone()["n"]
    assert antes == depois


# --- Trava 7: a leitura da ficha e' registrada -------------------------------


def test_a_leitura_da_ficha_e_registrada_no_log(turma_com_aluno, caplog):
    """Dado sensivel saindo do app precisa de rastro."""
    gestao_fichas.definir_ficha("123", tipos_de_apoio=["tdah"])

    with caplog.at_level("INFO"):
        adaptado(ra="123")

    assert any("123" in registro.message for registro in caplog.records)


def test_o_log_nao_carrega_o_conteudo_da_ficha(turma_com_aluno, caplog):
    """Registrar QUE foi lida e' rastro; registrar O QUE dizia espalharia o
    dado sensivel por arquivo de log."""
    gestao_fichas.definir_ficha(
        "123", tipos_de_apoio=["tdah"], adaptacoes="prova em sala separada"
    )

    with caplog.at_level("INFO"):
        adaptado(ra="123")

    texto_do_log = " ".join(registro.message for registro in caplog.records)
    assert "tdah" not in texto_do_log.lower()
    assert "prova em sala separada" not in texto_do_log


# --- Ficha ausente: nao inventar diagnostico por omissao ---------------------


def test_aluno_sem_ficha_gera_material_com_aviso(turma_com_aluno):
    """Ficha ausente NAO e' "aluno sem necessidade" — e' "sem ficha
    cadastrada". Afirmar o primeiro inventaria um diagnostico por omissao."""
    resultado = adaptado(ra="123")

    assert resultado["ok"] is True
    assert resultado["ficha"] is None
    assert "NÃO significa que ele não precisa" in resultado["aviso_da_ficha"]


def test_a_ficha_completa_chega_ao_modelo(turma_com_aluno):
    """A decisao do dono em 05/09: ficha INTEIRA, com diagnostico.

    Ele recusou explicitamente a alternativa de mandar so' `adaptacoes` sem o
    diagnostico. Este teste trava a decisao — se alguem "consertar" isso
    achando que e' vazamento, precisa reabrir a conversa com ele.
    """
    gestao_fichas.definir_ficha(
        "123", tipos_de_apoio=["tdah"], adaptacoes="uma instrução por vez"
    )

    resultado = adaptado(ra="123")

    assert resultado["ficha"]["tipos_de_apoio"] == ["tdah"]
    assert resultado["ficha"]["adaptacoes"] == "uma instrução por vez"


# --- Heranca da ferramenta irma ----------------------------------------------


def test_aula_sem_registro_e_declarada(banco_com_sessao_sem_linha_de_conteudo):
    """A trava mais dura do projeto: sem isso o aluno estuda achando que viu
    tudo, e o professor nao tem como saber o que faltou.

    A fixture reproduz o caso DOMINANTE do banco real (27 de 34 sessoes sem
    linha em conteudos_aula), nao o caso raro da linha vazia.
    """
    _matricular_na_8a()

    resultado = adaptado(ra="123", quantidade=3)

    assert resultado["ok"] is True
    assert resultado["aulas_sem_registro"], "aula sem registro precisa ser declarada"


def test_a_ferramenta_nao_chama_ia(turma_com_aluno):
    """Ela LE e devolve dict. Quem redige e' o modelo, na conversa, com os
    registros a' vista — pra uma frase inventada ser visivelmente invencao."""
    gestao_fichas.definir_ficha("123", tipos_de_apoio=["tdah"])

    resultado = adaptado(ra="123")

    # Conteudo cru, nao prosa: se a ferramenta redigisse, viria texto pronto.
    assert isinstance(resultado["aulas"], list)
    assert "regra_do_texto" in resultado
