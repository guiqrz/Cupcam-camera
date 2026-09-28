"""Roda descer -> aula simulada -> subir contra um Turso de TESTE e confere.

    py -m tools.validar_sync_turso

A suite roda contra SQLite em memoria. Ela ja' mentiu duas vezes sobre o Turso
(PRAGMA proibido, UNIQUE na primeira execucao real). Este roteiro e' a prova
que falta, num banco separado — NUNCA o de producao. Tres guards independentes
protegem a producao antes de qualquer DELETE:

0. Recusa se a URL de teste tiver "@" (userinfo, tipo "user@host"). Userinfo
   nao tem uso legitimo aqui e ja' foi usado pra escapar do guard 1: um host
   tipo "teste@cupcam-prod.turso.io" contem a palavra "teste" (passaria o
   guard 2) e e' string diferente da URL de producao (passaria uma comparacao
   ingenua) — mas continua sendo o MESMO banco.
1. Compara o HOST — de verdade, via `urlsplit(...).hostname`, que descarta
   userinfo e porta e ja' devolve em minusculas — da URL de teste com o de
   CUPCAM_TURSO_URL. O mesmo banco Turso e' alcancavel como "libsql://HOST",
   "https://HOST", com ou sem porta, com ou sem barra final, em qualquer
   capitalizacao — todas essas variantes tem que cair no mesmo host. Fail
   CLOSED: se nao der pra identificar o host de producao (variavel vazia OU
   fora do formato libsql://...), o script RECUSA em vez de pular a
   comparacao — nao da' pra provar que teste != producao sem saber qual e' a
   producao. A versao anterior desligava este guard nesse caso (fail OPEN) e
   um CUPCAM_TURSO_URL vazio ou schemeless deixava passar um host de teste
   igual ao de producao sem nenhum aviso.
2. Exige que o host de teste contenha a substring "teste" (o plano pede pra
   nomear o banco "cupcam-teste"). Guard independente do 1: pega o caso de
   uma URL de teste mal configurada que nem e' de producao, mas tambem nao e'
   claramente um banco de teste.

`_host` so' aceita esquema libsql/https/wss/http; qualquer outra coisa
(sem esquema, esquema desconhecido, ou host vazio mesmo com esquema valido —
ex.: "libsql://") devolve "" e cai no guard de host vazio. NAO ha fallback
schemeless: uma URL sem "://" nunca e' tratada como se tivesse host, porque
"cupcam-teste.turso.io" sozinho (sem esquema) e' host None pro urlsplit, e
tratar esse caso como valido foi outro jeito de escapar do guard 1 (um host
mal-formado que o script assumia igual ao dele mesmo).

Depois dos guards e do roteiro basico, roda tambem (revisao final, F7):
- o ligar da camera com uma aula que ja' subiu e ganhou conteudo depois;
- uma medicao de tempo com volume realista (200 sessoes x 30 de chamada,
  semeadas pelo lado local), imprimindo quanto levam subir(None) e descer.

Precisa de CUPCAM_TURSO_TESTE_URL e CUPCAM_TURSO_TESTE_TOKEN no ambiente.
APAGA o conteudo do banco de teste no comeco.
"""

import datetime
import os
import sqlite3
import time
from urllib.parse import urlsplit

from cupcam.persistencia import banco
from cupcam.persistencia.sincronizacao import preparar_banco_na_nuvem
from cupcam.persistencia.sincronizacao.descida import descer
from cupcam.persistencia.sincronizacao.subida import subir
from cupcam.persistencia.sincronizacao.tabelas import ORDEM_PAI_FILHO

_ESQUEMAS_ACEITOS = ("libsql", "https", "wss", "http")


def _conferir(descricao, ok):
    print("  {} {}".format("ok  " if ok else "FALHOU", descricao))
    return ok


def _host(url):
    """Devolve o host (sem userinfo, sem porta, minusculas) de uma URL do Turso.

    So' reconhece esquema em _ESQUEMAS_ACEITOS; qualquer outra coisa (sem
    esquema, esquema desconhecido, ou host vazio) devolve "". `.hostname` (ao
    contrario de `.netloc`) ja' descarta "usuario@" e ":porta" sozinho — e' o
    que fecha o desvio por userinfo/porta que passava pela comparacao com
    `.netloc` ou com string exata. O ponto final de FQDN tambem sai.
    """
    url = (url or "").strip()
    if not url:
        return ""
    partes = urlsplit(url)
    if partes.scheme not in _ESQUEMAS_ACEITOS:
        return ""
    # rstrip("."): "HOST." (FQDN com ponto final) resolve pro MESMO banco, e
    # sem isto passava pelo guard 1 como host diferente (revisao final, F7).
    return (partes.hostname or "").lower().rstrip(".")


def main():
    url = os.environ.get("CUPCAM_TURSO_TESTE_URL", "").strip()
    token = os.environ.get("CUPCAM_TURSO_TESTE_TOKEN", "").strip()
    if not url:
        print("Defina CUPCAM_TURSO_TESTE_URL e CUPCAM_TURSO_TESTE_TOKEN.")
        return 2

    # Guard 0: userinfo nao tem uso legitimo aqui — so' serviu pra escapar
    # dos guards 1 e 2 ao mesmo tempo (ver docstring do modulo).
    if "@" in url:
        print("RECUSADO: a URL de teste nao pode conter '@' (userinfo).")
        return 2

    host_teste = _host(url)
    if not host_teste:
        print("RECUSADO: nao foi possivel identificar o host da URL de teste.")
        return 2

    # Guard 1: mesmo host da producao, disfarcado de esquema/porta/barra/capitalizacao.
    # Fail CLOSED: producao vazia ou mal formada NAO desliga o guard, recusa.
    host_producao = _host(os.environ.get("CUPCAM_TURSO_URL", ""))
    if not host_producao:
        print(
            "RECUSADO: nao consegui identificar o host de producao "
            "(CUPCAM_TURSO_URL vazia ou fora do formato libsql://...) — sem ele "
            "nao da' pra garantir que o banco de teste nao e' o de producao."
        )
        return 2
    if host_teste == host_producao:
        print("RECUSADO: o host de teste e' o mesmo de producao.")
        return 2

    # Guard 2: independente do 1 — host de teste precisa se anunciar como tal.
    if "teste" not in host_teste:
        print(
            "RECUSADO: o host de teste precisa conter 'teste' no nome "
            "(ex.: cupcam-teste-SEU-USUARIO.turso.io)."
        )
        return 2

    print("Banco de TESTE: {} — sera' APAGADO".format(host_teste))

    import turso_serverless

    # Aponta ESTE processo pro banco de teste e cria o schema la'.
    banco.TURSO_URL, banco.TURSO_TOKEN = url, token
    banco._FORCAR_BANCO_LOCAL = False
    banco.esquecer_migracao_aplicada()
    preparar_banco_na_nuvem()

    nuvem = turso_serverless.connect(url, auth_token=token or None)
    for tabela in reversed(ORDEM_PAI_FILHO):
        nuvem.execute('DELETE FROM "{}"'.format(tabela))
    nuvem.execute("DROP TABLE IF EXISTS sincronizacao_marcas")
    nuvem.commit()

    # "O site" grava.
    for sql in (
        "INSERT INTO turmas (id, nome, sala_id) VALUES (1, '8A', 'sala_32A')",
        "INSERT INTO materias (id, nome) VALUES (1, 'Biologia')",
        "INSERT INTO aulas (id, turma_id, materia_id, dia_semana, hora_inicio, hora_fim, plano)"
        " VALUES (1, 1, 1, 1, '14:00', '15:00', '')",
        "INSERT INTO alunos (ra, nome, turma_id) VALUES ('RA1', 'Ana', 1)",
        "INSERT INTO faces_cadastradas (aluno_ra, embedding) VALUES ('RA1', X'01')",
        "INSERT INTO conversas (id, titulo, criada_em, atualizada_em) VALUES (60, 'Prova', 'x', 'x')",
        "INSERT INTO agenda_eventos (turma_id, data, tipo, titulo, criado_em)"
        " VALUES (1, '2026-10-01', 'prova', 'Prova de Biologia', 'x')",
    ):
        nuvem.execute(sql)
    nuvem.commit()

    local = sqlite3.connect(":memory:")
    local.row_factory = sqlite3.Row
    local.execute("PRAGMA foreign_keys = ON")
    banco._migrar_tudo(local)
    local.commit()

    ok = True
    inicio = time.perf_counter()
    descer(local, nuvem)
    print("  descida: {:.2f}s".format(time.perf_counter() - inicio))
    ok &= _conferir("aluno do site chegou no notebook", local.execute("SELECT COUNT(*) FROM faces_cadastradas").fetchone()[0] == 1)

    # "A camera" grava a aula.
    local.execute("INSERT INTO sessoes (id, turma_id, aula_id, iniciada_em) VALUES (1, 1, 1, '2026-09-28 14:00:00')")
    local.execute("INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente, presente) VALUES (1, 'RA1', 1, 1)")
    local.execute(
        "INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame, percentuais_json)"
        " VALUES ('sala_32A', '2026-09-28 14:05:00', 1.0, '{}')"
    )
    local.execute(
        "INSERT INTO conteudos_aula (sessao_id, resumo, fonte, gerado_em) VALUES (1, 'da IA', 'transcricao', 'x')"
    )
    local.commit()

    agora = datetime.datetime.now()
    subir(local, nuvem, [1], agora=agora)
    ok &= _conferir("conversa do site continua na nuvem", nuvem.execute("SELECT COUNT(*) FROM conversas WHERE id = 60").fetchone()[0] == 1)
    ok &= _conferir("prova da agenda continua na nuvem", nuvem.execute("SELECT COUNT(*) FROM agenda_eventos").fetchone()[0] == 1)
    ok &= _conferir("aula subiu", nuvem.execute("SELECT COUNT(*) FROM sessoes WHERE id = 1").fetchone()[0] == 1)

    # "O professor" confirma falta e edita o conteudo no site; o pos_sessao sobe de novo.
    nuvem.execute("UPDATE chamada SET presente = 0, confirmado_professor = 1 WHERE sessao_id = 1")
    nuvem.execute("UPDATE conteudos_aula SET resumo = 'do professor', editado_em = 'y' WHERE sessao_id = 1")
    nuvem.commit()
    subir(local, nuvem, [1], agora=agora)
    ok &= _conferir("confirmacao do professor sobreviveu", nuvem.execute("SELECT presente FROM chamada WHERE sessao_id = 1").fetchone()[0] == 0)
    ok &= _conferir("conteudo editado sobreviveu", nuvem.execute("SELECT resumo FROM conteudos_aula WHERE sessao_id = 1").fetchone()[0] == "do professor")
    ok &= _conferir("chamada nao duplicou", nuvem.execute("SELECT COUNT(*) FROM chamada").fetchone()[0] == 1)

    ok &= _cenario_inicio_da_camera(local, nuvem)
    _medir_volume(local, nuvem)

    print()
    print("TUDO CERTO" if ok else "ALGO FALHOU — nao ligar a camera ainda")
    return 0 if ok else 1


def _cenario_inicio_da_camera(local, nuvem, agora=None):
    """A sequencia do ligar da camera com uma aula que ja' subiu.

    A sessao ja' esta na nuvem, e o pos_sessao gerou o conteudo DEPOIS dessa
    subida (e a subida dele falhou). subir(None) + descer (o que
    _preparar_banco_da_aula faz) tem que deixar o conteudo nos DOIS lados: a
    subida sem ids precisa leva-lo (sessao recente, dentro da janela de 60
    dias), e a descida nao pode apaga-lo do notebook.
    """
    agora = agora or datetime.datetime.now()
    sessao = 2
    local.execute(
        "INSERT INTO sessoes (id, turma_id, aula_id, iniciada_em) VALUES (?, 1, 1, ?)",
        (sessao, (agora - datetime.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")),
    )
    local.execute(
        "INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente, presente) VALUES (?, 'RA1', 1, 1)",
        (sessao,),
    )
    local.commit()
    subir(local, nuvem, [sessao], agora=agora)

    local.execute(
        "INSERT INTO conteudos_aula (sessao_id, resumo, fonte, gerado_em) VALUES (?, 'depois da subida', 'transcricao', 'x')",
        (sessao,),
    )
    local.commit()
    subir(local, nuvem, agora=agora)
    descer(local, nuvem)

    sql = "SELECT resumo FROM conteudos_aula WHERE sessao_id = ?"
    ok = _conferir(
        "ligar a camera: conteudo gerado depois da subida chegou na nuvem",
        (nuvem.execute(sql, (sessao,)).fetchone() or [None])[0] == "depois da subida",
    )
    ok &= _conferir(
        "ligar a camera: conteudo continua no notebook depois da descida",
        (local.execute(sql, (sessao,)).fetchone() or [None])[0] == "depois da subida",
    )
    return ok


# Volume realista pra medir o ligar da camera: um semestre de aulas dentro da
# janela de 60 dias da subida sem ids, com uma turma de 30.
_SESSOES_DO_VOLUME = 200
_ALUNOS_DO_VOLUME = 30
_PRIMEIRA_SESSAO_DO_VOLUME = 1000


def _medir_volume(local, nuvem, agora=None, sessoes=_SESSOES_DO_VOLUME, alunos=_ALUNOS_DO_VOLUME):
    """Semeia pelo lado LOCAL (a camera grava) e cronometra subir(None) e descer.

    Os alunos nascem na nuvem ("o site") e descem, senao a chamada nem subiria.
    Devolve {etapa: segundos}; so' mede, nao reprova — o numero e' pra decidir
    se o ligar da camera ficou lento demais.
    """
    agora = agora or datetime.datetime.now()
    ras = ["VOL{:03d}".format(i) for i in range(alunos)]
    # Um INSERT so': no Turso cada comando e' uma viagem de ~1s.
    nuvem.execute(
        "INSERT INTO alunos (ra, nome, turma_id) VALUES {}".format(
            ", ".join("(?, 'Volume', 1)" for _ in ras)
        ),
        tuple(ras),
    )
    nuvem.commit()
    descer(local, nuvem)

    for n in range(sessoes):
        sessao = _PRIMEIRA_SESSAO_DO_VOLUME + n
        # Espalhadas nos ultimos ~50 dias: todas dentro da janela de 60.
        inicio = agora - datetime.timedelta(days=n % 50, hours=1)
        local.execute(
            "INSERT INTO sessoes (id, turma_id, aula_id, iniciada_em, encerrada_em) VALUES (?, 1, 1, ?, ?)",
            (sessao, inicio.strftime("%Y-%m-%d %H:%M:%S"), inicio.strftime("%Y-%m-%d %H:%M:%S")),
        )
        local.executemany(
            "INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente, presente) VALUES (?, ?, 1, 1)",
            [(sessao, ra) for ra in ras],
        )
    local.commit()

    tempos = {}
    for etapa, rodar in (
        ("subir(None), 1a vez (tudo ausente na nuvem)", lambda: subir(local, nuvem, agora=agora)),
        ("subir(None), de novo (o ligar de todo dia)", lambda: subir(local, nuvem, agora=agora)),
        ("descer", lambda: descer(local, nuvem)),
    ):
        inicio = time.perf_counter()
        rodar()
        tempos[etapa] = time.perf_counter() - inicio
        print("  {} sessoes x {} chamada - {}: {:.2f}s".format(sessoes, alunos, etapa, tempos[etapa]))
    return tempos


if __name__ == "__main__":
    raise SystemExit(main())
