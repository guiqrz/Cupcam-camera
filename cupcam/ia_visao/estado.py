"""Quando a IA de visao pode enviar, e o que a janela deve dizer sobre ela.

Logica pura, sem camera nem rede. Le time.monotonic() na hora de cada chamada
(nunca guarda a funcao), pra o fixture `relogio` dos testes controlar o tempo.
"""

import time

from cupcam.config import IA_VISAO_INTERVALO_S, IA_VISAO_PAUSA_LIMITE_S, IA_VISAO_VALIDADE_S
from cupcam.ia_visao.veredito import ERRO_LIMITE


class EstadoIaVisao:
    # Com o grupo de 4 trabalhadores e o timeout de 10 s nunca ha' mais de ~4
    # fotos no ar; o teto so' existe pra um envio cuja resposta nunca volta
    # (excecao engolida pelo trabalhador) nao ficar na memoria pra sempre.
    MAXIMO_ENVIOS_LEMBRADOS = 16

    def __init__(
        self,
        disponivel,
        intervalo_s=IA_VISAO_INTERVALO_S,
        validade_s=IA_VISAO_VALIDADE_S,
        pausa_limite_s=IA_VISAO_PAUSA_LIMITE_S,
        motivo_indisponivel="sem chave",
    ):
        self.disponivel = disponivel
        # Dito na janela quando indisponivel. O padrao so' vale pro caso em que
        # SABEMOS a causa (nao ha chave); falha de outro tipo passa o proprio motivo.
        self._motivo_indisponivel = motivo_indisponivel
        # SEMPRE desligada ao subir: imagem de pessoa sair da maquina nunca
        # acontece por esquecimento — mesma regra do microfone.
        self.ligada = False
        self._intervalo_s = intervalo_s
        self._validade_s = validade_s
        self._pausa_limite_s = pausa_limite_s
        self._ultimo_envio = None
        self._pausada_ate = None
        self._vigente = None  # (veredito, monotonic de chegada)
        # Geracao: sobe quando a tecla alterna ou o modo sai de Aula. Resposta de
        # uma chamada feita numa geracao anterior descreve um contexto que acabou
        # (ex.: off->on rapido deixava a resposta "pre-desligamento" passar).
        self._geracao = 0
        # hora_da_foto -> (geracao, leitura local daquele instante). Por envio,
        # e nao um valor so': com o grupo ha' varias fotos no ar ao mesmo tempo.
        self._envios = {}
        self._media_engajamento = None

    def alternar(self):
        """Tecla i. Sem chave nao liga: a janela ja' diz que esta indisponivel."""
        if not self.disponivel:
            return
        self.ligada = not self.ligada
        # Ao desligar, nada da IA pode continuar na tela; ao religar, um
        # veredito de antes do desligamento seria informacao velha.
        self._vigente = None
        self._geracao += 1

    def sincronizar_modo(self, mede_engajamento):
        """Chamado a cada ciclo: ao SAIR da Aula, tira a IA da tela e invalida o que esta' em voo.

        Fora da Aula o painel diz "IA so no modo Aula"; manter rotulos de ate'
        15 s ou aceitar a resposta pendente contradiria a propria janela.
        """
        if self._media_engajamento and not mede_engajamento:
            self._vigente = None
            self._geracao += 1
        self._media_engajamento = mede_engajamento

    def pausada(self):
        return self._pausada_ate is not None and time.monotonic() < self._pausada_ate

    def pode_enviar(self, mede_engajamento):
        if not (self.ligada and mede_engajamento) or self.pausada():
            return False
        return self._ultimo_envio is None or time.monotonic() - self._ultimo_envio >= self._intervalo_s

    def registrar_envio(self, hora_da_foto, leitura_local=None):
        """`hora_da_foto` e' a chave: e' ela que volta no Veredito."""
        self._ultimo_envio = time.monotonic()
        # Copia rasa: o loop reatribui/limpa a leitura da pose depois do envio.
        copia = (list(leitura_local[0]), list(leitura_local[1])) if leitura_local is not None else None
        self._envios[hora_da_foto] = (self._geracao, copia)
        while len(self._envios) > self.MAXIMO_ENVIOS_LEMBRADOS:
            del self._envios[min(self._envios)]

    def leitura_local_do_envio(self, hora_da_foto):
        """Rotulos locais de quando AQUELA foto foi enviada (None se nao houve envio)."""
        envio = self._envios.get(hora_da_foto)
        return envio[1] if envio is not None else None

    def registrar_veredito(self, veredito):
        envio = self._envios.pop(veredito.hora_da_foto, None)
        if veredito.erro == ERRO_LIMITE:
            # Insistir num 429 so' gasta a cota que esta voltando.
            self._pausada_ate = time.monotonic() + self._pausa_limite_s
            return
        # Erro comum (timeout, 503) mantem o veredito anterior ate' ele expirar.
        # Desligada: e' a resposta de uma chamada feita antes da tecla — descarta.
        if envio is not None and envio[0] != self._geracao:
            return
        if veredito.erro is not None or not self.ligada:
            return
        if self._vigente is not None and veredito.hora_da_foto < self._vigente[0].hora_da_foto:
            # Foto mais velha que a da tela, que voltou atrasada (servidor lento
            # nela): mostrar seria a janela voltar no tempo.
            return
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
            return f"IA indisponivel ({self._motivo_indisponivel})"
        if not self.ligada:
            return "IA desligada"
        if self.pausada():
            return "IA pausada: limite do plano gratis"
        if not mede_engajamento:
            return "IA so no modo Aula"
        return "IA ligada"
