"""Testes dos eventos com data da agenda (cupcam/gestao/agenda.py).

O que estes testes protegem, em uma frase: que a agenda de uma semana seja
DIFERENTE da agenda da proxima. A grade (`aulas`) se repete pra sempre; e' a
camada de eventos que faz cada semana ter a sua propria historia.
"""

import datetime

import pytest

from cupcam.gestao import agenda, cronograma, semana
from cupcam.persistencia.banco import get_connection

# Segunda-feira. Serve de ancora pras semanas dos testes.
SEGUNDA = "2026-08-24"
DOMINGO = "2026-08-30"


def _criar_turma(nome="12A", sala="sala_12A"):
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", (nome, sala)
        )
        return cursor.lastrowid


def _criar_aula(turma_id, dia_semana=1, hora_inicio="14:00", hora_fim="15:00"):
    with get_connection() as conn:
        cursor = conn.execute(
            """INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim)
               VALUES (?, ?, ?, ?)""",
            (turma_id, dia_semana, hora_inicio, hora_fim),
        )
        return cursor.lastrowid


# --- criacao e validacao ---------------------------------------------------


def test_criar_e_listar(banco_temporario):
    turma_id = _criar_turma()
    agenda.criar_evento(
        "2026-08-26", "prova", "Prova do 3o bimestre", turma_id=turma_id
    )

    eventos = agenda.listar_eventos(SEGUNDA, DOMINGO)
    assert len(eventos) == 1
    assert eventos[0]["titulo"] == "Prova do 3o bimestre"
    assert eventos[0]["tipo"] == "prova"
    assert eventos[0]["anexos"] == 0


def test_evento_pessoal_nao_tem_turma(banco_temporario):
    """turma_id NULL e' a reuniao das 16h: a agenda do professor tambem tem o
    que nao e' aula."""
    agenda.criar_evento("2026-08-26", "nota", "Reuniao pedagogica")

    evento = agenda.listar_eventos(SEGUNDA, DOMINGO)[0]
    assert evento["turma_id"] is None


def test_tipo_desconhecido_e_recusado(banco_temporario):
    """Cada tipo tem um desenho proprio na tela. Um tipo que a tela nao conhece
    viraria um evento invisivel."""
    with pytest.raises(agenda.ErroDeAgenda):
        agenda.criar_evento("2026-08-26", "aniversario", "Festa")


def test_data_fora_do_formato_e_recusada(banco_temporario):
    """A data e' a chave de leitura da agenda inteira: uma linha com data torta
    nunca mais apareceria em consulta nenhuma."""
    with pytest.raises(agenda.ErroDeAgenda):
        agenda.criar_evento("26/08/2026", "nota", "Reuniao")


def test_titulo_vazio_e_recusado(banco_temporario):
    with pytest.raises(agenda.ErroDeAgenda):
        agenda.criar_evento("2026-08-26", "nota", "   ")


def test_cancelada_exige_aula(banco_temporario):
    """Sem aula nao ha o que riscar: o professor marcaria o feriado, nada
    mudaria na tela, e ele so' descobriria no dia."""
    turma_id = _criar_turma()
    with pytest.raises(agenda.ErroDeAgenda):
        agenda.criar_evento(
            "2026-08-26", "cancelada", "Feriado", turma_id=turma_id
        )


def test_nao_cancela_aula_de_outra_turma(banco_temporario):
    """Riscaria um bloco que o professor nem esta vendo."""
    turma_a = _criar_turma("12A", "sala_a")
    turma_b = _criar_turma("12B", "sala_b")
    aula_de_b = _criar_aula(turma_b)

    with pytest.raises(agenda.ErroDeAgenda):
        agenda.criar_evento(
            "2026-08-26", "cancelada", "x", turma_id=turma_a, aula_id=aula_de_b
        )


def test_turma_inexistente_e_recusada(banco_temporario):
    """Sem esta checagem o evento ficaria orfao e sumiria da tela sem erro."""
    with pytest.raises(agenda.ErroDeAgenda):
        agenda.criar_evento("2026-08-26", "nota", "x", turma_id=999)


# --- leitura por periodo ---------------------------------------------------


def test_periodo_invertido_e_recusado(banco_temporario):
    with pytest.raises(agenda.ErroDeAgenda):
        agenda.listar_eventos(DOMINGO, SEGUNDA)


def test_periodo_recorta_de_verdade(banco_temporario):
    """O ponto da feature: cada semana tem os SEUS eventos."""
    agenda.criar_evento("2026-08-26", "nota", "Desta semana")
    agenda.criar_evento("2026-09-02", "nota", "Da semana que vem")

    desta = agenda.listar_eventos(SEGUNDA, DOMINGO)
    assert [e["titulo"] for e in desta] == ["Desta semana"]


def test_limites_do_periodo_entram(banco_temporario):
    """BETWEEN e' inclusivo nas duas pontas — segunda e domingo contam."""
    agenda.criar_evento(SEGUNDA, "nota", "Na segunda")
    agenda.criar_evento(DOMINGO, "nota", "No domingo")

    assert len(agenda.listar_eventos(SEGUNDA, DOMINGO)) == 2


def test_filtro_por_turma_traz_pessoais_junto(banco_temporario):
    """Olhando a semana, o professor quer ver a reuniao das 16h ao lado das
    aulas."""
    turma_id = _criar_turma()
    agenda.criar_evento("2026-08-26", "nota", "Da turma", turma_id=turma_id)
    agenda.criar_evento("2026-08-26", "nota", "Pessoal")

    titulos = [
        e["titulo"] for e in agenda.listar_eventos(SEGUNDA, DOMINGO, turma_id=turma_id)
    ]
    assert sorted(titulos) == ["Da turma", "Pessoal"]


def test_filtro_por_turma_pode_excluir_pessoais(banco_temporario):
    turma_id = _criar_turma()
    agenda.criar_evento("2026-08-26", "nota", "Da turma", turma_id=turma_id)
    agenda.criar_evento("2026-08-26", "nota", "Pessoal")

    eventos = agenda.listar_eventos(
        SEGUNDA, DOMINGO, turma_id=turma_id, incluir_pessoais=False
    )
    assert [e["titulo"] for e in eventos] == ["Da turma"]


def test_evento_de_outra_turma_nao_vaza(banco_temporario):
    turma_a = _criar_turma("12A", "sala_a")
    turma_b = _criar_turma("12B", "sala_b")
    agenda.criar_evento("2026-08-26", "nota", "Da B", turma_id=turma_b)

    eventos = agenda.listar_eventos(
        SEGUNDA, DOMINGO, turma_id=turma_a, incluir_pessoais=False
    )
    assert eventos == []


# --- edicao e exclusao -----------------------------------------------------


def test_editar_substitui(banco_temporario):
    evento_id = agenda.criar_evento("2026-08-26", "nota", "Titulo velho")

    assert agenda.editar_evento(evento_id, "2026-08-27", "prova", "Titulo novo")

    evento = agenda.buscar_evento(evento_id)
    assert evento["data"] == "2026-08-27"
    assert evento["tipo"] == "prova"
    assert evento["titulo"] == "Titulo novo"


def test_editar_inexistente_devolve_falso(banco_temporario):
    assert agenda.editar_evento(999, "2026-08-26", "nota", "x") is False


def test_apagar_inexistente_devolve_falso(banco_temporario):
    assert agenda.apagar_evento(999) is False


def test_apagar_leva_os_anexos_junto(banco_temporario):
    """Anexo orfao seria BLOB ocupando espaco pra sempre, invisivel na tela."""
    evento_id = agenda.criar_evento("2026-08-26", "nota", "Com anexo")
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO agenda_anexos
                   (evento_id, nome, tipo, tamanho, conteudo, enviado_em)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (evento_id, "prova.pdf", "application/pdf", 3, b"abc", "2026-08-25"),
        )

    assert agenda.apagar_evento(evento_id)

    with get_connection() as conn:
        sobraram = conn.execute("SELECT COUNT(*) AS n FROM agenda_anexos").fetchone()
    assert sobraram["n"] == 0


# --- a integracao com a semana (o que a feature existe pra fazer) ----------


def test_semanas_diferentes_mostram_dados_diferentes(banco_temporario):
    """O TESTE CENTRAL da feature.

    Antes desta camada, a grade se repetia identica pra sempre: navegar pra
    outra semana mostrava exatamente o mesmo dado, e as setas de semana nao
    teriam o que mudar.
    """
    turma_id = _criar_turma()
    _criar_aula(turma_id, dia_semana=1)  # toda segunda

    agenda.criar_evento(SEGUNDA, "prova", "Prova", turma_id=turma_id)

    desta = semana.montar_semana(
        turma_id=turma_id, referencia=datetime.date.fromisoformat(SEGUNDA)
    )
    proxima = semana.montar_semana(
        turma_id=turma_id, referencia=datetime.date(2026, 8, 31)
    )

    assert desta["total_de_eventos"] == 1
    assert proxima["total_de_eventos"] == 0


def test_aula_cancelada_aparece_riscada_e_sai_do_total(banco_temporario):
    """A aula continua na tela, riscada: sumir faria o professor achar que
    errou o dia. Mas ela nao conta como aula dada."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id, dia_semana=1)

    agenda.criar_evento(
        SEGUNDA, "cancelada", "Feriado", turma_id=turma_id, aula_id=aula_id
    )

    resultado = semana.montar_semana(
        turma_id=turma_id, referencia=datetime.date.fromisoformat(SEGUNDA)
    )

    aulas = [aula for dia in resultado["dias"] for aula in dia["aulas"]]
    assert len(aulas) == 1, "a aula sai do total, mas NAO some da tela"
    assert aulas[0]["cancelada"] is True
    assert resultado["total_de_aulas"] == 0


def test_cancelamento_vale_so_naquela_data(banco_temporario):
    """Cancelar o feriado de uma segunda nao pode apagar TODAS as segundas."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id, dia_semana=1)

    agenda.criar_evento(
        SEGUNDA, "cancelada", "Feriado", turma_id=turma_id, aula_id=aula_id
    )

    proxima = semana.montar_semana(
        turma_id=turma_id, referencia=datetime.date(2026, 8, 31)
    )

    aulas = [aula for dia in proxima["dias"] for aula in dia["aulas"]]
    assert aulas[0]["cancelada"] is False
    assert proxima["total_de_aulas"] == 1


def test_aula_cancelada_nao_cobra_material(banco_temporario):
    """Cobrar material de uma aula que nao vai acontecer e' ruido puro."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id, dia_semana=1)

    with get_connection() as conn:
        cronograma = conn.execute(
            """INSERT INTO cronogramas (turma_id, periodo, inicio, fim, criado_em)
               VALUES (?, ?, ?, ?, ?)""",
            (turma_id, "3o bimestre", "2026-08-01", "2026-09-30", "2026-08-25"),
        ).lastrowid
        conn.execute(
            """INSERT INTO cronograma_itens
                   (cronograma_id, ordem, titulo, aula_id, data_prevista)
               VALUES (?, ?, ?, ?, ?)""",
            (cronograma, 0, "Fotossintese", aula_id, SEGUNDA),
        )

    agenda.criar_evento(
        SEGUNDA, "cancelada", "Feriado", turma_id=turma_id, aula_id=aula_id
    )

    resultado = semana.montar_semana(
        turma_id=turma_id, referencia=datetime.date.fromisoformat(SEGUNDA)
    )
    assert resultado["aulas_sem_material"] == 0


def test_eventos_aparecem_no_dia_certo(banco_temporario):
    turma_id = _criar_turma()
    agenda.criar_evento("2026-08-27", "nota", "Na quinta", turma_id=turma_id)

    resultado = semana.montar_semana(
        turma_id=turma_id, referencia=datetime.date.fromisoformat(SEGUNDA)
    )

    por_data = {dia["data"]: dia["eventos"] for dia in resultado["dias"]}
    assert [e["titulo"] for e in por_data["2026-08-27"]] == ["Na quinta"]
    assert por_data["2026-08-26"] == []


def test_semana_sem_evento_nenhum_continua_funcionando(banco_temporario):
    """A agenda tem que abrir num banco sem evento nenhum — que e' o estado de
    toda turma no primeiro dia."""
    turma_id = _criar_turma()
    _criar_aula(turma_id, dia_semana=1)

    resultado = semana.montar_semana(
        turma_id=turma_id, referencia=datetime.date.fromisoformat(SEGUNDA)
    )

    assert resultado["total_de_eventos"] == 0
    assert resultado["total_de_aulas"] == 1
    assert all(dia["eventos"] == [] for dia in resultado["dias"])


# --- a ligacao com o cronograma (etapa 5) ---------------------------------


def test_cronograma_pula_aula_cancelada_na_agenda(banco_temporario):
    """A ligacao entre as duas telas: o que o professor risca na agenda deixa
    de contar no plano.

    Sem isto, ele veria a aula riscada na agenda e o cronograma continuaria
    dizendo que o conteudo dela foi dado.
    """
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id, dia_semana=1)  # toda segunda

    antes = cronograma.datas_das_aulas(turma_id, SEGUNDA, "2026-09-30")
    assert len(antes) > 1, "a turma precisa ter varias datas pro teste valer"

    agenda.criar_evento(
        SEGUNDA, "cancelada", "Feriado", turma_id=turma_id, aula_id=aula_id
    )

    depois = cronograma.datas_das_aulas(turma_id, SEGUNDA, "2026-09-30")

    assert len(depois) == len(antes) - 1
    assert SEGUNDA not in [d["data"] for d in depois]
    # A MESMA aula segue acontecendo nas outras segundas.
    assert len(depois) > 0


def test_cancelamento_de_outra_turma_nao_afeta_o_cronograma(banco_temporario):
    turma_a = _criar_turma("12A", "sala_a")
    turma_b = _criar_turma("12B", "sala_b")
    _criar_aula(turma_a, dia_semana=1)
    aula_de_b = _criar_aula(turma_b, dia_semana=1)

    antes = cronograma.datas_das_aulas(turma_a, SEGUNDA, "2026-09-30")
    agenda.criar_evento(
        SEGUNDA, "cancelada", "Feriado", turma_id=turma_b, aula_id=aula_de_b
    )
    depois = cronograma.datas_das_aulas(turma_a, SEGUNDA, "2026-09-30")

    assert len(depois) == len(antes)


# --- anexos: arquivo OU link ------------------------------------------------
#
# A regra (29/08/2026): um anexo e' UM ARQUIVO OU UM LINK, nunca os dois nem
# nenhum. O CHECK do banco sustenta o "ou"; estes testes protegem a validacao
# que fica antes dele, e o discriminante que a tela le'.


def _criar_evento_simples():
    return agenda.criar_evento(SEGUNDA, "nota", "trazer o projetor")


def test_anexar_link_guarda_o_endereco_e_marca_como_link():
    evento_id = _criar_evento_simples()
    anexo_id = agenda.anexar_link(evento_id, "https://docs.exemplo.com/aula", "slides")

    assert anexo_id is not None
    (anexo,) = agenda.listar_anexos(evento_id)
    assert anexo["url"] == "https://docs.exemplo.com/aula"
    assert anexo["nome"] == "slides"
    assert anexo["eh_link"] is True
    # Link nao ocupa bytes: `tamanho` 0 e' o valor honesto.
    assert anexo["tamanho"] == 0


def test_link_sem_nome_cai_no_dominio():
    """Sem rotulo, "docs.exemplo.com" conta mais ao professor que "link"."""
    evento_id = _criar_evento_simples()
    agenda.anexar_link(evento_id, "https://docs.exemplo.com/pasta/arquivo")

    (anexo,) = agenda.listar_anexos(evento_id)
    assert anexo["nome"] == "docs.exemplo.com"


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",  # o motivo de a lista de esquemas ser fechada
        "ftp://arquivo.exemplo.com",
        "docs.exemplo.com",  # sem esquema nenhum
        "",
        "   ",
    ],
)
def test_link_fora_de_http_e_recusado(url):
    evento_id = _criar_evento_simples()
    with pytest.raises(agenda.ErroDeAgenda):
        agenda.anexar_link(evento_id, url)


def test_link_longo_demais_e_recusado():
    evento_id = _criar_evento_simples()
    with pytest.raises(agenda.ErroDeAgenda):
        agenda.anexar_link(evento_id, "https://x.com/" + "a" * agenda.LIMITE_URL)


def test_anexar_link_em_evento_que_nao_existe_devolve_none():
    assert agenda.anexar_link(9999, "https://exemplo.com") is None


def test_o_banco_recusa_anexo_com_arquivo_E_link():
    """O CHECK e' a trava final: sem ele a tela nao saberia o que abrir."""
    import sqlite3

    evento_id = _criar_evento_simples()
    with pytest.raises(sqlite3.IntegrityError):
        with get_connection() as conn:
            conn.execute(
                """INSERT INTO agenda_anexos
                       (evento_id, nome, tipo, tamanho, conteudo, url, enviado_em)
                   VALUES (?, 'x', 'y', 1, ?, ?, '2026-08-29')""",
                (evento_id, b"bytes", "https://exemplo.com"),
            )


def test_o_banco_recusa_anexo_sem_arquivo_E_sem_link():
    import sqlite3

    evento_id = _criar_evento_simples()
    with pytest.raises(sqlite3.IntegrityError):
        with get_connection() as conn:
            conn.execute(
                """INSERT INTO agenda_anexos
                       (evento_id, nome, tipo, tamanho, enviado_em)
                   VALUES (?, 'x', 'y', 0, '2026-08-29')""",
                (evento_id,),
            )


def test_listar_anexos_traz_arquivo_e_link_juntos():
    """A tela desenha uma lista so'; quem separa os dois e' `eh_link`."""
    evento_id = _criar_evento_simples()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO agenda_anexos
                   (evento_id, nome, tipo, tamanho, conteudo, url, enviado_em)
               VALUES (?, 'prova.pdf', 'application/pdf', 5, ?, NULL, '2026-08-29')""",
            (evento_id, b"12345"),
        )
    agenda.anexar_link(evento_id, "https://exemplo.com/slides")

    anexos = agenda.listar_anexos(evento_id)
    assert [a["eh_link"] for a in anexos] == [False, True]
    assert anexos[0]["url"] is None
    assert anexos[1]["url"] == "https://exemplo.com/slides"


def test_apagar_evento_leva_os_links_junto():
    evento_id = _criar_evento_simples()
    agenda.anexar_link(evento_id, "https://exemplo.com/slides")

    assert agenda.apagar_evento(evento_id) is True
    with get_connection() as conn:
        sobrou = conn.execute(
            "SELECT COUNT(*) AS n FROM agenda_anexos WHERE evento_id = ?",
            (evento_id,),
        ).fetchone()["n"]
    assert sobrou == 0


# --- as rotas HTTP dos anexos ----------------------------------------------
#
# Chave de API: as rotas exigem X-API-Key, entao o cliente precisa mandar uma.
# Mesmo padrao de tests/test_api.py — trocar API_KEY por uma conhecida e passar
# o header em toda chamada.

CHAVE_TESTE = "chave-de-teste"
HEADERS = {"X-API-Key": CHAVE_TESTE}


@pytest.fixture
def cliente(monkeypatch):
    from fastapi.testclient import TestClient

    import cupcam.web.api as api

    monkeypatch.setattr(api, "API_KEY", CHAVE_TESTE)
    return TestClient(api.app)


def test_rota_de_link_cria_e_aparece_na_listagem(cliente):
    evento_id = _criar_evento_simples()

    resposta = cliente.post(
        f"/agenda/eventos/{evento_id}/links",
        json={"url": "https://exemplo.com/slides", "nome": "slides"},
        headers=HEADERS,
    )
    assert resposta.status_code == 201, resposta.text

    listagem = cliente.get(f"/agenda/eventos/{evento_id}/anexos", headers=HEADERS)
    assert listagem.status_code == 200
    (anexo,) = listagem.json()
    assert anexo["eh_link"] is True
    assert anexo["url"] == "https://exemplo.com/slides"


def test_rota_de_link_recusa_esquema_perigoso_com_422(cliente):
    evento_id = _criar_evento_simples()
    resposta = cliente.post(
        f"/agenda/eventos/{evento_id}/links",
        json={"url": "javascript:alert(1)"},
        headers=HEADERS,
    )
    assert resposta.status_code == 422


def test_rota_de_link_em_evento_inexistente_da_404(cliente):
    resposta = cliente.post(
        "/agenda/eventos/9999/links",
        json={"url": "https://exemplo.com"},
        headers=HEADERS,
    )
    assert resposta.status_code == 404


def test_baixar_um_anexo_que_e_link_da_409_e_nao_404(cliente):
    """404 mentiria que o anexo nao existe; ele existe, so' nao tem bytes."""
    evento_id = _criar_evento_simples()
    criado = cliente.post(
        f"/agenda/eventos/{evento_id}/links",
        json={"url": "https://exemplo.com/s"},
        headers=HEADERS,
    )
    anexo_id = criado.json()["id"]

    resposta = cliente.get(f"/agenda/anexos/{anexo_id}", headers=HEADERS)
    assert resposta.status_code == 409


def test_listar_anexos_de_evento_inexistente_da_404(cliente):
    resposta = cliente.get("/agenda/eventos/9999/anexos", headers=HEADERS)
    assert resposta.status_code == 404
