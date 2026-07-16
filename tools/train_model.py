import pickle
from pathlib import Path

import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score

from cupcam.config import LANDMARKS_POSE_PERNAS

CONFIGURACAO = "pose"  # precisa bater com o usado no collect_data.py
PASTA_TOOLS = Path("tools")
MODELO_PATH = Path(f"models/body_language_{CONFIGURACAO}.pkl")


def main():
    arquivos_csv = sorted(PASTA_TOOLS.glob(f"coords_{CONFIGURACAO}*.csv"))
    if not arquivos_csv:
        print(f"Nenhum arquivo coords_{CONFIGURACAO}*.csv encontrado em tools/. Colete dados primeiro.")
        return

    print(f"Arquivos combinados: {[a.name for a in arquivos_csv]}")
    dados = pd.concat([pd.read_csv(a) for a in arquivos_csv], ignore_index=True)
    print("Exemplos por classe:")
    print(dados["classe"].value_counts())

    if dados["classe"].nunique() < 2:
        print("Erro: e preciso pelo menos 2 classes diferentes para treinar. Colete mais dados com tools/collect_data.py.")
        return

    colunas_pernas = [f"pose_{eixo}{i}" for i in LANDMARKS_POSE_PERNAS for eixo in ("x", "y", "z")]
    X = dados.drop(columns=["classe"] + colunas_pernas)
    y = dados["classe"]

    X_treino, X_teste, y_treino, y_teste = train_test_split(
        X, y, test_size=0.3, random_state=42, stratify=y
    )

    # min_samples_leaf evita que as arvores decorem casos bem especificos de uma
    # sessao de coleta unica — forca splits menos especificos, generalizando melhor
    # pra condicoes ao vivo diferentes da sessao de treino (custa um pouco de
    # acuracia no proprio conjunto de teste).
    modelo = RandomForestClassifier(min_samples_leaf=5)
    modelo.fit(X_treino, y_treino)

    previsoes = modelo.predict(X_teste)
    acuracia = accuracy_score(y_teste, previsoes)
    print(f"Acuracia no conjunto de teste: {acuracia:.2%}")

    MODELO_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(MODELO_PATH, "wb") as f:
        pickle.dump(modelo, f)

    print(f"Modelo salvo em: {MODELO_PATH}")


if __name__ == "__main__":
    main()
