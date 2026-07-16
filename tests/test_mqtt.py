import json

import pytest

import cupcam.comunicacao.mqtt as mqtt_mod
from cupcam.config import SALA_ID


class ClienteFalso:
    """Substitui paho.mqtt.client.Client — testes nao devem depender de broker real."""

    def __init__(self, callback_api_version=None, client_id=None):
        self.callback_api_version = callback_api_version
        self.client_id = client_id
        self.on_connect = None
        self.on_disconnect = None
        self.will_topico = None
        self.will_payload = None
        self.loop_iniciado = False
        self.loop_parado = False
        self.desconectado = False
        self.publicacoes = []  # lista de (topico, payload, qos, retain)
        self.levantar_em_connect = None

    def will_set(self, topic, payload, qos=0, retain=False):
        self.will_topico = topic
        self.will_payload = payload

    def connect(self, host, port, keepalive=60):
        if self.levantar_em_connect:
            raise self.levantar_em_connect

    def loop_start(self):
        self.loop_iniciado = True

    def loop_stop(self):
        self.loop_parado = True

    def disconnect(self):
        self.desconectado = True

    def publish(self, topic, payload, qos=0, retain=False):
        self.publicacoes.append((topic, payload, qos, retain))


class ReasonCodeFalso:
    def __init__(self, is_failure=False):
        self.is_failure = is_failure


@pytest.fixture
def cliente_falso(monkeypatch):
    """Troca mqtt.Client (dentro do modulo cupcam.comunicacao.mqtt) pelo fake acima."""
    instancias = []

    def fabrica(callback_api_version=None, client_id=None):
        cliente = ClienteFalso(callback_api_version=callback_api_version, client_id=client_id)
        instancias.append(cliente)
        return cliente

    monkeypatch.setattr(mqtt_mod.mqtt, "Client", fabrica)
    yield instancias


def test_will_set_configurado_no_topico_status(cliente_falso):
    mqtt_mod.CupcamMQTT()
    cliente = cliente_falso[0]

    assert cliente.will_topico == f"cupcam/{SALA_ID}/status"
    assert json.loads(cliente.will_payload) == {"status": "offline"}


def test_conectar_devolve_false_se_broker_indisponivel(cliente_falso):
    bus = mqtt_mod.CupcamMQTT()
    cliente_falso[0].levantar_em_connect = ConnectionRefusedError()

    assert bus.conectar() is False


def test_conectar_devolve_true_e_inicia_loop_quando_broker_disponivel(cliente_falso):
    bus = mqtt_mod.CupcamMQTT()

    assert bus.conectar() is True
    assert cliente_falso[0].loop_iniciado is True


def test_publicar_nao_faz_nada_se_nao_conectado(cliente_falso):
    bus = mqtt_mod.CupcamMQTT()

    bus.publicar("engajamento", {"atento": 0.5})

    assert cliente_falso[0].publicacoes == []


def test_on_connect_sucesso_marca_conectado_e_publica_status_online(cliente_falso):
    bus = mqtt_mod.CupcamMQTT()
    cliente = cliente_falso[0]

    cliente.on_connect(cliente, None, None, ReasonCodeFalso(is_failure=False), None)

    assert bus._conectado is True
    topico, payload, qos, retain = cliente.publicacoes[0]
    assert topico == f"cupcam/{SALA_ID}/status"
    assert json.loads(payload) == {"status": "online"}
    assert retain is True


def test_on_connect_falha_nao_marca_conectado_nem_publica(cliente_falso):
    bus = mqtt_mod.CupcamMQTT()
    cliente = cliente_falso[0]

    cliente.on_connect(cliente, None, None, ReasonCodeFalso(is_failure=True), None)

    assert bus._conectado is False
    assert cliente.publicacoes == []


def test_publicar_envia_json_no_topico_correto_quando_conectado(cliente_falso):
    bus = mqtt_mod.CupcamMQTT()
    cliente = cliente_falso[0]
    cliente.on_connect(cliente, None, None, ReasonCodeFalso(is_failure=False), None)
    cliente.publicacoes.clear()  # remove o "status online" publicado no connect

    bus.publicar("engajamento", {"atento": 0.7}, retain=False)

    topico, payload, qos, retain = cliente.publicacoes[0]
    assert topico == f"cupcam/{SALA_ID}/engajamento"
    assert json.loads(payload) == {"atento": 0.7}
    assert qos == 1
    assert retain is False


def test_on_disconnect_inesperado_marca_desconectado(cliente_falso):
    bus = mqtt_mod.CupcamMQTT()
    cliente = cliente_falso[0]
    cliente.on_connect(cliente, None, None, ReasonCodeFalso(is_failure=False), None)

    cliente.on_disconnect(cliente, None, None, ReasonCodeFalso(is_failure=True), None)

    assert bus._conectado is False


def test_desconectar_para_o_loop_e_desconecta(cliente_falso):
    bus = mqtt_mod.CupcamMQTT()

    bus.desconectar()

    assert cliente_falso[0].loop_parado is True
    assert cliente_falso[0].desconectado is True
