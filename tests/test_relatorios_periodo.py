"""Testes do rascunho do conselho (F2) e do boletim pra familia (F3).

O `enviar` e' injetado em todos: rodam sem rede e sem chave real.

ATENCAO — duble NAO valida contrato de API. Estes dois modulos produzem os
artefatos que saem MAIS LONGE do app (documento oficial assinado pelo professor
e texto que vai pra casa das familias), entao precisam ser exercitados contra o
Gemini real antes de a feature ser dada por pronta. O projeto ja perdeu dias com
defeitos que so' apareceram contra a API real (03/08 e 04/08/2026).

O grupo de testes que mais importa aqui e' o de PRIVACIDADE: eles capturam o
prompt enviado e afirmam sobre o que NAO pode estar nele.
"""

import json

import pytest

import cupcam.persistencia.banco as banco
from cupcam.ia import relatorios_periodo


@pytest.fixture(autouse=True)
def chave_no_ambiente(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")


def _criar_turma(nome="32TB - Biologia", sala_id="sala_32A"):
    with banco.get_connection() as conn:
        return conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", (nome, sala_id)
        ).lastrowid


def _criar_sessao(turma_id, iniciada_em, topicos=None, resumo=None):
    """Sessao com ou sem conteudo registrado.

    Sem conteudo e' o caso DOMINANTE no banco real (22 de 28 no periodo lido em
    24/08/2026), entao os testes precisam exercitar os dois.
    """
    with banco.get_connection() as conn:
        sessao_id = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, iniciada_em, iniciada_em),
        ).lastrowid
        if topicos or resumo:
            conn.execute(
                """INSERT INTO conteudos_aula
                   (sessao_id, topicos_json, resumo, ate_onde, fonte, modelo, gerado_em)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    sessao_id,
                    json.dumps(topicos or []),
                    resumo or "",
                    "",
                    "transcricao",
                    "modelo-x",
                    iniciada_em,
                ),
            )
    return sessao_id


def _capturador(texto="Rascunho gerado."):
    """Dubl3 que guarda o prompt recebido, pra afirmar sobre ele depois."""
    capturado = {}

    def enviar(prompt, modelo, chave, arquivos=None):
        capturado["prompt"] = prompt
        capturado["modelo"] = modelo
        return texto

    return enviar, capturado


INICIO, FIM = "2026-08-01", "2026-08-31"


# --- Comportamento basico ----------------------------------------------------

def test_conselho_devolve_texto_e_o_resumo_do_material(banco_temporario):
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-08-05 10:00:00", ["mitose"], "Falou de mitose.")
    _criar_sessao(turma_id, "2026-08-12 10:00:00")  # sem conteudo

    enviar, _ = _capturador("A turma trabalhou divisão celular.")
    resultado = relatorios_periodo.gerar_rascunho_do_conselho(
        turma_id, INICIO, FIM, periodo="3º bimestre", enviar=enviar
    )

    assert resultado["texto"] == "A turma trabalhou divisão celular."
    assert resultado["aulas_no_periodo"] == 2
    assert resultado["aulas_com_conteudo"] == 1
    assert resultado["aulas_sem_conteudo"] == 1


def test_periodo_sem_aula_nao_chama_o_modelo(banco_temporario):
    """Pedir relatorio de bimestre a partir de zero registro e' o convite
    perfeito pra alucinacao — nem chamamos."""
    turma_id = _criar_turma()
    chamou = []

    with pytest.raises(relatorios_periodo.ErroDeRelatorio):
        relatorios_periodo.gerar_rascunho_do_conselho(
            turma_id, INICIO, FIM, enviar=lambda *a, **k: chamou.append(a)
        )

    assert chamou == []


def test_aula_fora_do_periodo_nao_entra(banco_temporario):
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-07-15 10:00:00", ["fora"], "Bimestre anterior.")
    _criar_sessao(turma_id, "2026-08-05 10:00:00", ["dentro"], "Este bimestre.")

    enviar, capturado = _capturador()
    resultado = relatorios_periodo.gerar_rascunho_do_conselho(
        turma_id, INICIO, FIM, enviar=enviar
    )

    assert resultado["aulas_no_periodo"] == 1
    assert "dentro" in capturado["prompt"]
    assert "fora" not in capturado["prompt"]


def test_aula_do_ultimo_dia_do_periodo_entra(banco_temporario):
    """O fim e' INCLUSIVO. `iniciada_em` carrega hora, entao `<= fim` deixaria
    de fora toda aula do proprio dia do fim."""
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-08-31 14:30:00", ["ultimo dia"], "Fechamento.")

    enviar, _ = _capturador()
    resultado = relatorios_periodo.gerar_rascunho_do_conselho(
        turma_id, INICIO, FIM, enviar=enviar
    )

    assert resultado["aulas_no_periodo"] == 1


def test_sem_chave_nao_chama_o_modelo(banco_temporario, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-08-05 10:00:00", ["x"], "y")
    chamou = []

    with pytest.raises(relatorios_periodo.ErroDeRelatorio):
        relatorios_periodo.gerar_rascunho_do_conselho(
            turma_id, INICIO, FIM, enviar=lambda *a, **k: chamou.append(a)
        )

    assert chamou == []


def test_falha_da_api_nao_vaza_o_erro_cru(banco_temporario):
    """Mesma regra de ia/chat.py: a mensagem chega ao navegador do professor, e
    o erro cru do SDK carrega o response_json do Google junto (A10:2025)."""
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-08-05 10:00:00", ["x"], "y")

    def enviar_quebrado(prompt, modelo, chave, arquivos=None):
        raise RuntimeError("429 quota exceeded")

    with pytest.raises(relatorios_periodo.ErroDeRelatorio) as capturado:
        relatorios_periodo.gerar_rascunho_do_conselho(
            turma_id, INICIO, FIM, enviar=enviar_quebrado
        )

    assert "429" not in str(capturado.value)
    assert "quota" not in str(capturado.value)
    assert isinstance(capturado.value.__cause__, RuntimeError)


def test_texto_absurdamente_longo_e_cortado(banco_temporario):
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-08-05 10:00:00", ["x"], "y")

    enviar, _ = _capturador("a" * 50_000)
    resultado = relatorios_periodo.gerar_rascunho_do_conselho(
        turma_id, INICIO, FIM, enviar=enviar
    )

    assert len(resultado["texto"]) <= relatorios_periodo.LIMITE_DE_TEXTO


def test_cerca_de_codigo_e_removida(banco_temporario):
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-08-05 10:00:00", ["x"], "y")

    enviar, _ = _capturador("```\nO texto de verdade.\n```")
    resultado = relatorios_periodo.gerar_rascunho_do_conselho(
        turma_id, INICIO, FIM, enviar=enviar
    )

    assert resultado["texto"] == "O texto de verdade."


# --- Privacidade: o grupo que mais importa -----------------------------------

def test_aula_sem_conteudo_e_declarada_no_prompt(banco_temporario):
    """Omitir a aula sem registro seria mentir por subtracao: o bimestre
    pareceria mais curto do que foi, e o professor assinaria isso."""
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-08-05 10:00:00")  # sem conteudo

    enviar, capturado = _capturador()
    relatorios_periodo.gerar_rascunho_do_conselho(turma_id, INICIO, FIM, enviar=enviar)

    assert "não teve conteúdo registrado" in capturado["prompt"] or \
           "nao teve conteudo registrado" in capturado["prompt"]


def test_nenhum_nome_de_aluno_entra_no_prompt_do_conselho(banco_temporario):
    """O modelo nunca ve nome de aluno. A forma mais segura de ele nao citar
    ninguem e' ele nao ter a quem citar."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-05 10:00:00", ["x"], "y")
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)",
            ("32TB-01", "Ana Ribeiro", turma_id),
        )
        conn.execute(
            "INSERT INTO chamada (sessao_id, aluno_ra, presente) VALUES (?, ?, ?)",
            (sessao_id, "32TB-01", 1),
        )

    enviar, capturado = _capturador()
    relatorios_periodo.gerar_rascunho_do_conselho(turma_id, INICIO, FIM, enviar=enviar)

    assert "Ana Ribeiro" not in capturado["prompt"]
    assert "32TB-01" not in capturado["prompt"]


def test_conselho_recebe_frequencia_agregada_da_turma(banco_temporario):
    """Numero sobre a TURMA, nunca por aluno."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-05 10:00:00", ["x"], "y")
    with banco.get_connection() as conn:
        for ra, presente in (("32TB-01", 1), ("32TB-02", 1), ("32TB-03", 0)):
            conn.execute(
                "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)",
                (ra, f"Aluno {ra}", turma_id),
            )
            conn.execute(
                "INSERT INTO chamada (sessao_id, aluno_ra, presente) VALUES (?, ?, ?)",
                (sessao_id, ra, presente),
            )

    enviar, capturado = _capturador()
    resultado = relatorios_periodo.gerar_rascunho_do_conselho(
        turma_id, INICIO, FIM, enviar=enviar
    )

    assert resultado["frequencia_media"] == 67  # 2 de 3
    assert "67%" in capturado["prompt"]
    assert "32TB-02" not in capturado["prompt"]


def test_boletim_da_familia_nao_recebe_nem_frequencia(banco_temporario):
    """A trava a mais do F3: numa comunicacao que vai pra CASA, ate' a
    frequencia agregada viraria comparacao entre filhos."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id, "2026-08-05 10:00:00", ["x"], "y")
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)",
            ("32TB-01", "Ana", turma_id),
        )
        conn.execute(
            "INSERT INTO chamada (sessao_id, aluno_ra, presente) VALUES (?, ?, ?)",
            (sessao_id, "32TB-01", 1),
        )

    enviar, capturado = _capturador()
    resultado = relatorios_periodo.gerar_boletim_da_familia(
        turma_id, INICIO, FIM, enviar=enviar
    )

    assert "Frequência" not in capturado["prompt"]
    assert "frequencia_media" not in resultado
    assert "Ana" not in capturado["prompt"]


def test_prompt_do_conselho_proibe_citar_aluno(banco_temporario):
    """A instrucao precisa estar la'. Se alguem reescrever o prompt e derrubar
    essa regra, este teste cai."""
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-08-05 10:00:00", ["x"], "y")

    enviar, capturado = _capturador()
    relatorios_periodo.gerar_rascunho_do_conselho(turma_id, INICIO, FIM, enviar=enviar)

    assert "NUNCA cite" in capturado["prompt"]
    assert "NÃO avalie o professor" in capturado["prompt"]


def test_prompt_do_boletim_proibe_falar_de_desempenho(banco_temporario):
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-08-05 10:00:00", ["x"], "y")

    enviar, capturado = _capturador()
    relatorios_periodo.gerar_boletim_da_familia(turma_id, INICIO, FIM, enviar=enviar)

    assert "NUNCA mencione nenhum aluno" in capturado["prompt"]
    assert "NÃO fale de nota" in capturado["prompt"]


def test_nada_e_gravado_no_banco(banco_temporario):
    """As duas funcoes DEVOLVEM texto. Quem decide publicar e' o professor."""
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-08-05 10:00:00", ["x"], "y")

    with banco.get_connection() as conn:
        antes = {
            r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }

    enviar, _ = _capturador()
    relatorios_periodo.gerar_rascunho_do_conselho(turma_id, INICIO, FIM, enviar=enviar)
    relatorios_periodo.gerar_boletim_da_familia(turma_id, INICIO, FIM, enviar=enviar)

    with banco.get_connection() as conn:
        depois = {
            r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert antes == depois
