"""Testes da conexao HTTPS reaproveitada com o Turso (cupcam/persistencia/turso_http.py).

Um servidor HTTP local, numa thread, faz o papel do Turso: conta quantas
conexoes TCP chegaram e responde o que o teste mandar. Nada sai da maquina.
"""

import http.server
import json
import threading

import pytest
from turso_serverless.protocol import ProtocolError

from cupcam.persistencia import turso_http
from cupcam.persistencia.turso_http import SessaoReaproveitada


class _TursoDeMentira(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keep-alive, como o Turso de verdade
    conexoes = 0
    requisicoes = []
    status = 200
    corpo = b'{"ok": true}'

    def setup(self):
        type(self).conexoes += 1
        super().setup()

    def do_POST(self):
        tamanho = int(self.headers["Content-Length"])
        type(self).requisicoes.append((self.path, json.loads(self.rfile.read(tamanho)), self.headers.get("Authorization")))
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.corpo)))
        self.end_headers()
        self.wfile.write(self.corpo)

    def log_message(self, *args):
        pass


@pytest.fixture
def servidor():
    _TursoDeMentira.conexoes = 0
    _TursoDeMentira.requisicoes = []
    _TursoDeMentira.status = 200
    _TursoDeMentira.corpo = b'{"ok": true}'
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _TursoDeMentira)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    # Cada teste comeca sem conexao guardada nesta thread.
    turso_http._por_thread.conexoes = {}
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    turso_http._por_thread.conexoes = {}
    srv.shutdown()
    srv.server_close()


def test_varios_comandos_usam_uma_conexao_so(servidor):
    """O defeito do cliente original: uma conexao TCP+TLS por comando."""
    sessao = SessaoReaproveitada(servidor, auth_token="segredo")

    for _ in range(5):
        assert sessao._post("/v3/cursor", {"n": 1}) == b'{"ok": true}'

    assert len(_TursoDeMentira.requisicoes) == 5
    assert _TursoDeMentira.conexoes == 1


def test_sessoes_diferentes_na_mesma_thread_dividem_a_conexao(servidor):
    """Cada `with get_connection()` cria uma sessao nova: e' ai' que estava o
    custo (23 conexoes na tela do relatorio)."""
    for _ in range(3):
        SessaoReaproveitada(servidor)._post("/v3/pipeline", {})

    assert _TursoDeMentira.conexoes == 1


def test_manda_o_corpo_o_caminho_e_a_chave(servidor):
    SessaoReaproveitada(servidor, auth_token="segredo")._post("/v3/cursor", {"baton": None, "x": 1})

    caminho, corpo, autorizacao = _TursoDeMentira.requisicoes[0]
    assert caminho == "/v3/cursor"
    assert corpo == {"baton": None, "x": 1}
    assert autorizacao == "Bearer segredo"


def test_conexao_ociosa_demais_e_trocada_antes_de_usar(servidor, monkeypatch):
    """Evita mandar um POST numa conexao que o servidor ja' pode ter fechado."""
    relogio = {"agora": 1000.0}
    monkeypatch.setattr(turso_http.time, "monotonic", lambda: relogio["agora"])
    sessao = SessaoReaproveitada(servidor)

    sessao._post("/v3/cursor", {})
    relogio["agora"] += turso_http.OCIOSA_MAXIMA_SEGUNDOS + 1
    sessao._post("/v3/cursor", {})

    assert _TursoDeMentira.conexoes == 2


def test_http_diferente_de_200_vira_protocol_error_com_a_mensagem(servidor):
    """Mesmo contrato do _post original."""
    _TursoDeMentira.status = 400
    _TursoDeMentira.corpo = b'{"error": "SQL_PARSE_ERROR: perto de FORM"}'
    sessao = SessaoReaproveitada(servidor)
    sessao._baton = "baton-velho"

    with pytest.raises(ProtocolError, match="HTTP status 400: SQL_PARSE_ERROR"):
        sessao._post("/v3/cursor", {})

    assert sessao._baton is None  # stream descartado, como no original


def test_servidor_fora_do_ar_vira_protocol_error_e_nao_guarda_conexao_quebrada(servidor):
    porta_fechada = "http://127.0.0.1:9"  # porta de descarte, ninguem escuta
    sessao = SessaoReaproveitada(porta_fechada)

    with pytest.raises(ProtocolError, match="failed"):
        sessao._post("/v3/cursor", {})

    assert ("http", "127.0.0.1", 9) not in turso_http._por_thread.conexoes


def test_cada_thread_tem_a_sua_conexao(servidor):
    """A API roda rotas em varias threads; uma HTTPSConnection nao aguenta duas
    requisicoes ao mesmo tempo."""
    SessaoReaproveitada(servidor)._post("/v3/cursor", {})

    def em_outra_thread():
        SessaoReaproveitada(servidor)._post("/v3/cursor", {})

    t = threading.Thread(target=em_outra_thread)
    t.start()
    t.join()

    assert _TursoDeMentira.conexoes == 2
