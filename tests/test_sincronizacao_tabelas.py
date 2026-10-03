import pytest

from apoio_sincronizacao import banco_completo
from cupcam.persistencia.sincronizacao.erros import ErroDeSincronizacao
from cupcam.persistencia.sincronizacao.tabelas import (
    ORDEM_PAI_FILHO,
    TABELAS_COM_ARQUIVO,
    TABELAS_DA_AULA,
    TABELAS_DE_DONO_DUPLO,
    TABELAS_DO_SITE,
    TABELAS_SO_DA_NUVEM,
    colunas_da_tabela,
    recusar_tabela_so_da_nuvem,
    verificar_cobertura_das_tabelas,
)


def test_toda_tabela_do_schema_completo_tem_dono():
    """Tabela sem grupo nao anda em sentido nenhum — e ninguem fica sabendo."""
    conn = banco_completo()
    assert verificar_cobertura_das_tabelas(conn) == []


def test_cobertura_acusa_tabela_nova_esquecida():
    conn = banco_completo()
    conn.execute("CREATE TABLE tabela_nova_esquecida (id INTEGER PRIMARY KEY)")
    assert verificar_cobertura_das_tabelas(conn) == ["tabela_nova_esquecida"]


def test_os_grupos_nao_se_sobrepoem():
    grupos = [set(TABELAS_DO_SITE), set(TABELAS_DE_DONO_DUPLO), set(TABELAS_DA_AULA), set(TABELAS_SO_DA_NUVEM)]
    todas = [t for g in grupos for t in g]
    assert len(todas) == len(set(todas))
    assert TABELAS_COM_ARQUIVO <= set(TABELAS_DO_SITE)


def test_a_ordem_respeita_as_chaves_estrangeiras():
    conn = banco_completo()
    posicao = {tabela: i for i, tabela in enumerate(ORDEM_PAI_FILHO)}
    for tabela in ORDEM_PAI_FILHO:
        for fk in conn.execute('PRAGMA foreign_key_list("{}")'.format(tabela)):
            pai = fk[2]
            assert posicao[pai] < posicao[tabela], "{} vem antes de {}".format(tabela, pai)


def test_tabelas_com_arquivo_tem_id_e_conteudo():
    conn = banco_completo()
    for tabela in TABELAS_COM_ARQUIVO:
        colunas = colunas_da_tabela(conn, tabela)
        assert "id" in colunas and "conteudo" in colunas


@pytest.mark.parametrize("tabela", sorted(TABELAS_SO_DA_NUVEM))
def test_tabela_do_login_e_recusada(tabela):
    with pytest.raises(ErroDeSincronizacao):
        recusar_tabela_so_da_nuvem(tabela)


def test_convites_sao_so_da_nuvem():
    """Convite e' criado e lido so' pela API na nuvem; nunca desce pro notebook."""
    assert "convites" in TABELAS_SO_DA_NUVEM
    assert "convites" not in ORDEM_PAI_FILHO
