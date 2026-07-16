import pickle

import pandas as pd

from cupcam.config import (
    LANDMARKS_POSE_PERNAS,
    LIMIAR_CONFIANCA_CLASSIFICADOR,
    MODELO_CLASSIFICADOR_PATH,
)

ROTULO_INDETERMINADO = "indeterminado"

_COLUNAS = [
    f"pose_{eixo}{i}" for i in range(33) if i not in LANDMARKS_POSE_PERNAS for eixo in ("x", "y", "z")
]


class Classificador:
    def __init__(self):
        with open(MODELO_CLASSIFICADOR_PATH, "rb") as arquivo:
            self.modelo = pickle.load(arquivo)

    def _extrair_vetor(self, resultado):
        valores = []
        for i, ponto in enumerate(resultado.pose_landmarks):
            if i in LANDMARKS_POSE_PERNAS:
                continue
            valores.extend([ponto.x, ponto.y, ponto.z])
        return valores

    def classificar_lote(self, resultados):
        rotulos = [None] * len(resultados)
        indices_validos = []
        vetores = []

        for i, resultado in enumerate(resultados):
            if resultado is not None and resultado.pose_landmarks:
                indices_validos.append(i)
                vetores.append(self._extrair_vetor(resultado))
            else:
                rotulos[i] = ROTULO_INDETERMINADO

        if vetores:
            entrada = pd.DataFrame(vetores, columns=_COLUNAS)
            probabilidades = self.modelo.predict_proba(entrada)
            for indice, linha_probabilidades in zip(indices_validos, probabilidades):
                maior_indice = linha_probabilidades.argmax()
                confianca = linha_probabilidades[maior_indice]
                if confianca >= LIMIAR_CONFIANCA_CLASSIFICADOR:
                    rotulos[indice] = self.modelo.classes_[maior_indice]
                else:
                    rotulos[indice] = ROTULO_INDETERMINADO

        return rotulos
