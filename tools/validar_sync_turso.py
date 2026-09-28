"""Roda descer -> aula simulada -> subir contra um Turso de TESTE e confere.

    py -m tools.validar_sync_turso

A suite roda contra SQLite em memoria. Ela ja' mentiu duas vezes sobre o Turso
(PRAGMA proibido, UNIQUE na primeira execucao real). Este roteiro e' a prova
que falta, num banco separado — NUNCA o de producao. Dois guards independentes
protegem a producao antes de qualquer DELETE:

1. Compara o HOST (nao a string inteira) da URL de teste com o de
   CUPCAM_TURSO_URL. O mesmo banco Turso e' alcancavel como "libsql://HOST",
   "https://HOST", com ou sem barra final, em qualquer capitalizacao — uma
   dessas variantes passava incolume pela comparacao de string exata antiga.
2. Exige que o host de teste contenha a substring "teste" (o plano pede pra
   nomear o banco "cupcam-teste"). Guard independente do primeiro: pega o
   caso de uma URL de teste mal configurada que nem e' de producao, mas
   tambem nao e' claramente um banco de teste.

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


def _conferir(descricao, ok):
    print("  {} {}".format("ok  " if ok else "FALHOU", descricao))
    return ok


def _host(url):
    """Devolve o host em minusculas de uma URL do Turso, ou "" se vazia.

    Aceita URL com ou sem esquema (libsql://, https://): com esquema,
    urlsplit ja' separa o host em netloc; sem esquema, netloc fica vazio e
    usamos o trecho antes da primeira barra. E' o que deixa "libsql://HOST" e
    "https://host/" reconhecidos como o MESMO banco na comparacao do guard 1.
    """
    url = (url or "").strip()
    if not url:
        return ""
    partes = urlsplit(url)
    host = partes.netloc if partes.netloc else url.split("/", 1)[0]
    return host.lower()


def main():
    url = os.environ.get("CUPCAM_TURSO_TESTE_URL", "").strip()
    token = os.environ.get("CUPCAM_TURSO_TESTE_TOKEN", "").strip()
    if not url:
        print("Defina CUPCAM_TURSO_TESTE_URL e CUPCAM_TURSO_TESTE_TOKEN.")
        return 2

    host_teste = _host(url)
    if not host_teste:
        print("RECUSADO: nao foi possivel identificar o host da URL de teste.")
        return 2

    # Guard 1: mesmo host da producao, disfarcado de esquema/barra/capitalizacao.
    url_producao = os.environ.get("CUPCAM_TURSO_URL", "").strip()
    if url_producao and host_teste == _host(url_producao):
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

    print()
    print("TUDO CERTO" if ok else "ALGO FALHOU — nao ligar a camera ainda")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
