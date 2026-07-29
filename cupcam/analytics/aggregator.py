import time

from cupcam.config import ATUALIZACAO_AGREGACAO_SEGUNDOS, JANELA_AGREGACAO_SEGUNDOS


class Agregador:
    def __init__(self):
        self._amostras = []  # lista de (timestamp, rotulo)
        self._frames = []  # lista de timestamps, um por frame processado
        self._ultima_atualizacao = time.monotonic()

    def adicionar(self, rotulos_do_frame):
        agora = time.monotonic()
        self._frames.append(agora)
        for rotulo in rotulos_do_frame:
            self._amostras.append((agora, rotulo))

    def reiniciar(self):
        """Descarta a janela acumulada e recomeca do zero.

        Usado na troca de modo da camera (ver cupcam/modos.py): ao voltar pro
        modo Aula, os segundos medidos ANTES da troca nao podem entrar na
        primeira leitura depois dela — seriam de um periodo em que a turma nao
        estava tendo aula. A janela e' deslizante por timestamp e expiraria
        sozinha em JANELA_AGREGACAO_SEGUNDOS, mas ate' la' a primeira media
        sairia contaminada.
        """
        self._amostras = []
        self._frames = []
        self._ultima_atualizacao = time.monotonic()

    def calcular_se_pronto(self):
        agora = time.monotonic()
        if agora - self._ultima_atualizacao < ATUALIZACAO_AGREGACAO_SEGUNDOS:
            return None

        limite = agora - JANELA_AGREGACAO_SEGUNDOS
        self._amostras = [item for item in self._amostras if item[0] >= limite]
        self._frames = [t for t in self._frames if t >= limite]

        total_amostras = len(self._amostras)
        frames_na_janela = len(self._frames)

        resultado = {
            "total_amostras": total_amostras,
            "frames_processados": frames_na_janela,
            "media_pessoas_por_frame": self._calcular_media_pessoas(total_amostras, frames_na_janela),
            "percentuais": self._calcular_percentuais(total_amostras),
        }

        self._ultima_atualizacao = agora
        return resultado

    def _calcular_media_pessoas(self, total_amostras, frames_na_janela):
        if frames_na_janela == 0:
            return 0.0
        return total_amostras / frames_na_janela

    def _calcular_percentuais(self, total_amostras):
        if total_amostras == 0:
            return {}

        contagem = {}
        for _, rotulo in self._amostras:
            contagem[rotulo] = contagem.get(rotulo, 0) + 1

        return {rotulo: qtd / total_amostras for rotulo, qtd in contagem.items()}
