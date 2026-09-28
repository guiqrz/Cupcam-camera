"""Sincronizacao notebook <-> Turso. Ver spec 2026-09-27-sync-sem-apagar-a-nuvem.

TRANSICAO: ate' a Task 5 do plano, este pacote re-exporta o codigo antigo
(_legado.py) pra main.py, pos_sessao.py e tools continuarem funcionando.
"""

from cupcam.persistencia.sincronizacao._legado import (  # noqa: F401
    ORDEM_DAS_TABELAS,
    TABELAS_INCREMENTAIS,
    TABELAS_SO_DA_NUVEM,
    ErroDeSincronizacao,
    _Acumulador,
    _escrever_tabela,
    _limpar_tabelas,
    preparar_banco_na_nuvem,
    sincronizar,
    sincronizar_sem_falhar,
    verificar_cobertura_das_tabelas,
)
