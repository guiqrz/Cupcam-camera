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
import wave

import numpy as np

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

# Audio longo vai pro modelo em PEDACOS de no maximo isto. Descoberto em
# 30/09/2026 na sessao 73: 34 min numa chamada so' fizeram o onnxruntime pedir
# 6,7 GB de uma vez (a memoria do encoder cresce muito mais rapido que a
# duracao), e a maquina tem 7,7 GB. 60s fica bem dentro do que ja rodava sem
# problema (aulas de 3 min) e ainda da' contexto de sobra pro modelo.
DURACAO_MAX_PEDACO_SEG = 60

# O corte nao cai cravado no limite: procura o trecho mais quieto nos ultimos
# segundos antes dele, pra nao partir uma palavra no meio. A quietude e' medida
# em blocos de 100 ms — curto o bastante pra achar o respiro entre duas
# palavras, longo o bastante pra nao confundir com o zero de uma onda.
JANELA_BUSCA_SILENCIO_SEG = 5
BLOCO_SILENCIO_SEG = 0.1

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


def _ler_wav(caminho_wav):
    """Le o WAV como float32 em [-1, 1], o formato que o onnx-asr aceita em array.

    Espera o que cupcam/audio/gravacao.py grava: PCM int16 mono. Qualquer outra
    coisa vira ErroDeTranscricao — e' ela que faz pos_sessao.py PRESERVAR o
    arquivo pra nova tentativa em vez de perder a aula.

    Devolve (amostras, taxa_de_amostragem).
    """
    try:
        with wave.open(caminho_wav, "rb") as arquivo:
            canais = arquivo.getnchannels()
            largura = arquivo.getsampwidth()
            taxa = arquivo.getframerate()
            bruto = arquivo.readframes(arquivo.getnframes())
    except (wave.Error, EOFError, OSError) as erro:
        raise ErroDeTranscricao(f"nao consegui ler {caminho_wav}: {erro!r}") from erro

    if canais != 1 or largura != 2:
        raise ErroDeTranscricao(
            f"{caminho_wav} precisa ser PCM 16 bits mono "
            f"(veio com {canais} canal(is) de {largura * 8} bits)"
        )

    amostras = np.frombuffer(bruto, dtype=np.int16).astype(np.float32) / 32768.0
    return amostras, taxa


def _fim_do_pedaco(amostras, inicio, taxa):
    """Onde o pedaco que comeca em `inicio` termina (indice de amostra, exclusivo).

    Se o que sobra cabe num pedaco, vai tudo. Senao, corta no meio do bloco de
    100 ms mais quieto dos ultimos JANELA_BUSCA_SILENCIO_SEG antes do limite —
    em caso de empate (silencio total), o mais cedo, que e' o primeiro respiro.
    """
    limite = inicio + int(DURACAO_MAX_PEDACO_SEG * taxa)
    if limite >= len(amostras):
        return len(amostras)

    bloco = max(1, int(BLOCO_SILENCIO_SEG * taxa))
    comeco_janela = limite - int(JANELA_BUSCA_SILENCIO_SEG * taxa)
    quantidade_blocos = (limite - comeco_janela) // bloco
    janela = amostras[comeco_janela:comeco_janela + quantidade_blocos * bloco]
    energia = np.mean(janela.reshape(quantidade_blocos, bloco).astype(np.float64) ** 2, axis=1)
    mais_quieto = int(np.argmin(energia))
    return comeco_janela + mais_quieto * bloco + bloco // 2


def _cortar_em_pedacos(amostras, taxa):
    """Divide o audio em pedacos consecutivos, sem sobrepor nem perder amostra.

    Devolve [(inicio_em_amostras, pedaco), ...]. O inicio serve pra deslocar os
    tempos que o modelo devolve, que sao relativos ao pedaco.
    """
    pedacos = []
    inicio = 0
    while inicio < len(amostras):
        fim = _fim_do_pedaco(amostras, inicio, taxa)
        pedacos.append((inicio, amostras[inicio:fim]))
        inicio = fim
    return pedacos


def transcrever_wav(caminho_wav):
    """Transcreve o WAV com o Parakeet. Devolve {"texto", "trechos"}.

    Formato de entrada: WAV PCM 16 kHz mono — exatamente o que
    cupcam/audio/gravacao.py grava.

    O audio vai pro modelo em pedacos de ate DURACAO_MAX_PEDACO_SEG (ver la' o
    porque). Os textos sao emendados em ordem, e os tempos de cada pedaco sao
    deslocados pelo inicio dele, pra os trechos apontarem o segundo DA AULA.

    Quem chama e' cupcam/audio/transcricao.py (implementacao "parakeet"), que
    acrescenta o campo "modelo" ao resultado.
    """
    modelo = _carregar_modelo()
    amostras, taxa = _ler_wav(caminho_wav)
    pedacos = _cortar_em_pedacos(amostras, taxa)
    if len(pedacos) > 1:
        logger.info(
            f"[audio] {len(amostras) / taxa:.0f}s de audio divididos em "
            f"{len(pedacos)} pedacos de ate {DURACAO_MAX_PEDACO_SEG}s"
        )

    textos = []
    tokens = []
    tempos = []
    for inicio, pedaco in pedacos:
        try:
            resultado = modelo.recognize(pedaco, sample_rate=taxa)
        except Exception as erro:
            raise ErroDeTranscricao(
                f"falha ao transcrever {caminho_wav} "
                f"(pedaco a partir de {inicio / taxa:.0f}s): {erro!r}"
            ) from erro

        # Uma versao da lib que devolva str em vez do dataclass nao pode derrubar
        # o encerramento da aula: sem tempos, so' perde a feature R.
        if isinstance(resultado, str):
            texto_do_pedaco, tokens_do_pedaco, tempos_do_pedaco = resultado, [], []
        else:
            texto_do_pedaco = getattr(resultado, "text", "") or ""
            tokens_do_pedaco = list(getattr(resultado, "tokens", None) or [])
            tempos_do_pedaco = list(getattr(resultado, "timestamps", None) or [])

        if texto_do_pedaco.strip():
            textos.append(texto_do_pedaco.strip())

        # A 1a palavra de cada chamada vem sem espaco na frente; sem ele, um
        # corte no meio da frase grudaria "falar" com "de" no mesmo trecho.
        if tokens and tokens_do_pedaco and not tokens_do_pedaco[0][:1].isspace():
            tokens_do_pedaco[0] = " " + tokens_do_pedaco[0]
        deslocamento = inicio / taxa
        tokens.extend(tokens_do_pedaco)
        tempos.extend(t + deslocamento for t in tempos_do_pedaco)

    return {"texto": " ".join(textos), "trechos": _agrupar_em_trechos(tokens, tempos)}
