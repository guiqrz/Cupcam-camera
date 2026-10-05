"""Teste MANUAL da IA de visao contra o Gemini real (fora da suite de testes).

Uso: py tools/testar_ia_visao.py caminho/da/foto.jpg
Roda o YOLO na foto, manda os recortes ao Gemini e imprime o veredito. Gasta
cota do plano gratis (1 chamada). Use foto de dataset publico ou de adulto que
concordou — nunca de aluno.
"""

import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cupcam.ia_visao.analisador import criar_analisador  # noqa: E402
from cupcam.vision.detector import Detector  # noqa: E402


def main(caminho):
    frame = cv2.imread(caminho)
    if frame is None:
        raise SystemExit(f"Nao consegui abrir a imagem: {caminho}")
    analisar = criar_analisador()
    if analisar is None:
        raise SystemExit("Sem GEMINI_API_KEY no .env")
    caixas, _ = Detector().detectar_pessoas_e_celulares(frame)
    print(f"{len(caixas)} pessoa(s) encontradas pelo YOLO")
    veredito = analisar(frame, caixas, 0.0)
    print(f"erro={veredito.erro} latencia={veredito.latencia_s:.1f}s "
          f"tokens={veredito.tokens_entrada}+{veredito.tokens_saida}")
    for caixa, item in zip(veredito.caixas, veredito.itens):
        print(f"  {caixa}: {item}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Uso: py tools/testar_ia_visao.py caminho/da/foto.jpg")
    main(sys.argv[1])
