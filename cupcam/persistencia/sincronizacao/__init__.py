"""Sincronizacao notebook <-> Turso.

A camera grava no arquivo local (Wi-Fi que oscila durante a aula nao pode
perder dado); o site le e escreve no Turso. Este pacote move o dado entre os
dois, cada tabela pro lado do dono (tabelas.py):

  ligar a camera   -> subir_sem_falhar() (todas) e, se deu certo, descer_sem_falhar()
  fim da aula      -> subir_sem_falhar([sessao_id])
  fim da transcricao -> subir_sem_falhar([sessao_id])

Spec: docs/superpowers/specs/2026-09-27-sync-sem-apagar-a-nuvem-design.md.
Ate' 27/09/2026 era "apaga a nuvem e regrava", e cada aula apagava o que o
site gravou. Esse caminho (sincronizar) foi removido de proposito.
"""

import logging
import sqlite3
import time

from cupcam.persistencia import banco
from cupcam.persistencia.sincronizacao.descida import descer
from cupcam.persistencia.sincronizacao.erros import ErroDeSincronizacao
from cupcam.persistencia.sincronizacao.subida import subir
from cupcam.persistencia.sincronizacao.tabelas import (  # noqa: F401
    TABELAS_SO_DA_NUVEM,
    verificar_cobertura_das_tabelas,
)

logger = logging.getLogger(__name__)

# Fim da aula e transcricao sobem a MESMA sessao com segundos de diferenca, e a
# subida roda numa transacao explicita (BEGIN): o Turso recusa a segunda na
# hora com SQLITE_BUSY em vez de esperar (visto em 28/09/2026, sessao 64). A
# outra transacao termina em segundos, entao esperar e repetir resolve.
_TENTATIVAS_COM_NUVEM_OCUPADA = 3
_ESPERA_BASE_SEGUNDOS = 3


def _nuvem_ocupada(erro):
    texto = str(erro)
    return "SQLITE_BUSY" in texto or "database is locked" in texto


def _abrir_nuvem():
    """Conexao crua com o Turso. Lida na hora, pra valer a trava do conftest."""
    import turso_serverless

    return turso_serverless.connect(banco.TURSO_URL, auth_token=banco.TURSO_TOKEN or None)


def _fechar(*conexoes):
    for conn in conexoes:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def descer_sem_falhar():
    """Traz o cadastro da nuvem pro notebook. Nunca levanta.

    True = desceu. False = tentou e falhou: a aula segue com a copia do
    notebook, e a camera avisa o professor (decisao D2 da spec). None = sem
    nuvem configurada, modo so' local legitimo: nada a avisar.
    """
    if not banco.ha_nuvem():
        return None
    conn_local = conn_nuvem = None
    try:
        conn_local = sqlite3.connect(banco.DB_PATH)
        conn_nuvem = _abrir_nuvem()
        contagem = descer(conn_local, conn_nuvem)
    except Exception as erro:
        logger.warning(
            "[turso] nao deu pra atualizar o cadastro pela nuvem; a aula segue "
            "com a copia do notebook: {!r}".format(erro)
        )
        return False
    finally:
        _fechar(conn_local, conn_nuvem)
    logger.info("[turso] cadastro atualizado pela nuvem: {} linhas".format(sum(contagem.values())))
    return True


def subir_sem_falhar(sessao_ids=None):
    """Sobe sessoes (None = todas; lista = essas + as ausentes na nuvem). Devolve {tabela: linhas}, ou None.

    Nunca levanta: Wi-Fi caindo no fim da aula nao pode derrubar o
    encerramento. A proxima subida leva a sessao como pendente.
    """
    if not banco.ha_nuvem():
        # Em 21/08/2026 isto era um return mudo, e a sessao 59 nunca chegou ao
        # site sem deixar rastro. Aviso mantido.
        logger.warning(
            "[turso] CUPCAM_TURSO_URL nao esta definida neste processo: o banco "
            "ficou SO' NO ARQUIVO LOCAL e a aula nao vai aparecer no site. "
            "Defina a variavel e rode a sincronizacao de novo pra recuperar."
        )
        return None
    for tentativa in range(1, _TENTATIVAS_COM_NUVEM_OCUPADA + 1):
        conn_local = conn_nuvem = None
        try:
            # Somente leitura: subir nunca modifica o banco da camera.
            conn_local = sqlite3.connect("file:{}?mode=ro".format(banco.DB_PATH), uri=True)
            conn_nuvem = _abrir_nuvem()
            return subir(conn_local, conn_nuvem, sessao_ids)
        except Exception as erro:
            if _nuvem_ocupada(erro) and tentativa < _TENTATIVAS_COM_NUVEM_OCUPADA:
                logger.info(
                    "[turso] nuvem ocupada por outra subida; tentando de novo ({}/{})".format(
                        tentativa + 1, _TENTATIVAS_COM_NUVEM_OCUPADA
                    )
                )
            else:
                logger.warning("[turso] subida falhou (a proxima tenta de novo): {}".format(erro))
                return None
        finally:
            _fechar(conn_local, conn_nuvem)
        time.sleep(_ESPERA_BASE_SEGUNDOS * tentativa)
    return None


def preparar_banco_na_nuvem():
    """Cria o schema no Turso. Roda uma vez, antes da primeira sincronizacao.

    Reusa inicializar_banco() de proposito: ele passa por get_connection(), que
    ja' aponta pra nuvem quando CUPCAM_TURSO_URL esta definida. Manter um schema
    separado aqui seria uma segunda fonte da verdade pra divergir da primeira.
    """
    from cupcam.persistencia.banco import inicializar_banco, usando_turso

    # AQUI e' usando_turso de proposito, ao contrario das duas de cima: esta
    # funcao ESCREVE via get_connection(), entao o que importa e' pra onde as
    # escritas correntes vao. Com a trava do banco local ligada, o schema
    # nasceria no arquivo — que e' exatamente o que a mensagem abaixo alerta.
    if not usando_turso():
        raise ErroDeSincronizacao(
            "CUPCAM_TURSO_URL nao esta definida (ou o banco local esta forcado) — "
            "inicializar_banco() criaria o schema no arquivo LOCAL, nao na nuvem."
        )
    # forcar=True porque AS DUAS travas de inicializar_banco erram aqui, e cada
    # uma por seu motivo:
    #
    #   - a de PROCESSO: se algo ja' migrou o banco LOCAL nesta execucao, a
    #     chamada sairia sem fazer nada e o schema nunca nasceria na nuvem;
    #   - a de BANCO (`schema_versao`): sozinha ela ate' acertaria — o destino
    #     recem-criado le' versao 0 e migraria. Mas ela so' e' CONSULTADA depois
    #     da de processo, que ja' teria devolvido antes.
    #
    # forcar=True pula as duas e vai direto criar o schema, que e' o servico
    # desta funcao.
    inicializar_banco(forcar=True)
