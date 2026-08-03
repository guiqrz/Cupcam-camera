"""Gravacao do audio da aula pra WAV, durante a sessao.

Este modulo NAO transcreve e nao sabe que IA existe: grava e para. Quem
transcreve e' cupcam/audio/pos_sessao.py, depois que a sessao encerra.

Por que WAV em disco e nao no banco: audio de 50 min tem dezenas de MB, e o
SQLite do projeto e' lido pelo site em cada tela. O arquivo e' temporario de
qualquer forma — apagado assim que a transcricao sai.

O `backend` e' injetavel pra o teste nao precisar de microfone: na CI nao existe
dispositivo, e no Windows abrir um ja em uso trava o processo.
"""

import glob
import os
import re
import threading
import wave
from datetime import datetime

# Nome do WAV de um trecho: sessao-{id}-{n}.wav, com n comecando em 1.
_PADRAO_TRECHO = re.compile(r"^sessao-(\d+)-(\d+)\.wav$")


def caminho_do_wav(sessao_id, diretorio, trecho=1):
    """Caminho do WAV de UM TRECHO de gravacao da sessao.

    Passou a ser numerado em 31/07/2026. Antes era um arquivo fixo por sessao
    (`sessao-{id}.wav`), e como o WAV e' aberto em modo "wb" (que TRUNCA), o
    toggle do microfone no meio da aula — feature declarada da tela de Camera —
    destruia a gravacao anterior: o professor gravava 20 min, desligava, religava,
    e o `parar()` do segundo gravador sobrescrevia o arquivo do primeiro.

    Cada periodo de gravacao vira seu proprio arquivo e sua propria transcricao.
    E' a leitura honesta do que aconteceu: sao dois periodos distintos, com um
    intervalo no meio, nao uma aula continua.
    """
    return os.path.join(diretorio, f"sessao-{sessao_id}-{trecho}.wav")


def listar_wavs_da_sessao(sessao_id, diretorio):
    """WAVs de todos os trechos da sessao, do primeiro ao ultimo.

    Inclui o nome ANTIGO sem sufixo (`sessao-{id}.wav`) porque ele existe em
    disco nas maquinas que ja rodaram a versao anterior — as rotas de audio e de
    reprocessar precisam continuar achando esses arquivos.
    """
    numerados = []
    for caminho in glob.glob(os.path.join(diretorio, f"sessao-{sessao_id}-*.wav")):
        encontrado = _PADRAO_TRECHO.match(os.path.basename(caminho))
        # O glob com `-*` casa 'sessao-2-1.wav' quando a sessao e' 2, mas tambem
        # casaria coisas como 'sessao-2-old.wav': so' o regex confirma o formato.
        if encontrado and int(encontrado.group(1)) == sessao_id:
            numerados.append((int(encontrado.group(2)), caminho))

    caminhos = [caminho for _, caminho in sorted(numerados)]

    legado = os.path.join(diretorio, f"sessao-{sessao_id}.wav")
    if os.path.exists(legado):
        caminhos.insert(0, legado)
    return caminhos


def apagar_wavs_da_sessao(sessao_id, diretorio):
    """Apaga TODOS os WAVs da sessao. Devolve quantos sairam de fato.

    Serve o "excluir audio" da tela: o professor pede pra apagar o audio DA
    AULA, e com o microfone religado no meio dela ha varios trechos. Apagar so'
    o ultimo deixaria gravacao da sala no disco depois de ele ter mandado
    apagar.

    Um arquivo que resista (travado por um player aberto no Windows, permissao)
    nao interrompe os outros: apagar o que da' e' melhor que abortar tudo e
    deixar o disco como estava. Quem chama compara o retorno com o que esperava
    pra saber se sobrou algo.
    """
    apagados = 0
    for caminho in listar_wavs_da_sessao(sessao_id, diretorio):
        try:
            os.remove(caminho)
            apagados += 1
        except OSError:
            continue
    return apagados


def _maior_trecho_em_disco(sessao_id, diretorio):
    """Maior numero de trecho que ainda tem arquivo em disco. 0 se nao ha nenhum."""
    maior = 0
    for caminho in glob.glob(os.path.join(diretorio, f"sessao-{sessao_id}-*.wav")):
        encontrado = _PADRAO_TRECHO.match(os.path.basename(caminho))
        if encontrado and int(encontrado.group(1)) == sessao_id:
            maior = max(maior, int(encontrado.group(2)))
    return maior


def _trechos_ja_transcritos(sessao_id):
    """Quantas transcricoes a sessao ja abriu. 0 se o banco nao responder.

    Cada trecho gravado abre EXATAMENTE uma linha em `transcricoes` (a linha
    nasce em 'transcrevendo' assim que o WAV e' fechado), entao a contagem e'
    uma marca de agua que o disco sozinho nao tem: ela nao desaparece quando o
    proprio pos-sessao apaga o WAV.

    Falha de banco vira 0 em vez de excecao: a numeracao do trecho nunca pode
    impedir o audio de ser gravado. No pior caso caimos na contagem so' do
    disco, que e' o comportamento anterior.
    """
    try:
        from cupcam.persistencia.banco import get_connection

        with get_connection() as conn:
            linha = conn.execute(
                "SELECT COUNT(*) AS total FROM transcricoes WHERE sessao_id = ?",
                (sessao_id,),
            ).fetchone()
        return linha["total"] if linha else 0
    except Exception:
        return 0


def _proximo_trecho(sessao_id, diretorio):
    """Numero do proximo trecho: o maior entre o que o DISCO e o BANCO conhecem, +1.

    Por que nao so' o disco (bug achado ao vivo em 31/07/2026): o pos-sessao
    APAGA o WAV quando a transcricao termina sem fala reconhecida. Um trecho
    curto e mudo era gravado como `sessao-23-1.wav`, transcrito, marcado
    'falhou' e apagado — e o trecho SEGUINTE da mesma aula, ainda em andamento,
    olhava um diretorio vazio e reusava o numero 1. Dois periodos distintos da
    mesma sessao disputando o mesmo nome de arquivo.

    Por que nao so' o banco: `apagar_transcricoes_expiradas` limpa as linhas aos
    60 dias, e um WAV preservado por MANTER_AUDIO sobreviveria a elas. O disco
    tambem e' uma marca de agua legitima — e a unica que existe se o banco
    estiver fora do ar.

    Por que nao um contador em memoria: ele nasceria em 1 a cada processo novo, e
    um reinicio do main no meio da aula faria o trecho seguinte sobrescrever o
    primeiro. As duas fontes usadas aqui sao externas ao processo, entao a
    numeracao sobrevive ao reinicio — que era a exigencia original.

    Nenhuma das duas fontes exige migracao de schema: a tabela `transcricoes` ja
    registra uma linha por trecho desde 30/07/2026.
    """
    return max(
        _maior_trecho_em_disco(sessao_id, diretorio),
        _trechos_ja_transcritos(sessao_id),
    ) + 1


class _BackendSounddevice:
    """Captura real. Importa sounddevice so' quando usado, pra o resto do
    projeto (e os testes) nao exigirem a lib instalada."""

    def __init__(self, blocos_por_leitura=1600):
        self._blocos = blocos_por_leitura
        self._stream = None

    def gravar(self, taxa):
        import sounddevice

        self._stream = sounddevice.RawInputStream(
            samplerate=taxa, channels=1, dtype="int16"
        )
        self._stream.start()

    def ler_bloco(self):
        dados, _ = self._stream.read(self._blocos)
        return bytes(dados)

    def encerrar(self):
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None


class GravadorDeAudio:
    """Grava o microfone num WAV enquanto a sessao roda.

    A leitura acontece em thread separada: o loop de visao do main nao pode
    esperar por I/O de audio, senao o FPS da chamada cai.
    """

    def __init__(self, sessao_id, diretorio, taxa=16000, backend=None):
        self._sessao_id = sessao_id
        self._diretorio = diretorio
        self._taxa = taxa
        self._backend = backend if backend is not None else _BackendSounddevice()
        self._blocos = []
        self._thread = None
        self._parar_pedido = threading.Event()
        self.gravando = False
        # Preenchido em `iniciar()`. None enquanto nunca gravou.
        self.iniciada_em = None

    def iniciar(self):
        """Comeca a capturar. Idempotente: chamar duas vezes nao duplica."""
        if self.gravando:
            return
        self._backend.gravar(self._taxa)
        # Instante em que o microfone abriu. E' o que transforma o tempo
        # RELATIVO dos trechos da transcricao ("segundo 40") em horario de
        # relogio — sem ele nao da' pra cruzar o que o professor falou com a
        # atencao da turma, que e' gravada com timestamp absoluto.
        self.iniciada_em = datetime.now()
        self.gravando = True
        self._parar_pedido.clear()
        self._thread = threading.Thread(target=self._consumir, daemon=True)
        self._thread.start()

    def _consumir(self):
        while not self._parar_pedido.is_set():
            bloco = self._backend.ler_bloco()
            if bloco is None:
                break
            self._blocos.append(bloco)

    def parar(self):
        """Encerra a captura e escreve o WAV. Devolve o caminho, ou None.

        None quando nunca gravou, ou quando nao chegou audio nenhum — WAV vazio
        faria a transcricao rodar em cima de nada.
        """
        if not self.gravando:
            return None

        self._parar_pedido.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._backend.encerrar()
        self.gravando = False

        if not self._blocos:
            return None

        os.makedirs(self._diretorio, exist_ok=True)
        # O numero do trecho e' resolvido AQUI, na hora de escrever, e nao no
        # __init__: e' o unico momento em que sabemos que este gravador de fato
        # produziu audio, e garante que dois periodos da mesma aula nunca
        # disputem o mesmo arquivo.
        caminho = caminho_do_wav(
            self._sessao_id, self._diretorio, _proximo_trecho(self._sessao_id, self._diretorio)
        )
        with wave.open(caminho, "wb") as arquivo:
            arquivo.setnchannels(1)
            arquivo.setsampwidth(2)  # int16
            arquivo.setframerate(self._taxa)
            arquivo.writeframes(b"".join(self._blocos))
        self._blocos = []
        return caminho
