"""Testes da reparticao do tempo da aula (feature F1).

O que cada teste protege esta no nome e no docstring. Os dois mais importantes
sao o que exige a soma fechar em 100% (defeito real, visto contra o banco de
producao em 24/08/2026) e o que exige aula sem leitura util devolver
observado=False em vez de "100% conteudo".
"""

import json

import pytest

import cupcam.persistencia.banco as banco
from cupcam.analytics import tempo_aula


def _criar_turma(nome="32TB - Biologia", sala_id="sala_32A"):
    with banco.get_connection() as conn:
        return conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", (nome, sala_id)
        ).lastrowid


def _criar_sessao(turma_id, iniciada_em, encerrada_em):
    with banco.get_connection() as conn:
        return conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, iniciada_em, encerrada_em),
        ).lastrowid


def _gravar_leituras(sala_id, base_dia, do_minuto, ate_minuto, percentuais):
    """Uma leitura por segundo, como o agregador real grava.

    Os limiares da queda contam LEITURAS, nao minutos — por isso os testes
    gravam por segundo, igual a producao. Gravar por minuto faria a janela
    nunca atingir o minimo e o teste passaria provando outra coisa.
    """
    with banco.get_connection() as conn:
        for minuto in range(do_minuto, ate_minuto):
            for segundo in range(60):
                conn.execute(
                    """INSERT INTO engajamento
                       (sala_id, registrado_em, media_pessoas_por_frame, percentuais_json)
                       VALUES (?, ?, ?, ?)""",
                    (
                        sala_id,
                        f"{base_dia} 10:{minuto:02d}:{segundo:02d}",
                        3.0,
                        json.dumps(percentuais),
                    ),
                )


DIA = "2026-08-24"
ATENTA = {"atento": 0.9, "desatento": 0.1}
DISPERSA = {"atento": 0.2, "desatento": 0.8}


def test_sessao_inexistente_devolve_none(banco_temporario):
    assert tempo_aula.repartir_tempo_da_sessao(99999) is None


def test_aula_sem_leitura_nao_finge_que_foi_tudo_conteudo(banco_temporario):
    """Camera desligada ou sala vazia a aula toda: observado=False.

    Devolver "100% conteudo" aqui seria pior que devolver nada — o professor
    leria como elogio uma aula que o sistema simplesmente nao viu.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, f"{DIA} 10:00:00", f"{DIA} 10:50:00")

    resultado = tempo_aula.repartir_tempo_da_sessao(sessao_id)

    assert resultado["observado"] is False
    assert resultado["duracao_min"] == 50.0  # a duracao e' real mesmo assim
    assert resultado["faixas"][tempo_aula.FAIXA_CONTEUDO] == 0.0


def test_leitura_de_sala_vazia_nao_conta_como_desatencao(banco_temporario):
    """percentuais {} e' sala vazia, nao turma desatenta.

    O agregador grava {} quando nenhuma pose foi detectada na janela. Se essas
    leituras entrassem, uma sala que so' encheu no meio da aula apareceria como
    metade do tempo "em desordem".
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, f"{DIA} 10:00:00", f"{DIA} 10:20:00")
    _gravar_leituras("sala_32A", DIA, 0, 10, {})       # sala vazia
    _gravar_leituras("sala_32A", DIA, 10, 20, ATENTA)  # turma chegou

    resultado = tempo_aula.repartir_tempo_da_sessao(sessao_id)

    assert resultado["observado"] is True
    assert resultado["faixas"][tempo_aula.FAIXA_ORDEM] == 0.0


def test_aula_atenta_e_quase_toda_conteudo(banco_temporario):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, f"{DIA} 10:00:00", f"{DIA} 10:30:00")
    _gravar_leituras("sala_32A", DIA, 0, 30, ATENTA)

    resultado = tempo_aula.repartir_tempo_da_sessao(sessao_id)

    assert resultado["percentuais"][tempo_aula.FAIXA_CONTEUDO] == 100.0
    assert resultado["faixas"][tempo_aula.FAIXA_ORDEM] == 0.0


def test_dispersao_sustentada_vira_tempo_de_ordem(banco_temporario):
    """Dez minutos de turma dispersa saem da faixa de conteudo."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, f"{DIA} 10:00:00", f"{DIA} 10:30:00")
    _gravar_leituras("sala_32A", DIA, 0, 10, ATENTA)
    _gravar_leituras("sala_32A", DIA, 10, 20, DISPERSA)
    _gravar_leituras("sala_32A", DIA, 20, 30, ATENTA)

    resultado = tempo_aula.repartir_tempo_da_sessao(sessao_id)

    ordem = resultado["faixas"][tempo_aula.FAIXA_ORDEM]
    assert ordem > 0, "dispersao sustentada tem que aparecer como tempo de ordem"
    assert resultado["faixas"][tempo_aula.FAIXA_CONTEUDO] < resultado["duracao_min"]


def test_percentuais_sempre_fecham_em_cem(banco_temporario):
    """Defeito real, visto contra o banco de producao em 24/08/2026.

    A faixa de ordem conta minuto INTEIRO e a duracao e' fracionaria, entao
    dividir pela duracao crua dava 100,2% numa sessao e 102,8% em outra. Barra
    empilhada que soma 102% desenha errado, e numero que nao fecha faz o
    professor desconfiar do resto da tela.
    """
    turma_id = _criar_turma()
    # Duracao propositalmente quebrada (nao e' multiplo de minuto).
    sessao_id = _criar_sessao(turma_id, f"{DIA} 10:00:00", f"{DIA} 10:18:37")
    _gravar_leituras("sala_32A", DIA, 0, 8, DISPERSA)
    _gravar_leituras("sala_32A", DIA, 8, 18, ATENTA)

    resultado = tempo_aula.repartir_tempo_da_sessao(sessao_id)

    assert round(sum(resultado["percentuais"].values()), 1) == 100.0


def test_faixas_nunca_somam_mais_que_a_duracao(banco_temporario):
    """O mesmo minuto nao pode entrar em duas faixas."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, f"{DIA} 10:00:00", f"{DIA} 10:20:00")
    _gravar_leituras("sala_32A", DIA, 0, 20, DISPERSA)

    resultado = tempo_aula.repartir_tempo_da_sessao(sessao_id)

    assert sum(resultado["faixas"].values()) <= resultado["duracao_min"] + 0.1


def test_turma_sem_aula_observada_devolve_media_nula(banco_temporario):
    """Media None em vez de zero: nao ha diferenca entre "0% conteudo" e "nao
    sei" pra quem le um numero, e a primeira leitura seria injusta."""
    turma_id = _criar_turma()
    _criar_sessao(turma_id, f"{DIA} 10:00:00", f"{DIA} 10:50:00")

    resultado = tempo_aula.repartir_tempo_da_turma(turma_id)

    assert resultado["media"] is None


def test_turma_devolve_aulas_da_mais_antiga_pra_mais_nova(banco_temporario):
    """A tela desenha a linha do tempo da esquerda pra direita."""
    turma_id = _criar_turma()
    antiga = _criar_sessao(turma_id, "2026-08-01 10:00:00", "2026-08-01 10:30:00")
    nova = _criar_sessao(turma_id, "2026-08-20 10:00:00", "2026-08-20 10:30:00")

    resultado = tempo_aula.repartir_tempo_da_turma(turma_id)

    ids = [aula["sessao_id"] for aula in resultado["aulas"]]
    assert ids == [antiga, nova]


def test_aula_sem_leitura_entra_na_lista_em_vez_de_sumir(banco_temporario):
    """Esconder a aula nao observada faria a media parecer melhor do que foi."""
    turma_id = _criar_turma()
    _criar_sessao(turma_id, f"{DIA} 10:00:00", f"{DIA} 10:30:00")  # sem leitura
    com_dado = _criar_sessao(turma_id, f"{DIA} 14:00:00", f"{DIA} 14:30:00")
    _gravar_leituras("sala_32A", DIA, 0, 30, ATENTA)

    resultado = tempo_aula.repartir_tempo_da_turma(turma_id)

    assert len(resultado["aulas"]) == 2
    assert resultado["aulas_observadas"] == 1


def test_sessao_aberta_usa_o_agora_como_fim(banco_temporario):
    """Aula em andamento tem que repartir o que ja' aconteceu, nao quebrar."""
    turma_id = _criar_turma()
    with banco.get_connection() as conn:
        sessao_id = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em) VALUES (?, ?)",
            (turma_id, f"{DIA} 10:00:00"),
        ).lastrowid

    resultado = tempo_aula.repartir_tempo_da_sessao(sessao_id)

    assert resultado is not None
    assert resultado["sessao_id"] == sessao_id
