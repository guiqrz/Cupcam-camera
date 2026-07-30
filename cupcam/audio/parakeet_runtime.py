"""Runtime real do Parakeet TDT 0.6B v3, via onnx-asr.

Este e' o arquivo que a Task 5 do plano deixou declarado como pendencia: a
interface e o contrato viviam em cupcam/audio/transcricao.py, e aqui esta quem
de fato roda o modelo.

Por que onnx-asr e nao onnxruntime na mao: rodar o modelo cru exigiria
implementar a extracao de features (mel-spectrogram nos parametros exatos do
treino) e o decoder do transducer TDT — centenas de linhas onde um erro sutil
produz texto silenciosamente errado, que e' o pior tipo de bug pra esta feature.
A lib e' pura Python e usa o onnxruntime que o projeto JA tem por causa do
insightface; nao traz PyTorch nem NeMo junto.

O modelo (~670 MB, int8) e' baixado uma vez do Hugging Face pra `models/parakeet/`
(ver MODELO_DIR) e fica no disco. Nao vai pro git: e' grande demais, e o
.gitignore cobre.

Custo de carregar: segundos e centenas de MB de RAM. Por isso o modelo e'
memoizado no processo — e por isso a transcricao roda em processo SEPARADO,
disparado depois da aula (ver cupcam/audio/pos_sessao.py). Dentro do loop de
visao ele disputaria memoria com YOLO + MediaPipe nos 7,7 GB da maquina.
"""

import logging
import os

from cupcam.audio.transcricao import ErroDeTranscricao
from cupcam.config import RAIZ_PROJETO

logger = logging.getLogger("cupcam")

# Nome do modelo no catalogo do onnx-asr. Versionado de proposito: "v3" e' o
# multilingue (25 idiomas, portugues incluido) — o v2 e' so' ingles.
NOME_DO_MODELO = "nemo-parakeet-tdt-0.6b-v3"

# int8 em vez do fp32 padrao. Nao e' so' economia de disco: sao **670 MB contra
# 2,55 GB** (o encoder fp32 sozinho tem um .data de 2,44 GB), e esta maquina tem
# 7,7 GB de RAM com YOLO + MediaPipe + insightface ja carregados.
#
# Roda em CPU: a maquina TEM uma RTX 3050 6 GB, mas o `onnxruntime` instalado e'
# a build CPU-only (so' expoe CPUExecutionProvider). Usar a GPU exigiria trocar
# pelo `onnxruntime-gpu`, que e' o MESMO pacote que o insightface usa pra
# chamada facial em producao — decisao adiada em 30/07/2026 por nao valer o
# risco: medido em 30/07, transcrever 75s de audio levou ~12s em CPU (6x mais
# rapido que tempo real), e isto roda depois da aula, sem ninguem esperando.
#
# Se um dia a precisao do int8 se mostrar insuficiente no audio da sala real,
# trocar por None volta pro fp32 sem mais nenhuma mudanca.
QUANTIZACAO = "int8"

# Onde o modelo baixado mora. Fica em models/, junto do YOLO e do MediaPipe,
# porque e' a mesma categoria de arquivo: peso de modelo que o sistema carrega.
# A pasta e' gitignorada (os outros modelos sao versionados, este e' grande
# demais) e o download acontece sozinho na primeira transcricao.
MODELO_DIR = str(RAIZ_PROJETO / "models" / "parakeet")

# Um trecho fecha quando o silencio entre dois tokens passa disto. 0,6s separa
# frases sem picotar no meio de uma pausa curta de respiracao. Nao e' VAD — e'
# so' agrupamento dos tempos que o modelo ja devolveu.
PAUSA_ENTRE_TRECHOS_SEG = 0.6

# Teto de tokens por trecho, pra uma fala corrida sem pausa nenhuma nao virar
# um trecho unico de 10 minutos (o que tornaria a feature R inutil: "a turma
# travou quando voce explicava X" precisa apontar um pedaco, nao a aula toda).
MAX_TOKENS_POR_TRECHO = 40

_modelo = None


def descarregar_modelo():
    """Solta o modelo memoizado. Existe pro teste — em producao o processo
    morre logo depois de transcrever e leva o modelo junto."""
    global _modelo
    _modelo = None


def _carregar_modelo():
    """Carrega o modelo uma vez por processo, com timestamps ligados.

    Primeira chamada BAIXA ~670 MB se ainda nao houver nada em MODELO_DIR.
    Levanta ErroDeTranscricao (nao a excecao crua) pra pos_sessao.py tratar
    igual a qualquer outra falha: logar e PRESERVAR o WAV pra nova tentativa.
    """
    global _modelo
    if _modelo is not None:
        return _modelo

    try:
        import onnx_asr
    except ImportError as erro:
        raise ErroDeTranscricao(
            "onnx-asr nao esta instalado; rode: py -m pip install \"onnx-asr[cpu,hub]\""
        ) from erro

    # HF_HOME aponta o cache do Hugging Face pra dentro do projeto, pra o modelo
    # ficar junto dos outros em models/ em vez de sumir no perfil do usuario.
    # Definido aqui e nao no ambiente pra funcionar sem o usuario configurar nada.
    os.environ.setdefault("HF_HOME", MODELO_DIR)

    try:
        logger.info(
            f"[audio] carregando {NOME_DO_MODELO} {QUANTIZACAO} "
            f"(a 1a vez baixa ~670 MB)"
        )
        # with_timestamps(): sem isso o modelo devolve so' texto, e os trechos
        # com tempo — que existem pra feature R — viriam sempre vazios.
        _modelo = onnx_asr.load_model(
            NOME_DO_MODELO, quantization=QUANTIZACAO
        ).with_timestamps()
        logger.info("[audio] modelo carregado")
    except Exception as erro:
        raise ErroDeTranscricao(
            f"nao consegui carregar o modelo {NOME_DO_MODELO}: {erro!r}"
        ) from erro

    return _modelo


def _agrupar_em_trechos(tokens, tempos):
    """Junta tokens em trechos com tempo, cortando nas pausas.

    O modelo devolve um tempo POR TOKEN (pedaco de palavra). Um trecho por
    token seria inutil pro consumidor: a feature R quer dizer "a turma travou
    quando voce explicava mitose", o que exige uma frase, nao a silaba "mi".

    Corta quando a pausa passa de PAUSA_ENTRE_TRECHOS_SEG ou quando o trecho
    fica longo demais. Devolve [] se nao houver tempo nenhum — trechos sao
    opcionais no contrato de transcricao.py.
    """
    if not tokens or not tempos:
        return []

    # Zip trunca no menor: se a lib mudar e mandar tamanhos diferentes, o
    # resultado fica menor mas continua coerente, em vez de estourar IndexError
    # no encerramento de uma aula real.
    pares = list(zip(tokens, tempos))

    trechos = []
    atual_tokens = [pares[0][0]]
    atual_inicio = pares[0][1]
    atual_fim = pares[0][1]

    for token, tempo in pares[1:]:
        pausa_longa = (tempo - atual_fim) > PAUSA_ENTRE_TRECHOS_SEG
        trecho_cheio = len(atual_tokens) >= MAX_TOKENS_POR_TRECHO
        # Pontuacao NUNCA abre trecho novo: o modelo da' um tempo proprio ao
        # ponto final, e uma pausa antes dele produzia trechos de um caractere
        # so' (3 de 20 no audio real da sessao 21). "A turma travou em ." nao
        # diz nada ao professor — o ponto pertence a frase que acabou.
        so_pontuacao = not any(c.isalnum() for c in token)

        if (pausa_longa or trecho_cheio) and not so_pontuacao:
            trechos.append(_montar_trecho(atual_tokens, atual_inicio, atual_fim))
            atual_tokens = [token]
            atual_inicio = tempo
        else:
            atual_tokens.append(token)
        atual_fim = tempo

    trechos.append(_montar_trecho(atual_tokens, atual_inicio, atual_fim))
    return [t for t in trechos if t["texto"]]


def _montar_trecho(tokens, inicio, fim):
    """Um trecho no formato que cupcam/persistencia/banco.py grava.

    Segundos sao INTEIROS: a coluna e' INTEGER, e a precisao que importa pro
    consumidor e' o minuto do engajamento, nao o milissegundo. int() trunca pra
    baixo, entao segundo_fim nunca fica antes de segundo_inicio.
    """
    return {
        "segundo_inicio": int(inicio),
        "segundo_fim": max(int(inicio), int(fim)),
        "texto": "".join(tokens).strip(),
    }


def transcrever_wav(caminho_wav):
    """Transcreve o WAV com o Parakeet. Devolve {"texto", "trechos"}.

    Formato de entrada: WAV PCM 16 kHz mono — exatamente o que
    cupcam/audio/gravacao.py grava, por isso nao ha conversao aqui.

    Quem chama e' cupcam/audio/transcricao.py (implementacao "parakeet"), que
    acrescenta o campo "modelo" ao resultado.
    """
    modelo = _carregar_modelo()

    try:
        resultado = modelo.recognize(caminho_wav)
    except Exception as erro:
        raise ErroDeTranscricao(f"falha ao transcrever {caminho_wav}: {erro!r}") from erro

    # Uma versao da lib que devolva str em vez do dataclass nao pode derrubar o
    # encerramento da aula: sem tempos, so' perde a feature R.
    if isinstance(resultado, str):
        return {"texto": resultado.strip(), "trechos": []}

    texto = (getattr(resultado, "text", "") or "").strip()
    trechos = _agrupar_em_trechos(
        getattr(resultado, "tokens", None), getattr(resultado, "timestamps", None)
    )
    return {"texto": texto, "trechos": trechos}
