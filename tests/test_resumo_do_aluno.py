"""Testes do resumo da aula pro aluno (feature F7).

Duas coisas importam mais que o resto aqui:

1. O resumo NAO pode ser gerado sem material. E' o unico artefato que o ALUNO
   usa pra estudar — inventar conteudo aqui e' pior que nao entregar nada.
2. O diagnostico do aluno NUNCA entra no prompt. O formato descreve a FORMA
   ("blocos curtos"), nunca o publico ("aluno com TDAH").
"""

import json

import pytest

import cupcam.persistencia.banco as banco
from cupcam.ia import resumo_do_aluno


@pytest.fixture(autouse=True)
def chave_no_ambiente(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")


def _sessao_com_conteudo(topicos=None, resumo="Explicou as fases da mitose."):
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("32TB - Biologia", "sala_32A"),
        ).lastrowid
        sessao_id = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, "2026-08-20 10:00:00", "2026-08-20 10:50:00"),
        ).lastrowid
        if topicos is not None or resumo:
            conn.execute(
                """INSERT INTO conteudos_aula
                   (sessao_id, topicos_json, resumo, ate_onde, fonte, modelo, gerado_em)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    sessao_id,
                    json.dumps(topicos if topicos is not None else ["mitose"]),
                    resumo,
                    "Parou na anáfase.",
                    "transcricao",
                    "modelo-x",
                    "2026-08-20 11:00:00",
                ),
            )
    return sessao_id


def _sessao_sem_conteudo():
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("32TB - Vazia", "sala_99Z"),
        ).lastrowid
        return conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, "2026-08-20 10:00:00", "2026-08-20 10:50:00"),
        ).lastrowid


def _capturador(texto="Resumo da aula."):
    capturado = {}

    def enviar(prompt, modelo, chave, arquivos=None):
        capturado["prompt"] = prompt
        return texto

    return enviar, capturado


# --- Basico ------------------------------------------------------------------

def test_gera_resumo_no_formato_padrao(banco_temporario):
    sessao_id = _sessao_com_conteudo()

    enviar, _ = _capturador("A aula tratou de mitose.")
    resultado = resumo_do_aluno.gerar_resumo_da_aula(sessao_id, enviar=enviar)

    assert resultado["texto"] == "A aula tratou de mitose."
    assert resultado["formato"] == "padrao"
    assert resultado["publicado"] is False


def test_formato_desconhecido_e_recusado(banco_temporario):
    sessao_id = _sessao_com_conteudo()

    with pytest.raises(resumo_do_aluno.ErroDeResumo):
        resumo_do_aluno.gerar_resumo_da_aula(sessao_id, formato="inventado")


def test_cada_formato_muda_a_instrucao_do_prompt(banco_temporario):
    """O formato e' uma variacao do PROMPT, nao um sistema a parte."""
    sessao_id = _sessao_com_conteudo()
    instrucoes = set()

    for formato in resumo_do_aluno.FORMATOS:
        enviar, capturado = _capturador()
        resumo_do_aluno.gerar_resumo_da_aula(sessao_id, formato=formato, enviar=enviar)
        instrucoes.add(capturado["prompt"])

    assert len(instrucoes) == len(resumo_do_aluno.FORMATOS)


def test_listar_formatos_traz_rotulo_e_descricao(banco_temporario):
    lista = resumo_do_aluno.listar_formatos()

    assert len(lista) == len(resumo_do_aluno.FORMATOS)
    assert all(item["id"] and item["rotulo"] and item["descricao"] for item in lista)


def test_texto_longo_demais_e_cortado(banco_temporario):
    sessao_id = _sessao_com_conteudo()

    enviar, _ = _capturador("a" * 50_000)
    resultado = resumo_do_aluno.gerar_resumo_da_aula(sessao_id, enviar=enviar)

    assert len(resultado["texto"]) <= resumo_do_aluno.LIMITE_DE_TEXTO


def test_cerca_de_codigo_e_removida(banco_temporario):
    sessao_id = _sessao_com_conteudo()

    enviar, _ = _capturador("```\nO resumo.\n```")
    resultado = resumo_do_aluno.gerar_resumo_da_aula(sessao_id, enviar=enviar)

    assert resultado["texto"] == "O resumo."


def test_falha_da_api_nao_vaza_o_erro_cru(banco_temporario):
    sessao_id = _sessao_com_conteudo()

    def enviar_quebrado(prompt, modelo, chave, arquivos=None):
        raise RuntimeError("429 quota exceeded")

    with pytest.raises(resumo_do_aluno.ErroDeResumo) as capturado:
        resumo_do_aluno.gerar_resumo_da_aula(sessao_id, enviar=enviar_quebrado)

    assert "429" not in str(capturado.value)
    assert isinstance(capturado.value.__cause__, RuntimeError)


def test_sem_chave_nao_chama_o_modelo(banco_temporario, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    sessao_id = _sessao_com_conteudo()
    chamou = []

    with pytest.raises(resumo_do_aluno.ErroDeResumo):
        resumo_do_aluno.gerar_resumo_da_aula(
            sessao_id, enviar=lambda *a, **k: chamou.append(a)
        )

    assert chamou == []


# --- As duas travas que mais importam ----------------------------------------

def test_aula_sem_conteudo_nao_gera_resumo(banco_temporario):
    """A trava mais importante do modulo.

    E' o unico artefato que o ALUNO usa pra estudar. Sem material registrado,
    qualquer "resumo" seria invencao pura — e ele estudaria por ela.
    """
    sessao_id = _sessao_sem_conteudo()
    chamou = []

    with pytest.raises(resumo_do_aluno.ErroDeResumo):
        resumo_do_aluno.gerar_resumo_da_aula(
            sessao_id, enviar=lambda *a, **k: chamou.append(a)
        )

    assert chamou == [], "nem chamou o modelo, que e' o certo"


def test_conteudo_vazio_conta_como_sem_conteudo(banco_temporario):
    """Linha existe mas os campos estao vazios (fonte='nenhuma'): mesma coisa
    que nao ter linha nenhuma, do ponto de vista de quem vai estudar."""
    sessao_id = _sessao_com_conteudo(topicos=[], resumo="")
    chamou = []

    with pytest.raises(resumo_do_aluno.ErroDeResumo):
        resumo_do_aluno.gerar_resumo_da_aula(
            sessao_id, enviar=lambda *a, **k: chamou.append(a)
        )

    assert chamou == []


def test_o_prompt_nunca_diz_o_publico_do_formato(banco_temporario):
    """A instrucao descreve a FORMA, nunca o diagnostico.

    O modelo nao precisa saber o laudo de ninguem pra formatar um texto, e nao
    mandar o diagnostico e' a forma mais simples de ele nunca vazar no
    resultado.
    """
    sessao_id = _sessao_com_conteudo()
    proibidos = ("tdah", "tea", "autis", "dislex", "laudo", "deficien", "transtorno")

    for formato in resumo_do_aluno.FORMATOS:
        enviar, capturado = _capturador()
        resumo_do_aluno.gerar_resumo_da_aula(sessao_id, formato=formato, enviar=enviar)
        prompt = capturado["prompt"].lower()
        for palavra in proibidos:
            assert palavra not in prompt, (
                f"o prompt do formato {formato!r} nao pode citar {palavra!r}"
            )


def test_listar_formatos_nao_expoe_o_publico_alvo(banco_temporario):
    """A tela diz "blocos curtos", nunca "formato pra TDAH".

    Assim o aluno escolhe o que funciona pra ele sem se declarar, e um colega
    que olhe a tela por cima do ombro nao le diagnostico nenhum.
    """
    proibidos = ("tdah", "tea", "autis", "dislex", "laudo", "deficien")

    texto = json.dumps(resumo_do_aluno.listar_formatos(), ensure_ascii=False).lower()

    for palavra in proibidos:
        assert palavra not in texto


def test_o_prompt_proibe_citar_pessoas(banco_temporario):
    sessao_id = _sessao_com_conteudo()

    enviar, capturado = _capturador()
    resumo_do_aluno.gerar_resumo_da_aula(sessao_id, enviar=enviar)

    assert "NÃO mencione nenhuma pessoa" in capturado["prompt"]
    assert "NÃO fale de comportamento" in capturado["prompt"]


def test_nada_e_gravado_nem_publicado(banco_temporario):
    """A publicacao e' acao explicita do professor, e nao existe ainda."""
    sessao_id = _sessao_com_conteudo()

    enviar, _ = _capturador()
    resultado = resumo_do_aluno.gerar_resumo_da_aula(sessao_id, enviar=enviar)

    assert resultado["publicado"] is False
    with banco.get_connection() as conn:
        tabelas = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert "resumos_publicados" not in tabelas
