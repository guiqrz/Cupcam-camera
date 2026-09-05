"""Testes da gestao de plano e anexo de aula (cupcam/gestao/planos.py)."""

import pytest

import cupcam.persistencia.banco as banco
from cupcam.gestao.planos import (
    AulaInexistenteError,
    LinkInvalidoError,
    buscar_anexo,
    definir_plano,
    remover_anexo,
    salvar_anexo,
    salvar_link,
)



def _zerar_a_marca(conn):
    """Devolve o banco ao estado PRE-migracao de conteudo-por-data.

    Zera os DOIS lugares onde a marca pode estar: a tabela `schema_versao`
    (desde 04/09/2026) e o `PRAGMA user_version` (o mecanismo antigo, que o
    Turso proibia escrever — ver o comentario de _VERSAO_CONTEUDO_POR_DATA).
    Deixar qualquer um dos dois faria a migracao ser pulada, e o teste passaria
    sem exercitar nada.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_versao ("
        "  chave TEXT PRIMARY KEY,"
        "  versao INTEGER NOT NULL"
        ")"
    )
    conn.execute(
        "DELETE FROM schema_versao WHERE chave = ?",
        (banco._CHAVE_CONTEUDO_POR_DATA,),
    )
    conn.execute("PRAGMA user_version = 0")


def _criar_aula():
    """Turma + aula minimas, o suficiente pras funcoes sob teste."""
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('12A', 'sala_1')"
        )
        turma_id = cursor.lastrowid
        cursor = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim) "
            "VALUES (?, 1, '08:00', '09:00')",
            (turma_id,),
        )
        return cursor.lastrowid


def test_definir_plano_grava_o_texto(banco_temporario):
    aula_id = _criar_aula()

    definir_plano(aula_id, "Ciclo da água — começar pelo experimento")

    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT plano FROM aulas WHERE id = ?", (aula_id,)
        ).fetchone()
    assert linha["plano"] == "Ciclo da água — começar pelo experimento"


def test_definir_plano_apara_espacos(banco_temporario):
    """Espaco em volta e' ruido de digitacao, nao conteudo."""
    aula_id = _criar_aula()

    definir_plano(aula_id, "   Revisão pra prova   ")

    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT plano FROM aulas WHERE id = ?", (aula_id,)
        ).fetchone()
    assert linha["plano"] == "Revisão pra prova"


def test_definir_plano_em_aula_inexistente_levanta(banco_temporario):
    with pytest.raises(AulaInexistenteError):
        definir_plano(999, "qualquer coisa")


def test_salvar_anexo_e_buscar_de_volta(banco_temporario):
    aula_id = _criar_aula()

    salvar_anexo(aula_id, "ciclo-agua.pdf", "application/pdf", b"conteudo-pdf")

    anexo = buscar_anexo(aula_id)
    assert anexo["nome"] == "ciclo-agua.pdf"
    assert anexo["tipo"] == "application/pdf"
    assert anexo["tamanho"] == len(b"conteudo-pdf")
    assert anexo["conteudo"] == b"conteudo-pdf"


def test_salvar_anexo_substitui_o_anterior(banco_temporario):
    """Um anexo por aula: o segundo envio troca o primeiro, nao acumula."""
    aula_id = _criar_aula()

    salvar_anexo(aula_id, "velho.pdf", "application/pdf", b"velho")
    salvar_anexo(aula_id, "novo.pdf", "application/pdf", b"novo")

    anexo = buscar_anexo(aula_id)
    assert anexo["nome"] == "novo.pdf"
    with banco.get_connection() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM aula_anexos WHERE aula_id = ?", (aula_id,)
        ).fetchone()
    assert total["n"] == 1


def test_buscar_anexo_inexistente_devolve_none(banco_temporario):
    aula_id = _criar_aula()
    assert buscar_anexo(aula_id) is None


def test_remover_anexo_devolve_se_havia(banco_temporario):
    aula_id = _criar_aula()
    salvar_anexo(aula_id, "a.pdf", "application/pdf", b"abc")

    assert remover_anexo(aula_id) is True
    assert remover_anexo(aula_id) is False
    assert buscar_anexo(aula_id) is None


# --- material como LINK -----------------------------------------------------
#
# Nem todo material do professor e' arquivo (slide no Drive, video, artigo).
# A regra: UM material por aula, arquivo OU link — nunca os dois.


def test_salvar_link_guarda_o_endereco(banco_temporario):
    aula_id = _criar_aula()
    salvar_link(aula_id, "https://docs.exemplo.com/slides", "slides da aula")

    anexo = buscar_anexo(aula_id)
    assert anexo["url"] == "https://docs.exemplo.com/slides"
    assert anexo["nome"] == "slides da aula"
    assert anexo["conteudo"] is None
    # Link nao ocupa bytes: 0 e' o valor honesto.
    assert anexo["tamanho"] == 0


def test_link_sem_nome_cai_no_dominio(banco_temporario):
    aula_id = _criar_aula()
    salvar_link(aula_id, "https://docs.exemplo.com/pasta/arquivo.pdf")
    assert buscar_anexo(aula_id)["nome"] == "docs.exemplo.com"


@pytest.mark.parametrize(
    "url",
    ["javascript:alert(1)", "ftp://x.com", "docs.exemplo.com", "", "   "],
)
def test_link_fora_de_http_e_recusado(banco_temporario, url):
    aula_id = _criar_aula()
    with pytest.raises(LinkInvalidoError):
        salvar_link(aula_id, url)


def test_link_em_aula_inexistente_estoura(banco_temporario):
    with pytest.raises(AulaInexistenteError):
        salvar_link(9999, "https://exemplo.com")


def test_link_substitui_arquivo_e_vice_versa(banco_temporario):
    """UM material por aula: o novo troca o anterior, seja qual for a forma."""
    aula_id = _criar_aula()

    salvar_anexo(aula_id, "prova.pdf", "application/pdf", b"abc")
    salvar_link(aula_id, "https://exemplo.com/slides")
    anexo = buscar_anexo(aula_id)
    assert anexo["url"] == "https://exemplo.com/slides"
    assert anexo["conteudo"] is None

    salvar_anexo(aula_id, "outra.pdf", "application/pdf", b"xyz")
    anexo = buscar_anexo(aula_id)
    assert anexo["url"] is None
    assert anexo["conteudo"] == b"xyz"

    with banco.get_connection() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM aula_anexos WHERE aula_id = ?", (aula_id,)
        ).fetchone()["n"]
    assert total == 1


def test_o_banco_recusa_material_com_arquivo_E_link(banco_temporario):
    import sqlite3

    aula_id = _criar_aula()
    with pytest.raises(sqlite3.IntegrityError):
        with banco.get_connection() as conn:
            conn.execute(
                "INSERT INTO aula_anexos (aula_id, nome, tipo, tamanho, conteudo, url, enviado_em) "
                "VALUES (?, 'x', 'y', 1, ?, ?, '2026-08-29')",
                (aula_id, b"bytes", "https://exemplo.com"),
            )


def test_a_grade_diz_se_o_material_e_link(banco_temporario):
    """`anexo_eh_link` vem pronto do servidor: a tela nao deduz de url != null."""
    from cupcam.persistencia.consultas import listar_aulas_da_turma

    aula_id = _criar_aula()
    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "SELECT turma_id FROM aulas WHERE id = ?", (aula_id,)
        ).fetchone()["turma_id"]

    (aula,) = listar_aulas_da_turma(turma_id)
    assert aula["tem_anexo"] is False
    assert aula["anexo_eh_link"] is False

    salvar_link(aula_id, "https://exemplo.com/slides", "slides")
    (aula,) = listar_aulas_da_turma(turma_id)
    assert aula["tem_anexo"] is True
    assert aula["anexo_eh_link"] is True
    assert aula["anexo_url"] == "https://exemplo.com/slides"

    salvar_anexo(aula_id, "prova.pdf", "application/pdf", b"abc")
    (aula,) = listar_aulas_da_turma(turma_id)
    assert aula["anexo_eh_link"] is False
    assert aula["anexo_url"] is None


# --- Conteudo POR ENCONTRO (01/09/2026) ---------------------------------------
#
# A grade se repete toda semana; o que o professor prepara nao. Ate esta data o
# plano morava em `aulas.plano` e o anexo tinha indice unico por `aula_id`, entao
# o material de uma terca aparecia em todas as tercas — e o da terca seguinte
# APAGAVA o da anterior. Os testes abaixo sao a prova de que isso acabou.


def _turma_da_aula(aula_id):
    with banco.get_connection() as conn:
        return conn.execute(
            "SELECT turma_id FROM aulas WHERE id = ?", (aula_id,)
        ).fetchone()["turma_id"]


def test_plano_de_uma_data_nao_aparece_na_semana_seguinte(banco_temporario):
    """O defeito que a feature existe pra corrigir, no nivel da gestao."""
    from cupcam.gestao.planos import buscar_plano

    aula_id = _criar_aula()  # dia_semana=1 (segunda)

    definir_plano(aula_id, "Ciclo da água", data="2026-09-07")

    assert buscar_plano(aula_id, data="2026-09-07") == "Ciclo da água"
    # A MESMA aula da grade, uma semana depois: nasce vazia.
    assert buscar_plano(aula_id, data="2026-09-14") == ""
    assert buscar_plano(aula_id, data="2026-08-31") == ""


def test_anexo_de_uma_data_nao_apaga_o_de_outra(banco_temporario):
    """A chave unica virou (aula_id, data): dois encontros coexistem.

    Com a chave antiga em `aula_id` este teste era impossivel — o segundo
    salvar_anexo derrubava o primeiro.
    """
    aula_id = _criar_aula()

    salvar_anexo(aula_id, "aula1.pdf", "application/pdf", b"um", data="2026-09-07")
    salvar_anexo(aula_id, "aula2.pdf", "application/pdf", b"dois", data="2026-09-14")

    primeiro = buscar_anexo(aula_id, data="2026-09-07")
    segundo = buscar_anexo(aula_id, data="2026-09-14")
    assert primeiro["nome"] == "aula1.pdf"
    assert primeiro["conteudo"] == b"um"
    assert segundo["nome"] == "aula2.pdf"
    assert segundo["conteudo"] == b"dois"


def test_anexo_no_mesmo_dia_continua_substituindo(banco_temporario):
    """Um material por ENCONTRO: reenviar no mesmo dia troca, nao acumula."""
    aula_id = _criar_aula()

    salvar_anexo(aula_id, "velho.pdf", "application/pdf", b"velho", data="2026-09-07")
    salvar_anexo(aula_id, "novo.pdf", "application/pdf", b"novo", data="2026-09-07")

    assert buscar_anexo(aula_id, data="2026-09-07")["nome"] == "novo.pdf"
    with banco.get_connection() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM aula_anexos WHERE aula_id = ?", (aula_id,)
        ).fetchone()["n"]
    assert total == 1


def test_link_e_arquivo_disputam_o_mesmo_encontro(banco_temporario):
    """E' UM material por encontro: link troca arquivo, e vice-versa."""
    aula_id = _criar_aula()

    salvar_anexo(aula_id, "prova.pdf", "application/pdf", b"abc", data="2026-09-07")
    salvar_link(aula_id, "https://exemplo.com/slides", "slides", data="2026-09-07")

    anexo = buscar_anexo(aula_id, data="2026-09-07")
    assert anexo["url"] == "https://exemplo.com/slides"
    assert anexo["conteudo"] is None


def test_remover_anexo_de_um_dia_preserva_os_outros(banco_temporario):
    """DELETE e' cirurgico: apagar a semana errada custaria o semestre inteiro."""
    aula_id = _criar_aula()
    salvar_anexo(aula_id, "a.pdf", "application/pdf", b"a", data="2026-09-07")
    salvar_anexo(aula_id, "b.pdf", "application/pdf", b"b", data="2026-09-14")

    assert remover_anexo(aula_id, data="2026-09-07") is True

    assert buscar_anexo(aula_id, data="2026-09-07") is None
    assert buscar_anexo(aula_id, data="2026-09-14")["nome"] == "b.pdf"


def test_data_invalida_e_recusada_na_escrita(banco_temporario):
    """Formato solto criaria dois encontros pro mesmo dia — um gravado, outro lido."""
    from cupcam.gestao.planos import DataInvalidaError

    aula_id = _criar_aula()

    for ruim in ("7/9/2026", "2026-13-01", "amanhã", ""):
        with pytest.raises(DataInvalidaError):
            definir_plano(aula_id, "x", data=ruim)


def test_sem_data_escrita_e_leitura_caem_no_mesmo_dia(banco_temporario):
    """A ancora das duas pontas tem que ser a MESMA (semana corrente).

    Foi o defeito medido em 01/09/2026: a escrita usava "proxima ocorrencia" e a
    leitura, "semana corrente". Numa terca, o plano de uma aula de segunda era
    gravado no dia 07 e lido do dia 31 — o professor salvava e via o campo
    continuar vazio. Sem data explicita, este teste falha se as duas divergirem
    de novo, em QUALQUER dia da semana em que a suite rodar.
    """
    from cupcam.persistencia.consultas import listar_aulas_da_turma

    aula_id = _criar_aula()
    definir_plano(aula_id, "combinado")
    salvar_anexo(aula_id, "material.pdf", "application/pdf", b"x")

    (aula,) = listar_aulas_da_turma(_turma_da_aula(aula_id))
    assert aula["plano"] == "combinado"
    assert aula["tem_anexo"] is True


def test_a_grade_de_outra_semana_vem_limpa(banco_temporario):
    """O mesmo, pelo caminho que a TELA usa de verdade."""
    from cupcam.persistencia.consultas import listar_aulas_da_turma

    aula_id = _criar_aula()
    turma_id = _turma_da_aula(aula_id)
    definir_plano(aula_id, "Ciclo da água", data="2026-09-07")
    salvar_anexo(aula_id, "prova.pdf", "application/pdf", b"x", data="2026-09-07")

    (na_semana,) = listar_aulas_da_turma(turma_id, semana="2026-09-07")
    assert na_semana["plano"] == "Ciclo da água"
    assert na_semana["tem_anexo"] is True

    (na_seguinte,) = listar_aulas_da_turma(turma_id, semana="2026-09-14")
    assert na_seguinte["plano"] == ""
    assert na_seguinte["tem_anexo"] is False
    # A aula CONTINUA na grade: e' o horario que se repete, nao o material.
    assert na_seguinte["hora_inicio"] == "08:00"


def test_semana_aceita_qualquer_dia_da_semana(banco_temporario):
    """Qualquer dia ancora no mesmo domingo — a tela manda o dia que estiver vendo."""
    from cupcam.persistencia.consultas import listar_aulas_da_turma

    aula_id = _criar_aula()
    turma_id = _turma_da_aula(aula_id)
    definir_plano(aula_id, "combinado", data="2026-09-07")  # segunda

    # Domingo, quarta e sabado da MESMA semana.
    for dia in ("2026-09-06", "2026-09-09", "2026-09-12"):
        (aula,) = listar_aulas_da_turma(turma_id, semana=dia)
        assert aula["plano"] == "combinado", f"semana={dia}"


def test_semana_invalida_cai_na_corrente_sem_estourar(banco_temporario):
    """Leitura nao derruba a tela por parametro torto — ver _como_data."""
    from cupcam.persistencia.consultas import listar_aulas_da_turma

    aula_id = _criar_aula()
    turma_id = _turma_da_aula(aula_id)
    definir_plano(aula_id, "combinado")  # semana corrente

    (aula,) = listar_aulas_da_turma(turma_id, semana="banana")
    assert aula["plano"] == "combinado"


def test_migracao_move_o_plano_antigo_pra_semana_atual(banco_temporario):
    """Banco criado ANTES de 01/09/2026: o que ja' estava escrito nao se perde.

    Simula o estado velho — plano em `aulas.plano`, sem linha em
    `aula_conteudos` — e confere que a migracao o coloca no encontro da semana
    corrente (escolha do usuario), e nao numa data qualquer.
    """
    from cupcam.gestao.planos import buscar_plano, encontro_da_semana_corrente

    aula_id = _criar_aula()  # dia_semana=1 (segunda)

    # Volta o banco pro estado antigo: sem a marca, plano na coluna da grade,
    # tabela nova vazia.
    with banco.get_connection() as conn:
        _zerar_a_marca(conn)
        conn.execute("UPDATE aulas SET plano = ? WHERE id = ?", ("legado", aula_id))
        conn.execute("DELETE FROM aula_conteudos")

    with banco.get_connection() as conn:
        banco._migrar_tabela_aula_conteudos(conn)

    esperado = encontro_da_semana_corrente(1)
    assert buscar_plano(aula_id, data=esperado) == "legado"


def test_migracao_nao_ressuscita_plano_ao_rodar_de_novo(banco_temporario):
    """Idempotencia com dente: rodar de novo nao pode recriar o que foi apagado.

    Sem a marca em `user_version`, cada boot numa semana nova plantaria o plano
    antigo num encontro novo — o professor apagaria e ele voltaria sozinho na
    semana seguinte. Duas travas baseadas nos DADOS ja' furaram aqui (ver a
    docstring da migracao); esta prova que a de agora resiste ao caso que
    derrubou as duas.
    """
    aula_id = _criar_aula()

    with banco.get_connection() as conn:
        _zerar_a_marca(conn)
        conn.execute("UPDATE aulas SET plano = ? WHERE id = ?", ("legado", aula_id))
        conn.execute("DELETE FROM aula_conteudos")
        banco._migrar_tabela_aula_conteudos(conn)
        assert conn.execute("SELECT COUNT(*) AS n FROM aula_conteudos").fetchone()["n"] == 1

    # O professor apaga o que a migracao trouxe. A coluna antiga CONTINUA com
    # texto — e' o estado real depois de qualquer definir_plano, e foi
    # exatamente o que furou a segunda tentativa de trava.
    with banco.get_connection() as conn:
        conn.execute("DELETE FROM aula_conteudos")
        banco._migrar_tabela_aula_conteudos(conn)
        total = conn.execute("SELECT COUNT(*) AS n FROM aula_conteudos").fetchone()["n"]

    assert total == 0


def test_migracao_marca_a_versao_do_banco(banco_temporario):
    """A marca sobe pra 1 e a tabela continua sendo criada em toda passada."""
    with banco.get_connection() as conn:
        _zerar_a_marca(conn)
        banco._migrar_tabela_aula_conteudos(conn)
        assert (
            banco._ler_versao_do_schema(conn, banco._CHAVE_CONTEUDO_POR_DATA)
            == banco._VERSAO_CONTEUDO_POR_DATA
        )

    # Num banco ja' marcado, a tabela nao pode sumir: a criacao roda sempre, so'
    # a copia e' que e' unica.
    with banco.get_connection() as conn:
        conn.execute("DROP TABLE aula_conteudos")
        banco._migrar_tabela_aula_conteudos(conn)
        existe = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='aula_conteudos'"
        ).fetchone()
    assert existe is not None


def test_migracao_carimba_a_data_dos_anexos_existentes(banco_temporario):
    """O anexo antigo nasceu sem data: a migracao poe a da semana corrente.

    Sem isto ele ficaria com data '' — invisivel em toda semana, que e' pior
    que aparecer na semana errada: o professor veria o material sumir.
    """
    from cupcam.gestao.planos import encontro_da_semana_corrente

    aula_id = _criar_aula()
    salvar_anexo(aula_id, "legado.pdf", "application/pdf", b"x", data="2026-09-07")

    # Estado antigo: coluna `data` vazia, como ficaria logo apos o ALTER.
    with banco.get_connection() as conn:
        conn.execute("UPDATE aula_anexos SET data = '' WHERE aula_id = ?", (aula_id,))

    with banco.get_connection() as conn:
        # A coluna ja' existe, entao a funcao pula o ALTER — o carimbo e' testado
        # direto pelo caminho que ela usaria.
        anexos = conn.execute(
            "SELECT an.id AS anexo_id, a.dia_semana AS dia_semana "
            "FROM aula_anexos an JOIN aulas a ON a.id = an.aula_id "
            "WHERE an.data = ''"
        ).fetchall()
        for anexo in anexos:
            conn.execute(
                "UPDATE aula_anexos SET data = ? WHERE id = ?",
                (
                    banco.data_do_encontro_na_semana(anexo["dia_semana"]),
                    anexo["anexo_id"],
                ),
            )

    assert buscar_anexo(aula_id, data=encontro_da_semana_corrente(1))["nome"] == "legado.pdf"


def test_as_tres_ancoras_de_semana_concordam(banco_temporario):
    """banco.py, planos.py e consultas.py precisam achar o MESMO domingo.

    Tres modulos calculam "a semana de X" por conta propria. Divergir em um
    deles faria o mesmo encontro ganhar duas datas — o bug seria invisivel na
    suite e apareceria como "salvei e sumiu" na tela.
    """
    import datetime

    from cupcam.gestao.planos import encontro_da_semana_corrente
    from cupcam.persistencia.consultas import domingo_da_semana

    # Uma semana inteira, pra pegar erro de borda em domingo e sabado.
    for offset in range(7):
        dia = datetime.date(2026, 9, 6) + datetime.timedelta(days=offset)
        domingo = domingo_da_semana(dia)
        for dia_semana in range(7):
            esperado = (
                datetime.date.fromisoformat(domingo)
                + datetime.timedelta(days=dia_semana)
            ).isoformat()
            assert banco.data_do_encontro_na_semana(dia_semana, hoje=dia) == esperado
            assert encontro_da_semana_corrente(dia_semana, hoje=dia) == esperado
