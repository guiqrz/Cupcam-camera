"""Trabalho pesado fora do loop do video: um pedido por vez, o mais novo vence.

POR QUE (medido em 28/09/2026 com fotos de 2 e 4 pessoas): o loop da captura
fazia tudo em fila — YOLO, pose, rosto, desenho. O reconhecimento facial custa
~500 ms por ciclo e a pose ~25-50 ms, e enquanto eles rodavam o video parava.
Era a "travada" a cada segundo que aparecia com gente na frente da camera.

Com este trabalhador, o loop so' ENTREGA o frame e segue desenhando; o resultado
chega alguns frames depois. Tres regras sustentam isso:

  - Um pedido por vez. Se o trabalhador ainda esta ocupado, o pedido novo e'
    RECUSADO (enviar() devolve False), nao enfileirado. Fila acumularia atraso:
    a analise ficaria cada vez mais velha em relacao ao video. Recusar mantem o
    resultado sempre ~1 ciclo atras do que esta na tela.
  - Thread, e nao processo: MediaPipe, onnxruntime e OpenCV liberam o GIL
    enquanto calculam, e processo exigiria copiar modelos de centenas de MB
    (a RAM de 7,7 GB ja e' o limite da maquina, ver CLAUDE.md).
  - Modo sincrono (em_thread=False) roda o pedido na hora, dentro de enviar().
    E' o que os testes do main usam: mesmo codigo, resultado deterministico.
"""

import logging
import threading

logger = logging.getLogger("cupcam")


class TrabalhadorEmSegundoPlano:
    """Roda `funcao(*args)` numa thread propria, um pedido de cada vez.

    Uso no loop:
        trabalhador.enviar(frame, caixas)      # False = ocupado, pedido descartado
        resultado = trabalhador.coletar()      # None = nada novo desde a ultima coleta
        ...
        trabalhador.encerrar()                 # no finally
    """

    def __init__(self, funcao, nome, em_thread=True):
        self._funcao = funcao
        self._nome = nome
        self._em_thread = em_thread
        self._condicao = threading.Condition()
        self._pedido = None  # tupla de args aguardando a thread
        self._ocupado = False
        self._resultado = None
        self._tem_resultado = False
        self._parar = False
        self._thread = None
        if em_thread:
            # daemon: se o main morrer por um erro nao tratado, a thread nao
            # segura o processo vivo com a camera aberta.
            self._thread = threading.Thread(target=self._rodar, name=nome, daemon=True)
            self._thread.start()

    @property
    def ocupado(self):
        with self._condicao:
            return self._ocupado

    def enviar(self, *args):
        """Entrega um pedido. Devolve True se aceitou, False se estava ocupado.

        No modo sincrono roda na hora e SEMPRE aceita; excecao da funcao sobe
        pra quem chamou, igual ao codigo de antes (o main tem o try por frame).
        """
        if not self._em_thread:
            self._guardar_resultado(self._funcao(*args))
            return True

        with self._condicao:
            if self._ocupado or self._parar:
                return False
            self._pedido = args
            self._ocupado = True
            self._condicao.notify_all()
            return True

    def coletar(self):
        """Devolve o resultado pronto e o consome; None se nao ha nada novo.

        Consumir e' o que impede o mesmo resultado de ser contado duas vezes
        (ex.: a mesma leitura de pose entrar duas vezes no agregador).
        """
        with self._condicao:
            if not self._tem_resultado:
                return None
            resultado = self._resultado
            self._resultado = None
            self._tem_resultado = False
            return resultado

    def encerrar(self, espera_maxima=5.0):
        """Espera o pedido em andamento terminar e para a thread.

        O resultado desse ultimo pedido continua disponivel em coletar() — e' o
        que deixa o main marcar uma presenca reconhecida no ultimo segundo da
        aula, em vez de perde-la no encerramento.
        """
        if self._thread is None:
            return
        with self._condicao:
            self._parar = True
            self._condicao.notify_all()
        self._thread.join(timeout=espera_maxima)
        if self._thread.is_alive():
            logger.warning(f"[{self._nome}] nao terminou em {espera_maxima:.0f}s no encerramento")

    def _guardar_resultado(self, resultado):
        with self._condicao:
            self._resultado = resultado
            self._tem_resultado = True

    def _rodar(self):
        while True:
            with self._condicao:
                while self._pedido is None and not self._parar:
                    self._condicao.wait()
                if self._pedido is None:  # parar sem pedido pendente
                    return
                args = self._pedido
                self._pedido = None

            try:
                resultado = self._funcao(*args)
            except Exception as erro:
                # Mesmo contrato do try por frame do main: uma falha isolada nao
                # pode matar a thread, senao pose/chamada parariam pro resto da
                # aula sem ninguem perceber.
                logger.exception(f"[{self._nome}] falha no trabalho em segundo plano: {erro!r}")
                with self._condicao:
                    self._ocupado = False
                continue

            with self._condicao:
                self._resultado = resultado
                self._tem_resultado = True
                self._ocupado = False
