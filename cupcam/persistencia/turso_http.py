"""Conexao HTTPS REAPROVEITADA com o Turso (keep-alive).

POR QUE (achado em 28/09/2026 lendo o `turso_serverless` 0.1.0): o cliente faz
`urllib.request.urlopen` a CADA comando SQL. urlopen nao reaproveita conexao,
entao todo `.execute()` paga TCP + TLS + requisicao, e o `close()` da conexao
paga mais um. Era o "abrir a conexao e' ~46% do custo" medido em 06/09 — so'
que por COMANDO, nao por conexao. A tela do relatorio de uma aula abre 23
conexoes com varios comandos cada: dezenas de handshakes por tela.

Aqui a sessao do proprio cliente ganha um `_post` que guarda UMA conexao
HTTPS por thread (e por servidor) e a reusa. Tudo o mais — protocolo, baton,
transacao, erros — continua sendo o codigo do `turso_serverless`.

Por thread: a API roda as rotas sincronas num pool de threads, e um
http.client.HTTPSConnection nao aguenta duas requisicoes ao mesmo tempo.

SEM reenvio automatico, igual ao cliente original ("o driver nunca reenvia
sozinho"): um POST pode ser uma escrita, e reenviar as cegas poderia gravar
duas vezes. O risco que o keep-alive cria — o servidor fechar a conexao ociosa
bem na hora do envio — e' evitado descartando a conexao parada ha mais de
OCIOSA_MAXIMA_SEGUNDOS antes de usar.
"""

import http.client
import json
import threading
import time
import urllib.parse

from turso_serverless.protocol import ProtocolError
from turso_serverless.session import Session

# Conexao parada ha mais tempo que isto e' trocada por uma nova ANTES do envio.
# Servidores HTTP costumam fechar keep-alive ocioso entre 5 e 60 s; 4 s fica
# abaixo de todos eles, e dentro de uma tela as consultas saem em milissegundos.
OCIOSA_MAXIMA_SEGUNDOS = 4.0
TEMPO_LIMITE_SEGUNDOS = 30.0

_por_thread = threading.local()


def _conexao_da_thread(esquema, host, porta):
    """Devolve a conexao guardada desta thread pra esse servidor, ou uma nova."""
    conexoes = getattr(_por_thread, "conexoes", None)
    if conexoes is None:
        conexoes = _por_thread.conexoes = {}

    chave = (esquema, host, porta)
    guardada = conexoes.get(chave)
    agora = time.monotonic()
    if guardada is not None:
        conexao, ultimo_uso = guardada
        if agora - ultimo_uso <= OCIOSA_MAXIMA_SEGUNDOS:
            return conexao
        conexao.close()

    classe = http.client.HTTPSConnection if esquema == "https" else http.client.HTTPConnection
    conexao = classe(host, porta, timeout=TEMPO_LIMITE_SEGUNDOS)
    conexoes[chave] = (conexao, agora)
    return conexao


def _marcar_uso(esquema, host, porta):
    conexoes = _por_thread.conexoes
    conexao, _ = conexoes[(esquema, host, porta)]
    conexoes[(esquema, host, porta)] = (conexao, time.monotonic())


def _descartar(esquema, host, porta):
    guardada = getattr(_por_thread, "conexoes", {}).pop((esquema, host, porta), None)
    if guardada is not None:
        guardada[0].close()


def _mensagem_de_erro(bruto):
    """Mesma extracao de mensagem que o `_post` original faz num HTTP != 200."""
    try:
        corpo = json.loads(bruto)
    except ValueError:
        return None
    if isinstance(corpo, dict):
        for chave in ("error", "message"):
            if isinstance(corpo.get(chave), str):
                return corpo[chave]
    return None


class SessaoReaproveitada(Session):
    """Session do turso_serverless com a conexao HTTPS reaproveitada."""

    def _post(self, path, body):
        url = f"{self._base_url}{path}"
        partes = urllib.parse.urlsplit(url)
        esquema = partes.scheme
        host = partes.hostname
        porta = partes.port or (443 if esquema == "https" else 80)
        alvo = partes.path + (f"?{partes.query}" if partes.query else "")
        # allow_nan=False pelo mesmo motivo do original: NaN/Infinity nao sao
        # JSON valido e nao podem sair do cliente.
        dados = json.dumps(body, allow_nan=False).encode("utf-8")

        try:
            conexao = _conexao_da_thread(esquema, host, porta)
            conexao.request("POST", alvo, body=dados, headers=self._headers())
            resposta = conexao.getresponse()
            bruto = resposta.read()
        except (http.client.HTTPException, OSError) as erro:
            # Conexao num estado desconhecido: joga fora. A proxima requisicao
            # abre outra — e, como no original, esta falha sobe pra quem chamou.
            _descartar(esquema, host, porta)
            self._reset_stream()
            raise ProtocolError(f"request to {url} failed: {erro!r}") from None

        if resposta.will_close:
            _descartar(esquema, host, porta)
        else:
            _marcar_uso(esquema, host, porta)

        if resposta.status != 200:
            self._reset_stream()
            mensagem = _mensagem_de_erro(bruto.decode("utf-8", errors="replace"))
            if mensagem is not None:
                raise ProtocolError(f"HTTP status {resposta.status}: {mensagem}") from None
            raise ProtocolError(f"HTTP status {resposta.status}") from None
        return bruto
