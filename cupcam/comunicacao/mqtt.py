import json
import logging

import paho.mqtt.client as mqtt

from cupcam.config import MQTT_HOST, MQTT_PORT, MQTT_QOS, SALA_ID

logger = logging.getLogger(__name__)


class CupcamMQTT:
    """Publicador MQTT do CUPCAM.

    O SQLite e' sempre a fonte de verdade; o MQTT e' so o canal de tempo real
    pro site. Se o broker estiver ausente, o sistema continua rodando
    normalmente — publicar() vira um no-op silencioso.
    """

    def __init__(self):
        self._conectado = False
        self._client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"cupcam-{SALA_ID}",
        )
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.will_set(
            f"cupcam/{SALA_ID}/status",
            json.dumps({"status": "offline"}),
            qos=MQTT_QOS,
            retain=True,
        )

    def _on_connect(self, client, userdata, connect_flags, reason_code, properties):
        if reason_code.is_failure:
            logger.warning("MQTT falha na conexao: %s", reason_code)
            return
        self._conectado = True
        logger.info("MQTT conectado ao broker")
        self.publicar("status", {"status": "online"}, retain=True)

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties):
        self._conectado = False
        if reason_code.is_failure:
            logger.warning("MQTT desconectado inesperadamente, tentando reconectar...")

    def conectar(self):
        """Tenta conectar. Devolve False sem lancar excecao se o broker estiver ausente."""
        try:
            self._client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
            self._client.loop_start()
            return True
        except OSError:
            logger.warning("Broker MQTT indisponivel — sistema continua sem MQTT")
            return False

    def publicar(self, tipo, dados, retain=False):
        """Publica dados em JSON no topico cupcam/{SALA_ID}/{tipo}. Silencioso se nao conectado."""
        if not self._conectado:
            return
        topico = f"cupcam/{SALA_ID}/{tipo}"
        try:
            self._client.publish(topico, json.dumps(dados, ensure_ascii=False), qos=MQTT_QOS, retain=retain)
        except Exception:
            logger.debug("Falha ao publicar no topico %s", topico)

    def desconectar(self):
        self._client.loop_stop()
        self._client.disconnect()
