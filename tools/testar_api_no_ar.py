"""Confere que a API hospedada responde e esta lendo o banco da nuvem.

    py -m tools.testar_api_no_ar https://cupcam-api.onrender.com

A chave e' lida com getpass (nao aparece na tela nem no historico do terminal) —
ela e' a senha da API, que serve nome e RA de aluno.

Roda tres checagens: recusa sem chave, aceita com chave, e confere que o dado que
voltou e' do banco real. A primeira pode demorar ~60s se o servico estiver
hibernando (plano gratuito dorme depois de 15 min sem trafego).
"""

import getpass
import json
import sys
import time
import urllib.error
import urllib.request

TEMPO_LIMITE = 120


def _pedir(url, chave=None):
    pedido = urllib.request.Request(url)
    if chave:
        pedido.add_header("X-API-Key", chave)
    inicio = time.monotonic()
    try:
        with urllib.request.urlopen(pedido, timeout=TEMPO_LIMITE) as resposta:
            return resposta.status, resposta.read(), time.monotonic() - inicio
    except urllib.error.HTTPError as erro:
        return erro.code, erro.read(), time.monotonic() - inicio


def main(argumentos):
    if not argumentos:
        print("\n  Uso: py -m tools.testar_api_no_ar https://SEU-SERVICO.onrender.com\n")
        return 1

    base = argumentos[0].rstrip("/")
    print()
    print(f"  Testando {base}")
    print("  " + "-" * 56)

    print("\n  1/3  Recusa sem chave...")
    status, _, segundos = _pedir(f"{base}/turmas")
    if status != 401:
        print(f"       FALHOU: esperava 401, veio {status}")
        print("       A API esta servindo dado de aluno SEM autenticacao.")
        return 1
    print(f"       ok: 401 ({segundos:.1f}s)")

    print("\n  2/3  Aceita com chave (cole a CUPCAM_API_KEY do painel do Render).")
    print("       Ela NAO vai aparecer na tela enquanto voce cola — e' proposital.")
    chave = getpass.getpass("       Chave: ").strip()
    if not chave:
        print("       Chave vazia.")
        return 1

    status, corpo, segundos = _pedir(f"{base}/turmas", chave)
    if status == 401:
        print("       FALHOU: 401 mesmo com a chave. Confira se copiou inteira,")
        print("       sem espaco no comeco ou no fim.")
        return 1
    if status != 200:
        print(f"       FALHOU: HTTP {status}")
        print(f"       {corpo[:300].decode('utf-8', 'replace')}")
        return 1
    print(f"       ok: 200 ({segundos:.1f}s)")

    print("\n  3/3  Conferindo que o dado veio do banco...")
    try:
        dados = json.loads(corpo)
    except json.JSONDecodeError:
        print("       FALHOU: a resposta nao e' JSON.")
        return 1

    turmas = dados if isinstance(dados, list) else dados.get("turmas", [])
    if not turmas:
        print("       A API respondeu, mas nao veio turma nenhuma.")
        print("       Confira CUPCAM_TURSO_URL e CUPCAM_TURSO_TOKEN no Render.")
        return 1

    print(f"       ok: {len(turmas)} turma(s) no banco da nuvem")
    for turma in turmas[:5]:
        nome = turma.get("nome", "?") if isinstance(turma, dict) else str(turma)
        print(f"         - {nome}")
    if len(turmas) > 5:
        print(f"         ... e mais {len(turmas) - 5}")

    print()
    print("  Tudo certo. O site pode apontar pra esta URL.")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
