"""Grava CUPCAM_TURSO_URL e CUPCAM_TURSO_TOKEN de forma PERMANENTE no Windows.

    py -m tools.configurar_turso           grava (pergunta os valores)
    py -m tools.configurar_turso --ver     mostra o que ja' esta gravado
    py -m tools.configurar_turso --apagar  remove as duas variaveis

Sem isto, as variaveis vivem so' na janela do terminal onde foram digitadas:
fechou a janela, a proxima aula nao sincroniza e o site congela na ultima que
subiu. Gravadas no ambiente do USUARIO, valem em qualquer terminal novo, e a
camera as enxerga sem ninguem precisar lembrar de nada.

Usa `setx`, que e' o comando do proprio Windows pra ambiente permanente. Nao
mexe em registro na mao nem exige administrador.

⚠️ O TOKEN E' UMA SENHA. Ele e' lido com getpass (nao aparece na tela nem no
historico do terminal) e nunca e' impresso de volta — `--ver` mostra so' o
tamanho e os ultimos 4 caracteres, o suficiente pra conferir que e' o certo sem
expor o valor.
"""

import getpass
import os
import subprocess
import sys

VARIAVEIS = ("CUPCAM_TURSO_URL", "CUPCAM_TURSO_TOKEN")


def _gravar(nome, valor):
    """Grava a variavel no ambiente do usuario, de forma permanente.

    `setx` some do PATH em alguns terminais, entao a chamada vai pelo cmd. O
    valor viaja como argumento (nunca interpolado no texto do comando) pra um
    token com caracteres especiais nao virar sintaxe de shell.
    """
    resultado = subprocess.run(
        ["cmd", "/c", "setx", nome, valor],
        capture_output=True,
        text=True,
    )
    if resultado.returncode != 0:
        raise RuntimeError(resultado.stderr.strip() or "setx falhou")


def _ler_gravada(nome):
    """Le a variavel do ambiente do usuario, nao da sessao atual.

    A diferenca importa: a sessao pode ter um valor temporario que nao esta
    gravado em lugar nenhum, e e' justamente isso que queremos flagrar.
    """
    resultado = subprocess.run(
        [
            "reg",
            "query",
            "HKCU\\Environment",
            "/v",
            nome,
        ],
        capture_output=True,
        text=True,
    )
    if resultado.returncode != 0:
        return None
    for linha in resultado.stdout.splitlines():
        if nome in linha:
            partes = linha.split(None, 2)
            if len(partes) == 3:
                return partes[2].strip()
    return None


def _mascarar(valor):
    if not valor:
        return "(vazio)"
    if len(valor) <= 8:
        return "*" * len(valor)
    return "{} caracteres, terminando em ...{}".format(len(valor), valor[-4:])


def _ver():
    print()
    print("  O QUE ESTA GRAVADO PERMANENTEMENTE")
    print("  " + "-" * 52)
    for nome in VARIAVEIS:
        valor = _ler_gravada(nome)
        if valor is None:
            print("  {:<22} (nao gravada)".format(nome))
        elif nome.endswith("TOKEN"):
            print("  {:<22} {}".format(nome, _mascarar(valor)))
        else:
            print("  {:<22} {}".format(nome, valor))
    print()
    faltando = [n for n in VARIAVEIS if _ler_gravada(n) is None]
    if faltando:
        print("  Falta gravar: {}".format(", ".join(faltando)))
        print("  Rode sem argumento pra gravar.")
    else:
        print("  Tudo gravado. Qualquer terminal NOVO ja' enxerga.")


def _apagar():
    for nome in VARIAVEIS:
        subprocess.run(
            ["reg", "delete", "HKCU\\Environment", "/v", nome, "/f"],
            capture_output=True,
            text=True,
        )
    print()
    print("  Variaveis removidas. A camera volta a gravar so' no arquivo local.")
    print("  Terminais JA ABERTOS ainda tem o valor antigo ate' serem fechados.")


def _perguntar():
    print()
    print("  Os dois valores estao no painel do Turso, em Connect / Connection details.")
    print()

    url_atual = _ler_gravada("CUPCAM_TURSO_URL") or os.environ.get("CUPCAM_TURSO_URL", "")
    if url_atual:
        print("  URL atual: {}".format(url_atual))
        resposta = input("  Manter esta URL? [S/n] ").strip().lower()
        url = url_atual if resposta in ("", "s", "sim") else ""
    else:
        url = ""

    while not url:
        url = input("  Cole a URL (libsql://...): ").strip()
        if url and not url.startswith("libsql://"):
            print("  A URL do Turso comeca com libsql:// — confira e cole de novo.")
            url = ""

    print()
    print("  Agora o token. Ele NAO vai aparecer na tela enquanto voce cola —")
    print("  isso e' proposital, e' uma senha. Cole e aperte Enter.")
    token = getpass.getpass("  Token: ").strip()
    while not token:
        print("  Token vazio. Sem ele a conexao e' recusada.")
        token = getpass.getpass("  Token: ").strip()

    return url, token


def main(argumentos):
    if sys.platform != "win32":
        print("Este script usa setx, que so' existe no Windows.")
        return 2

    if "--ver" in argumentos:
        _ver()
        return 0

    if "--apagar" in argumentos:
        _apagar()
        return 0

    url, token = _perguntar()

    print()
    print("  Gravando...")
    try:
        _gravar("CUPCAM_TURSO_URL", url)
        _gravar("CUPCAM_TURSO_TOKEN", token)
    except RuntimeError as erro:
        print("  FALHOU: {}".format(erro))
        return 1

    print("  Gravado.")
    print()
    print("  ⚠️ ESTE terminal ainda nao enxerga o que acabou de ser gravado —")
    print("     o Windows so' passa o ambiente pros processos que nascem depois.")
    print("     FECHE esta janela e abra outra pra testar:")
    print()
    print("       py -m tools.testar_turso")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
