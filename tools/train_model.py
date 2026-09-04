import pickle
from pathlib import Path

import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import balanced_accuracy_score, classification_report

from cupcam.analytics.features_pose import calcular_features_dataframe

CONFIGURACAO = "pose"  # precisa bater com o usado no collect_data.py
PASTA_TOOLS = Path("tools")
MODELO_PATH = Path(f"models/body_language_{CONFIGURACAO}.pkl")

# O classificador de pose nao decide mais uso de celular: quem decide e' o YOLO,
# em cupcam/analytics/celular.py, que so marca "usando_celular" quando ve um
# celular perto do pulso e sobrescreve o rotulo depois. Motivo medido em
# 19/08/2026: "desatento" e "usando_celular" sao a MESMA postura pro esqueleto
# (o nariz difere 0,003), entao manter as duas classes so confundia o modelo.
# Descartar essas linhas (em vez de remapea-las pra "desatento") vale +10,7pp na
# validacao por pessoa — remapear ensinaria o modelo que a postura de celular e'
# desatencao, reintroduzindo a mesma confusao.
CLASSE_DESCARTADA = "usando_celular"


def _validar_por_pessoa(dados_por_arquivo):
    """Treina em N-1 arquivos de coleta e testa no que sobrou, girando todos.

    Cada CSV e' uma sessao/pessoa diferente, entao esta e' a unica medida
    honesta de "acerta em gente que nunca viu". Um train_test_split aleatorio
    infla o numero porque a coleta grava a 15 FPS: frames vizinhos sao quase
    identicos e caem dos dois lados da divisao (imprimia 96,75% para um modelo
    que acertava 51% numa pessoa nova).
    """
    if len(dados_por_arquivo) < 2:
        print(
            "Aviso: so ha um arquivo de coleta, entao nao da pra medir acerto em "
            "pessoa nova. Colete com outra pessoa para saber se o modelo generaliza."
        )
        return

    nomes = sorted(dados_por_arquivo)
    print("\nValidacao por pessoa (treina nos outros arquivos, testa neste):")
    pontuacoes = []
    for nome_teste in nomes:
        teste = dados_por_arquivo[nome_teste]
        treino = pd.concat(
            [dados_por_arquivo[n] for n in nomes if n != nome_teste], ignore_index=True
        )
        if treino["classe"].nunique() < 2 or teste["classe"].nunique() < 2:
            print(f"  {nome_teste}: pulado (menos de 2 classes de um dos lados)")
            continue

        modelo = RandomForestClassifier(
            min_samples_leaf=5, random_state=42, class_weight="balanced"
        )
        modelo.fit(calcular_features_dataframe(treino), treino["classe"])
        previsoes = modelo.predict(calcular_features_dataframe(teste))
        pontuacao = balanced_accuracy_score(teste["classe"], previsoes)
        pontuacoes.append(pontuacao)
        print(f"  {nome_teste}: {pontuacao:.1%} (balanced accuracy, {len(teste)} linhas)")
        print(classification_report(teste["classe"], previsoes, digits=3, zero_division=0))

    if pontuacoes:
        print(f"Media: {sum(pontuacoes) / len(pontuacoes):.1%}")
        print(
            "Este e' o numero que importa - e' o que o modelo deve acertar num "
            "aluno que nunca entrou no treino."
        )


def main():
    arquivos_csv = sorted(PASTA_TOOLS.glob(f"coords_{CONFIGURACAO}*.csv"))
    if not arquivos_csv:
        print(f"Nenhum arquivo coords_{CONFIGURACAO}*.csv encontrado em tools/. Colete dados primeiro.")
        return

    print(f"Arquivos combinados: {[a.name for a in arquivos_csv]}")

    dados_por_arquivo = {}
    for arquivo in arquivos_csv:
        parcial = pd.read_csv(arquivo)
        descartadas = (parcial["classe"] == CLASSE_DESCARTADA).sum()
        parcial = parcial[parcial["classe"] != CLASSE_DESCARTADA]
        if descartadas:
            print(f"  {arquivo.name}: {descartadas} linhas de '{CLASSE_DESCARTADA}' descartadas")
        if not parcial.empty:
            dados_por_arquivo[arquivo.name] = parcial

    if not dados_por_arquivo:
        print(f"Nada sobrou depois de descartar '{CLASSE_DESCARTADA}'. Colete mais dados.")
        return

    dados = pd.concat(dados_por_arquivo.values(), ignore_index=True)
    print("\nExemplos por classe:")
    print(dados["classe"].value_counts())

    if dados["classe"].nunique() < 2:
        print("Erro: e preciso pelo menos 2 classes diferentes para treinar. Colete mais dados com tools/collect_data.py.")
        return

    _validar_por_pessoa(dados_por_arquivo)

    # min_samples_leaf evita que as arvores decorem casos bem especificos de uma
    # sessao de coleta unica — forca splits menos especificos, generalizando melhor
    # pra condicoes ao vivo diferentes da sessao de treino.
    #
    # class_weight="balanced" compensa o desbalanceamento da coleta: em 03/09/2026
    # havia 5.930 frames de "atento" contra ~9.800 de "desatento", e sem peso o
    # modelo virava pessimista — chamava metade dos atentos de desatento (recall de
    # atento 0,462 na rodada 2 e 0,485 na rodada em sala). Medido na validacao por
    # pessoa: 81,8% -> 83,4%, com ganho em 4 dos 5 arquivos e piora em nenhum.
    # Precisa estar nos DOIS RandomForest deste arquivo (aqui e na validacao), senao
    # a validacao mede um modelo diferente do que vai pro .pkl.
    print("\nTreinando o modelo final com todos os arquivos...")
    modelo = RandomForestClassifier(
        min_samples_leaf=5, random_state=42, class_weight="balanced"
    )
    modelo.fit(calcular_features_dataframe(dados), dados["classe"])

    MODELO_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(MODELO_PATH, "wb") as f:
        pickle.dump(modelo, f)

    print(f"Modelo salvo em: {MODELO_PATH}")
    print("Reinicie o cupcam.main - o .pkl so e' lido quando o sistema sobe.")


if __name__ == "__main__":
    main()
