import pickle

import pandas as pd

from cupcam.analytics.features_pose import COLUNAS_FEATURES, calcular_features
from cupcam.config import (
    LIMIAR_CONFIANCA_CLASSIFICADOR,
    MODELO_CLASSIFICADOR_PATH,
)

ROTULO_INDETERMINADO = "indeterminado"


class Classificador:
    def __init__(self):
        with open(MODELO_CLASSIFICADOR_PATH, "rb") as arquivo:
            self.modelo = pickle.load(arquivo)

    def classificar_lote(self, resultados):
        rotulos = [None] * len(resultados)
        indices_validos = []
        vetores = []

        for i, resultado in enumerate(resultados):
            if resultado is not None and resultado.pose_landmarks:
                indices_validos.append(i)
                vetores.append(calcular_features(resultado.pose_landmarks))
            else:
                rotulos[i] = ROTULO_INDETERMINADO

        if vetores:
            entrada = pd.DataFrame(vetores, columns=COLUNAS_FEATURES)
            probabilidades = self.modelo.predict_proba(entrada)
            for indice, linha_probabilidades in zip(indices_validos, probabilidades):
                maior_indice = linha_probabilidades.argmax()
                confianca = linha_probabilidades[maior_indice]
                if confianca >= LIMIAR_CONFIANCA_CLASSIFICADOR:
                    rotulos[indice] = self.modelo.classes_[maior_indice]
                else:
                    rotulos[indice] = ROTULO_INDETERMINADO

        return rotulos
