"""Entrada do processo separado que transcreve uma sessao.

Uso: py -m cupcam.audio.transcrever_sessao <sessao_id> <caminho_wav>

Existe pra o main poder disparar a transcricao e seguir a vida — o modelo de ASR
carrega centenas de MB e nao pode dividir processo com a visao.
"""

import sys

from cupcam.audio.pos_sessao import processar_audio_da_sessao

if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("uso: py -m cupcam.audio.transcrever_sessao <sessao_id> <caminho_wav>")
        raise SystemExit(2)
    processar_audio_da_sessao(int(sys.argv[1]), sys.argv[2])
