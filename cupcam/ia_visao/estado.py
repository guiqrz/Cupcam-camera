"""Quando a IA de visao pode enviar, e o que a janela deve dizer sobre ela.

Logica pura, sem camera nem rede. Le time.monotonic() na hora de cada chamada
(nunca guarda a funcao), pra o fixture `relogio` dos testes controlar o tempo.
"""

import time

from cupcam.config import IA_VISAO_INTERVALO_S, IA_VISAO_PAUSA_LIMITE_S, IA_VISAO_VALIDADE_S
from cupcam.ia_visao.veredito import ERRO_LIMITE


class EstadoIaVisao:
    def __init__(
        self,
        disponivel,
        intervalo_s=IA_VISAO_INTERVALO_S,
        validade_s=IA_VISAO_VALIDADE_S,
        pausa_limite_s=IA_VISAO_PAUSA_LIMITE_S,
    ):
        self.disponivel = disponivel
        # SEMPRE desligada ao subir: imagem de pessoa sair da maquina nunca
        # acontece por esquecimento — mesma regra do microfone.
        self.ligada = False
        self._intervalo_s = intervalo_s
        self._validade_s = validade_s
        self._pausa_limite_s = pausa_limite_s
        self._ultimo_envio = None
        self._pausada_ate = None
        self._vigente = None  # (veredito, monotonic de chegada)

    def alternar(self):
        """Tecla i. Sem chave nao liga: a janela ja' diz que esta indisponivel."""
        if not self.disponivel:
            return
        self.ligada = not self.ligada
        # Ao desligar, nada da IA pode continuar na tela; ao religar, um
        # veredito de antes do desligamento seria informacao velha.
        self._vigente = None

    def pausada(self):
        return self._pausada_ate is not None and time.monotonic() < self._pausada_ate

    def pode_enviar(self, mede_engajamento):
        if not (self.ligada and mede_engajamento) or self.pausada():
            return False
        return self._ultimo_envio is None or time.monotonic() - self._ultimo_envio >= self._intervalo_s

    def registrar_envio(self):
        self._ultimo_envio = time.monotonic()

    def registrar_veredito(self, veredito):
        if veredito.erro == ERRO_LIMITE:
            # Insistir num 429 so' gasta a cota que esta voltando.
            self._pausada_ate = time.monotonic() + self._pausa_limite_s
            return
        # Erro comum (timeout, 503) mantem o veredito anterior ate' ele expirar.
        # Desligada: e' a resposta de uma chamada feita antes da tecla — descarta.
        if veredito.erro is None and self.ligada:
            self._vigente = (veredito, time.monotonic())

    def veredito_vigente(self):
        if self._vigente is None or not self.ligada:
            return None
        veredito, chegou_em = self._vigente
        if time.monotonic() - chegou_em > self._validade_s:
            # "escrevendo" de 20 s atras mostraria o que a pessoa ja' parou de fazer.
            self._vigente = None
            return None
        return veredito

    def texto_status(self, mede_engajamento):
        """Linha da barra lateral. ASCII: o cv2.putText nao desenha acento."""
        if not self.disponivel:
            return "IA indisponivel (sem chave)"
        if not self.ligada:
            return "IA desligada"
        if self.pausada():
            return "IA pausada: limite do plano gratis"
        if not mede_engajamento:
            return "IA so no modo Aula"
        return "IA ligada"
