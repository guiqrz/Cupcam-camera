"""Rotula os recortes da coleta com uma IA multimodal (rota B: destilacao).

POR QUE ESTE SCRIPT EXISTE
--------------------------
O treino de 02/09/2026 caiu pra 81,8%, abaixo dos 83,3% anteriores. A causa foi
MEDIDA e nao e' distancia nem quantidade de dado: cada gravacao ensinou um
"desatento" diferente. A separacao de nariz_y no rotulo "desatento" era 0,730
num arquivo e 0,116 em outro — seis vezes menor. O grupo nao combinou o que a
palavra queria dizer antes de gravar, e o proprio usuario confirmou ("nao
combinamos tao bem, nao me lembro").

Tecla apertada por pessoa cansada, cinco pessoas diferentes, criterio nao
combinado: e' ai que o rotulo se perde. Trocar a fonte do rotulo por uma IA que
aplica O MESMO criterio escrito em todas as imagens ataca a causa, nao o
sintoma.

O QUE ESTE SCRIPT NAO E'
------------------------
Ele NAO roda em producao e NAO vai pra sala de aula. A IA rotula UMA vez, aqui,
offline; o Random Forest aprende com os rotulos; e so' o `.pkl` vai pro sistema.
Nenhuma imagem sai da maquina durante uma aula.

TETO CONHECIDO (medido na analise de 03/09): a destilacao NAO cria classes
novas. O Random Forest so' enxerga 33 pontos de esqueleto, e "conversando" tem
o mesmo esqueleto de "olhando pela janela". Este script melhora a QUALIDADE dos
dois rotulos que ja existem — nao inventa um terceiro.

PRIVACIDADE
-----------
As imagens sao recortes de pessoas e SAEM da maquina, indo pra API do Google.
O cenario autorizado pelo usuario em 03/09/2026 e' especifico: **5 adultos do
grupo do TCC, consentindo, nenhum menor de idade**. Este script recusa rodar
sem uma confirmacao explicita justamente pra nunca ser apontado, por descuido,
pra uma pasta com imagem de sala de aula real.

USO
    set GEMINI_API_KEY=...                  (a chave NUNCA vai no codigo)
    py tools/rotular_com_ia.py tools/coords_pose_fulano.csv
    py tools/rotular_com_ia.py <csv> --limite 20      (teste barato antes)
"""

import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

# O CSV e as imagens que a coleta gravou (tools/collect_data.py com
# CUPCAM_COLETA_SALVAR_IMAGEM=1).
COLUNA_IMAGEM = "imagem"
COLUNA_CLASSE = "classe"

# Modelo verificado contra a API real em 05/09/2026 com foto de verdade.
# gemini-2.5-flash esta MORTO (404 "no longer available to new users"), e
# gemini-3.5-flash devolveu 503 nas duas tentativas daquele dia.
MODELO_PADRAO = "gemini-3.5-flash-lite"

# Os dois unicos rotulos. "usando_celular" NAO entra: quem decide uso de celular
# e' o YOLO, em cupcam/analytics/celular.py — pro esqueleto, "desatento" e
# "usando_celular" sao a mesma postura (medido em 19/08/2026).
ROTULOS_VALIDOS = ("atento", "desatento")

# O criterio que o grupo nao combinou, agora escrito UMA vez e aplicado igual em
# toda imagem. E' o ponto inteiro deste script: o problema medido nao foi falta
# de dado, foi cinco pessoas usando a mesma palavra pra coisas diferentes.
PROMPT = """Voce classifica a POSTURA de uma pessoa numa sala de aula, a partir de um recorte de camera.

Responda com UM destes dois rotulos, e nada mais:

- "atento": tronco voltado para a frente, cabeca erguida ou levemente inclinada
  para baixo como quem le ou escreve na propria mesa. Olhar na direcao da frente
  da sala, do caderno ou do material.

- "desatento": cabeca virada para o lado ou para tras, tronco torcido para longe
  da frente da sala, cabeca apoiada na mao ou deitada na mesa, ou corpo
  claramente recostado para tras sem material em foco.

Regras:
- Escrever ou ler olhando para baixo e ATENTO, nao desatento. Este e' o erro
  mais comum: cabeca baixa sozinha nao significa desatencao.
- Julgue apenas a postura visivel. Nao tente adivinhar intencao.
- Se a imagem estiver cortada, escura ou ambigua demais para decidir, responda
  "indefinido" — um chute vira dado ruim no treino, e dado ruim e' pior que
  dado faltando.

Responda em JSON: {"rotulo": "atento"} — ou "desatento", ou "indefinido"."""


def _obter_chave():
    """A chave do Gemini, do ambiente ou do .env da raiz.

    O resto do projeto carrega o .env pelo cupcam/config.py, e quem roda este
    script espera o mesmo — exigir `set GEMINI_API_KEY` com a chave ja gravada
    no arquivo e' pedir pra pessoa duplicar segredo por engano.

    O ambiente vence o arquivo (`override=False`), mesma regra do config.
    """
    chave = os.environ.get("GEMINI_API_KEY", "").strip()
    if chave:
        return chave
    try:
        from dotenv import load_dotenv

        load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
    except ImportError:
        return ""
    return os.environ.get("GEMINI_API_KEY", "").strip()


def _confirmar_consentimento(quantidade, pasta):
    """Trava humana: sem isso o script nao envia imagem nenhuma.

    Nao e' burocracia. E' o unico ponto do fluxo onde alguem PARA e olha pra que
    pasta esta apontando antes de mandar rosto de gente pra uma API de terceiro.
    """
    print(f"\n{quantidade} imagens de {pasta} serao enviadas para a API do Google.")
    print("Isso so' e' permitido com pessoas ADULTAS que consentiram.")
    print("NUNCA com imagem de sala de aula real ou de menor de idade.")
    resposta = input('Digite "confirmo" para continuar: ').strip().lower()
    return resposta == "confirmo"


def _ler_linhas(csv_path):
    with open(csv_path, newline="", encoding="utf-8") as arquivo:
        return list(csv.DictReader(arquivo))


def _pasta_das_imagens(csv_path):
    """Mesma convencao de tools/collect_data.py."""
    return csv_path.parent / f"{csv_path.stem}_imagens"


# Tentativas por imagem quando a API falha por causa DELA (503 "high demand",
# 429 de cota, queda de rede). Medido na pratica em 06/09/2026: o
# gemini-3.5-flash-lite devolveu 503 logo na primeira imagem.
#
# Sem isto, uma falha no meio de 4.500 imagens abortava a rodada inteira e
# jogava fora todo o trabalho ja' feito — que e' o custo caro aqui, nao a
# chamada em si.
TENTATIVAS_POR_IMAGEM = 3
ESPERA_INICIAL_SEGUNDOS = 2


def _classificar(cliente, tipos, modelo, dados_da_imagem):
    """Uma imagem, um rotulo. Devolve None quando a resposta nao serve.

    JSON pedido no schema (e nao texto livre) porque sao milhares de chamadas:
    resposta em prosa obrigaria a adivinhar o rotulo com regex, e um "acho que
    esta atento" viraria lixo silencioso no CSV de treino.

    Erro da API NAO derruba a rodada: tenta de novo com espera crescente e, se
    nao der, devolve None — a linha fica com o rotulo humano que ja tinha.
    """
    espera = ESPERA_INICIAL_SEGUNDOS
    for tentativa in range(1, TENTATIVAS_POR_IMAGEM + 1):
        try:
            resposta = cliente.models.generate_content(
                model=modelo,
                contents=[
                    PROMPT,
                    tipos.Part.from_bytes(
                        data=dados_da_imagem, mime_type="image/jpeg"
                    ),
                ],
                config={"response_mime_type": "application/json"},
            )
            break
        except Exception as erro:
            if tentativa == TENTATIVAS_POR_IMAGEM:
                print(f"    API falhou {TENTATIVAS_POR_IMAGEM}x: {erro}")
                return None
            # Espera crescente: 503 por demanda alta costuma passar sozinho, e
            # insistir no mesmo ritmo so' piora a fila do outro lado.
            time.sleep(espera)
            espera *= 2

    try:
        rotulo = json.loads(resposta.text)["rotulo"].strip().lower()
    except (json.JSONDecodeError, KeyError, AttributeError, TypeError):
        return None
    # Rotulo fora da lista e' descartado em vez de "corrigido": inventar o que o
    # modelo quis dizer e' exatamente como dado ruim entra sem ninguem ver.
    return rotulo if rotulo in ROTULOS_VALIDOS else None


def rotular(csv_path, modelo=MODELO_PADRAO, limite=None, confirmar=True):
    """Reescreve a coluna `classe` do CSV com o rotulo da IA.

    Grava num arquivo NOVO, com sufixo `_ia`. O CSV original nunca e' tocado:
    se a rotulagem sair ruim, o dado humano continua la' pra comparar — e a
    comparacao entre os dois e' justamente o que diz se valeu a pena.
    """
    csv_path = Path(csv_path)
    if not csv_path.exists():
        raise SystemExit(f"CSV nao encontrado: {csv_path}")

    chave = _obter_chave()
    if not chave:
        raise SystemExit(
            "GEMINI_API_KEY nao encontrada (nem no ambiente, nem no .env da raiz).\n"
            "A chave nunca vai no codigo:\n"
            "  set GEMINI_API_KEY=...   (Windows)"
        )

    linhas = _ler_linhas(csv_path)
    if not linhas:
        raise SystemExit(f"{csv_path} nao tem linha nenhuma.")
    if COLUNA_IMAGEM not in linhas[0]:
        raise SystemExit(
            f"{csv_path} nao tem a coluna '{COLUNA_IMAGEM}'. Este CSV foi gravado\n"
            "antes de 06/09/2026, ou sem CUPCAM_COLETA_SALVAR_IMAGEM=1 — nao ha\n"
            "imagem pra IA olhar. Colete de novo com a gravacao ligada."
        )

    pasta = _pasta_das_imagens(csv_path)
    com_imagem = [linha for linha in linhas if linha[COLUNA_IMAGEM]]
    if limite:
        com_imagem = com_imagem[:limite]
    if not com_imagem:
        raise SystemExit(f"Nenhuma linha de {csv_path} aponta pra uma imagem.")

    if confirmar and not _confirmar_consentimento(len(com_imagem), pasta):
        raise SystemExit("Cancelado — nada foi enviado.")

    from google import genai
    from google.genai import types

    cliente = genai.Client(api_key=chave)

    alvos = {linha[COLUNA_IMAGEM]: linha for linha in com_imagem}
    concordou = divergiu = falhou = 0
    inicio = time.perf_counter()

    for indice, (nome, linha) in enumerate(alvos.items(), start=1):
        caminho = pasta / nome
        if not caminho.exists():
            falhou += 1
            continue

        rotulo = _classificar(cliente, types, modelo, caminho.read_bytes())
        if rotulo is None:
            # Sem rotulo da IA a linha fica com o rotulo HUMANO que ja tinha.
            # Descartar a linha jogaria fora uma pose boa por causa de uma
            # resposta ruim da API.
            falhou += 1
        else:
            if rotulo == linha[COLUNA_CLASSE]:
                concordou += 1
            else:
                divergiu += 1
            linha[COLUNA_CLASSE] = rotulo

        if indice % 25 == 0 or indice == len(alvos):
            decorrido = time.perf_counter() - inicio
            print(
                f"  {indice}/{len(alvos)} — concorda {concordou}, "
                f"diverge {divergiu}, falha {falhou} ({decorrido:.0f}s)"
            )

    saida = csv_path.with_name(f"{csv_path.stem}_ia.csv")
    with open(saida, "w", newline="", encoding="utf-8") as arquivo:
        escritor = csv.DictWriter(arquivo, fieldnames=linhas[0].keys())
        escritor.writeheader()
        escritor.writerows(linhas)

    avaliados = concordou + divergiu
    print(f"\nGravado em {saida}")
    print(f"  concordou com o humano: {concordou}")
    print(f"  divergiu:               {divergiu}")
    print(f"  sem rotulo da IA:       {falhou} (mantiveram o rotulo humano)")
    if avaliados:
        print(f"  concordancia: {100 * concordou / avaliados:.1f}%")
        # A divergencia e' o dado interessante, nao um defeito: era exatamente
        # por nao concordarem no criterio que o treino piorou.
        print(
            "\nDivergencia alta aqui NAO significa que a IA errou — significa que\n"
            "o criterio humano variou. Compare treinando com os dois CSVs."
        )
    return saida


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Rotula os recortes da coleta com IA multimodal (rota B)."
    )
    parser.add_argument("csv", help="CSV gravado por tools/collect_data.py")
    parser.add_argument("--modelo", default=MODELO_PADRAO)
    parser.add_argument(
        "--limite",
        type=int,
        help="rotula so' as N primeiras — use pra testar barato antes de rodar tudo",
    )
    argumentos = parser.parse_args(argv)
    rotular(argumentos.csv, modelo=argumentos.modelo, limite=argumentos.limite)


if __name__ == "__main__":
    sys.exit(main())
