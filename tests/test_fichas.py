"""Testes da ficha de apoio do aluno (feature F8).

Laudo de saude e' DADO PESSOAL SENSIVEL (LGPD, art. 5o, II) — a categoria mais
protegida que existe. O grupo de testes que mais importa aqui e' o de
ISOLAMENTO: eles provam que a ficha nao vaza pros lugares onde nao pode entrar
(diario, engajamento, prompts de IA).

Se algum deles cair, nao e' um teste chato: e' a feature virando passivo
juridico.
"""

import pytest

import cupcam.persistencia.banco as banco
from cupcam.gestao import fichas


from conftest import headers_de_admin

def _turma_com_alunos(quantos=2):
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("32TB - Biologia", "sala_32A"),
        ).lastrowid
        for i in range(1, quantos + 1):
            conn.execute(
                "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)",
                (f"32TB-{i:02d}", f"Aluno {i}", turma_id),
            )
    return turma_id


# --- Basico ------------------------------------------------------------------

def test_definir_e_buscar_ficha(banco_temporario):
    _turma_com_alunos()

    fichas.definir_ficha(
        "32TB-01",
        tipos_de_apoio=["tdah"],
        adaptacoes="Blocos curtos, enunciado destacado.",
    )
    ficha = fichas.buscar_ficha("32TB-01")

    assert ficha["tipos_de_apoio"] == ["tdah"]
    assert ficha["adaptacoes"] == "Blocos curtos, enunciado destacado."
    assert ficha["atualizada_em"] is not None


def test_aluno_sem_ficha_devolve_none(banco_temporario):
    """None significa "sem ficha cadastrada", NAO "aluno sem necessidade".

    A tela precisa dizer isso com essas palavras: afirmar que um aluno nao tem
    necessidade de apoio a partir de uma tabela vazia seria inventar um
    diagnostico por omissao.
    """
    _turma_com_alunos()

    assert fichas.buscar_ficha("32TB-01") is None


def test_aluno_inexistente_levanta(banco_temporario):
    with pytest.raises(fichas.AlunoInexistenteError):
        fichas.definir_ficha("NAO-EXISTE", tipos_de_apoio=["tdah"])


def test_tipo_de_apoio_desconhecido_e_recusado(banco_temporario):
    """Lista fechada: campo livre viraria depositario de diagnostico clinico
    escrito a mao, que e' o que esta feature nao quer guardar."""
    _turma_com_alunos()

    with pytest.raises(fichas.TipoDeApoioInvalidoError):
        fichas.definir_ficha("32TB-01", tipos_de_apoio=["esquizofrenia"])


def test_atualizar_substitui_a_ficha(banco_temporario):
    _turma_com_alunos()
    fichas.definir_ficha("32TB-01", tipos_de_apoio=["tdah"], adaptacoes="antes")

    fichas.definir_ficha("32TB-01", tipos_de_apoio=["tea"], adaptacoes="depois")

    ficha = fichas.buscar_ficha("32TB-01")
    assert ficha["tipos_de_apoio"] == ["tea"]
    assert ficha["adaptacoes"] == "depois"


def test_tipos_repetidos_sao_deduplicados(banco_temporario):
    _turma_com_alunos()

    fichas.definir_ficha("32TB-01", tipos_de_apoio=["tdah", "TDAH", "tdah"])

    assert fichas.buscar_ficha("32TB-01")["tipos_de_apoio"] == ["tdah"]


def test_ficha_esvaziada_e_apagada_em_vez_de_gravada_vazia(banco_temporario):
    """Em dado sensivel, a AUSENCIA tambem e' informacao.

    Guardar a linha vazia deixaria rastro de que um dia aquele aluno precisou
    de ficha.
    """
    _turma_com_alunos()
    fichas.definir_ficha("32TB-01", tipos_de_apoio=["tdah"], adaptacoes="x")

    resultado = fichas.definir_ficha("32TB-01", tipos_de_apoio=[], adaptacoes="")

    assert resultado is None
    assert fichas.buscar_ficha("32TB-01") is None
    with banco.get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM fichas_aluno WHERE aluno_ra = ?", ("32TB-01",)
        ).fetchone()[0] == 0


def test_adaptacao_absurdamente_longa_e_cortada(banco_temporario):
    _turma_com_alunos()

    fichas.definir_ficha("32TB-01", tipos_de_apoio=["tdah"], adaptacoes="a" * 50_000)

    assert len(fichas.buscar_ficha("32TB-01")["adaptacoes"]) <= fichas.LIMITE_ADAPTACOES


def test_remover_ficha(banco_temporario):
    _turma_com_alunos()
    fichas.definir_ficha("32TB-01", tipos_de_apoio=["tdah"])

    assert fichas.remover_ficha("32TB-01") is True
    assert fichas.remover_ficha("32TB-01") is False
    assert fichas.buscar_ficha("32TB-01") is None


def test_listar_so_traz_quem_tem_ficha(banco_temporario):
    """Misturar quem tem e quem nao tem faria a tela mostrar um MAPA DE
    DIAGNOSTICO da sala — o oposto do que a feature quer ser."""
    turma_id = _turma_com_alunos(3)
    fichas.definir_ficha("32TB-01", tipos_de_apoio=["tdah"])

    lista = fichas.listar_fichas_da_turma(turma_id)

    assert len(lista) == 1
    assert lista[0]["aluno_ra"] == "32TB-01"


def test_json_corrompido_nao_derruba_a_tela(banco_temporario):
    """Linha corrompida no banco nao pode derrubar a turma inteira."""
    _turma_com_alunos()
    fichas.definir_ficha("32TB-01", tipos_de_apoio=["tdah"])
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE fichas_aluno SET tipos_json = ? WHERE aluno_ra = ?",
            ("{isso nao e json", "32TB-01"),
        )

    assert fichas.buscar_ficha("32TB-01")["tipos_de_apoio"] == []


# --- Isolamento: o grupo que mais importa ------------------------------------

def test_apagar_o_aluno_leva_a_ficha_junto(banco_temporario):
    """Ficha orfa de dado sensivel e' o pior residuo possivel: sobreviveria a
    exclusao do proprio titular."""
    _turma_com_alunos()
    fichas.definir_ficha("32TB-01", tipos_de_apoio=["tea"], adaptacoes="x")

    with banco.get_connection() as conn:
        conn.execute("DELETE FROM alunos WHERE ra = ?", ("32TB-01",))

    with banco.get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM fichas_aluno WHERE aluno_ra = ?", ("32TB-01",)
        ).fetchone()[0] == 0


def test_a_ficha_nao_entra_no_diario_de_classe(banco_temporario):
    """O diario carrega presenca e conteudo, so'. E' o unico artefato que nasce
    pra SAIR do app."""
    from cupcam.persistencia import consultas

    turma_id = _turma_com_alunos()
    sessao_id = banco.iniciar_sessao(turma_id)
    fichas.definir_ficha(
        "32TB-01",
        tipos_de_apoio=["tea"],
        adaptacoes="linguagem literal",
        descricao="trava com barulho na sala",
    )
    banco.encerrar_sessao(sessao_id)

    diario = consultas.montar_diario_da_sessao(sessao_id)

    texto = str(diario)
    assert "tea" not in texto.lower()
    assert "linguagem literal" not in texto
    # A descricao (29/08/2026) e' tao sensivel quanto o resto da ficha: sem esta
    # linha, um vazamento pelo campo novo passaria despercebido.
    assert "trava com barulho" not in texto


def test_a_ficha_nao_entra_no_prompt_do_conselho(banco_temporario, monkeypatch):
    """Conselho (F2) e boletim (F3) recebem material AGREGADO da turma. Ficha e'
    individual e de saude — nao chega nem perto do prompt."""
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    from cupcam.ia import relatorios_periodo

    turma_id = _turma_com_alunos()
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, "2026-08-05 10:00:00", "2026-08-05 11:00:00"),
        )
    fichas.definir_ficha(
        "32TB-01",
        tipos_de_apoio=["tdah"],
        adaptacoes="blocos curtos",
        descricao="chega sempre adiantado",
    )

    capturado = {}

    def enviar(prompt, modelo, chave, arquivos=None):
        capturado["prompt"] = prompt
        return "texto"

    relatorios_periodo.gerar_rascunho_do_conselho(
        turma_id, "2026-08-01", "2026-08-31", enviar=enviar
    )

    assert "tdah" not in capturado["prompt"].lower()
    assert "blocos curtos" not in capturado["prompt"]
    assert "chega sempre adiantado" not in capturado["prompt"]


def test_nao_existe_funcao_que_cruze_ficha_com_engajamento(banco_temporario):
    """"Aluno com TEA teve 40% de atencao" e' exatamente o uso que o CLAUDE.md
    proibe. Este teste falha se alguem adicionar uma funcao assim.

    Nao e' teste de comportamento e sim de DESENHO: a garantia vale mais como
    barreira explicita do que como confianca em quem for mexer depois.
    """
    nomes = dir(fichas)
    suspeitos = [
        nome
        for nome in nomes
        if "engajamento" in nome.lower()
        or "atencao" in nome.lower()
        or "comportamento" in nome.lower()
    ]
    assert suspeitos == [], (
        f"fichas.py nao pode ter funcao que junte ficha com comportamento: {suspeitos}"
    )


# --- a descricao livre do aluno (29/08/2026) --------------------------------
#
# Terceiro campo da ficha. Vale a mesma regra dos outros dois: e' pra ajudar a
# ENSINAR, nao pra guardar prontuario.


def test_descricao_e_gravada_e_lida(banco_temporario):
    _turma_com_alunos()
    fichas.definir_ficha("32TB-01", descricao="chega adiantado, trava com barulho")

    ficha = fichas.buscar_ficha("32TB-01")
    assert ficha["descricao"] == "chega adiantado, trava com barulho"


def test_so_a_descricao_ja_faz_uma_ficha(banco_temporario):
    """O aluno SEM laudo mas com uma particularidade que ajuda a ensinar: os
    tres campos sao independentes, e um deles basta."""
    _turma_com_alunos()
    ficha = fichas.definir_ficha("32TB-01", descricao="senta na frente por escolha")

    assert ficha is not None
    assert ficha["descricao"] == "senta na frente por escolha"
    assert ficha["tipos_de_apoio"] == []
    assert ficha["adaptacoes"] == ""


def test_limpar_os_TRES_campos_apaga_a_ficha(banco_temporario):
    """A regra do "esvaziar apaga" tem que contar o campo novo: se ela olhasse
    so' os dois antigos, uma ficha com descricao sobreviveria a uma limpeza que
    o professor achou que tinha feito."""
    _turma_com_alunos()
    fichas.definir_ficha(
        "32TB-01", tipos_de_apoio=["tdah"], adaptacoes="x", descricao="y"
    )
    assert fichas.buscar_ficha("32TB-01") is not None

    assert fichas.definir_ficha("32TB-01") is None
    assert fichas.buscar_ficha("32TB-01") is None


def test_ficha_com_so_descricao_nao_e_apagada(banco_temporario):
    """O reverso do teste acima: limpar tipo e adaptacao mas MANTER a descricao
    tem que preservar a ficha."""
    _turma_com_alunos()
    fichas.definir_ficha("32TB-01", tipos_de_apoio=["tea"], adaptacoes="x")

    ficha = fichas.definir_ficha("32TB-01", descricao="gosta de trabalhar em dupla")
    assert ficha is not None
    assert ficha["tipos_de_apoio"] == []
    assert ficha["descricao"] == "gosta de trabalhar em dupla"


def test_descricao_longa_demais_e_cortada(banco_temporario):
    _turma_com_alunos()
    ficha = fichas.definir_ficha("32TB-01", descricao="a" * 5000)
    assert len(ficha["descricao"]) == fichas.LIMITE_DESCRICAO


def test_descricao_aparece_na_lista_da_turma(banco_temporario):
    turma_id = _turma_com_alunos()
    fichas.definir_ficha("32TB-01", descricao="precisa de tempo extra")

    (linha,) = fichas.listar_fichas_da_turma(turma_id)
    assert linha["descricao"] == "precisa de tempo extra"


def test_rota_da_ficha_aceita_descricao(banco_temporario, monkeypatch):
    """Contra a API, nao so' o modulo: e' o caminho que a tela usa."""
    from fastapi.testclient import TestClient

    import cupcam.web.api as api

    monkeypatch.setattr(api, "API_KEY", "chave-de-teste")
    cliente = TestClient(api.app, headers=headers_de_admin())
    cabecalho = {"X-API-Key": "chave-de-teste"}

    _turma_com_alunos()
    resposta = cliente.put(
        "/admin/alunos/32TB-01/ficha",
        json={
            "tipos_de_apoio": ["tdah"],
            "descricao": "conversa muito, produz bem em dupla",
            "adaptacoes": "blocos curtos",
        },
        headers=cabecalho,
    )
    assert resposta.status_code == 200, resposta.text
    assert resposta.json()["descricao"] == "conversa muito, produz bem em dupla"

    lida = cliente.get("/admin/alunos/32TB-01/ficha", headers=cabecalho)
    assert lida.json()["descricao"] == "conversa muito, produz bem em dupla"
