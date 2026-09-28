import pytest

from apoio_sincronizacao import banco_completo
from cupcam.persistencia.sincronizacao.acumulador import Acumulador
from cupcam.persistencia.sincronizacao.engajamento import enfileirar_engajamento


@pytest.fixture
def local():
    conn = banco_completo()
    yield conn
    conn.close()


@pytest.fixture
def nuvem():
    conn = banco_completo()
    yield conn
    conn.close()


def _engajamento(conn, momento):
    conn.execute(
        "INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame,"
        " percentuais_json) VALUES ('sala_32A', ?, 1.0, '{}')",
        ("2026-09-28 14:{}:00".format(momento),),
    )
    conn.commit()


def _subir(local, nuvem):
    acumulador = Acumulador(nuvem)
    enviadas = enfileirar_engajamento(local, nuvem, acumulador)
    acumulador.enviar()
    nuvem.commit()
    return enviadas


def _contar(conn):
    return conn.execute("SELECT COUNT(*) FROM engajamento").fetchone()[0]


def test_sobe_so_as_linhas_novas(local, nuvem):
    """engajamento tinha 4.911 linhas: reenviar todas custava 36,4s por ciclo."""
    _engajamento(local, "05")
    _subir(local, nuvem)
    _engajamento(local, "06")

    assert _subir(local, nuvem) == 1
    assert _contar(nuvem) == 2


def test_linha_antiga_apagada_some_da_nuvem_e_volta_a_ser_incremental(local, nuvem):
    """Privacidade: linha abaixo da marca nunca seria reenviada nem apagada."""
    for momento in ("05", "06", "07"):
        _engajamento(local, momento)
    _subir(local, nuvem)

    local.execute("DELETE FROM engajamento WHERE id = 1")
    local.commit()
    _subir(local, nuvem)
    assert _contar(nuvem) == 2

    _engajamento(local, "08")
    assert _subir(local, nuvem) == 1, "deveria ter voltado ao modo incremental"


def test_nuvem_povoada_sem_marca_nao_duplica(local, nuvem):
    """Regressao 21/08/2026: marca zero nao e' 'espelho vazio', e' 'nao sei nada'."""
    _engajamento(local, "05")
    _subir(local, nuvem)
    nuvem.execute("DROP TABLE sincronizacao_marcas")
    nuvem.commit()

    _subir(local, nuvem)

    assert _contar(nuvem) == 1


def test_nuvem_zerada_reenvia_tudo(local, nuvem):
    _engajamento(local, "05")
    _engajamento(local, "06")
    _subir(local, nuvem)
    nuvem.execute("DELETE FROM engajamento")
    nuvem.execute("DROP TABLE sincronizacao_marcas")
    nuvem.commit()

    _subir(local, nuvem)

    assert _contar(nuvem) == 2


def test_engajamento_tem_id_e_nenhuma_chave_estrangeira(local):
    """As tres exigencias do incremental, verificadas no schema."""
    colunas = local.execute("PRAGMA table_info(engajamento)").fetchall()
    assert [c[1] for c in colunas if c[5]] == ["id"]
    assert not local.execute("PRAGMA foreign_key_list(engajamento)").fetchall()


class _NuvemQueCaiNaLeitura:
    """Rede que cai no meio: o SELECT indicado levanta, o resto passa."""

    def __init__(self, conn, trecho):
        self._conn = conn
        self._trecho = trecho

    def execute(self, sql, parametros=()):
        if self._trecho in sql:
            raise ConnectionError("rede caiu")
        return self._conn.execute(sql, parametros)


@pytest.mark.parametrize("trecho", ["SELECT ultimo_id", "SELECT COUNT"])
def test_rede_caindo_na_leitura_propaga_em_vez_de_refazer_o_espelho(local, nuvem, trecho):
    """Revisao final F4: engolir o erro virava "espelho divergiu" -> DELETE da
    tabela inteira + reenvio completo. Erro de rede tem que subir: a subida
    desfaz e a proxima tenta de novo."""
    _engajamento(local, "05")
    _subir(local, nuvem)
    _engajamento(local, "06")
    acumulador = Acumulador(nuvem)

    with pytest.raises(ConnectionError):
        enfileirar_engajamento(local, _NuvemQueCaiNaLeitura(nuvem, trecho), acumulador)

    nuvem.rollback()
    assert _contar(nuvem) == 1
