import datetime
import functools
import logging
import os
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from logging.handlers import RotatingFileHandler

from cupcam import modos
from cupcam.concorrencia import TrabalhadorEmSegundoPlano
from cupcam.prioridade_cpu import desligar_limitacao_de_energia
from cupcam.analytics.aggregator import Agregador
from cupcam.analytics.celular import aplicar_deteccao_celular
from cupcam.analytics.classifier import Classificador
from cupcam.analytics.insights import gerar_insights_da_sessao
from cupcam.audio.comando_audio import (
    ler_comando_audio,
    ler_comando_audio_pedido,
)
from cupcam.audio.gravacao import GravadorDeAudio
from cupcam.audio.pos_sessao import apagar_wavs_orfaos
from cupcam.capture.camera import Camera
from cupcam.capture.leitor_continuo import LeitorContinuo
from cupcam.capture.quadro import codificar_jpeg
from cupcam.comunicacao.mqtt import CupcamMQTT
from cupcam.persistencia.banco import (
    apagar_lousas_expiradas,
    apagar_transcricoes_expiradas,
    buscar_aula_atual,
    buscar_turma_por_id,
    encerrar_sessao,
    forcar_banco_local,
    ha_nuvem,
    inicializar_banco,
    iniciar_sessao,
    ler_inicio_da_sessao,
    marcar_presenca,
    registrar_engajamento,
    registrar_lousa,
    registrar_modo,
)
from cupcam.persistencia.sincronizacao import descer_sem_falhar, subir_sem_falhar
from cupcam.reconhecimento.reconhecedor import Reconhecedor
from cupcam.vision.casamento import herdar_por_sobreposicao
from cupcam.ia_visao.analisador import criar_analisador
from cupcam.ia_visao.ciclo import rodar_ciclo as rodar_ciclo_ia
from cupcam.ia_visao.estado import EstadoIaVisao
from cupcam.ia_visao.grupo import GrupoDeTrabalhadores
from cupcam.vision.detector import Detector
from cupcam.vision.landmarks import ExtractorLandmarks
from cupcam.visualizacao.painel import Painel
from cupcam.web.comando_lousa import ler_pedido as ler_pedido_de_lousa
from cupcam.web.comando_modo import ler_modo_pedido
from cupcam.web.estado_camera import escrever_estado, montar_estado
from cupcam.config import (
    ATUALIZACAO_AGREGACAO_SEGUNDOS,
    AUDIO_ATIVO,
    AUDIO_DIR,
    COMANDO_AUDIO_PATH,
    ESTADO_CAMERA_PATH,
    FPS_ALVO,
    IA_VISAO_CHAMADAS_SIMULTANEAS,
    IA_VISAO_LOG_PATH,
    LOG_PATH,
    MODO_CALIBRACAO,
    MOSTRAR_DEBUG,
    POSE_1_FRAME_A_CADA,
    PROCESSAMENTO_EM_SEGUNDO_PLANO,
    RAIZ_PROJETO,
    SALA_ID,
)


def _formatar_resultado(resultado):
    percentuais = resultado["percentuais"]
    if not percentuais:
        return "Turma: nenhuma pessoa detectada nos ultimos 5s"

    partes = [
        f"{rotulo} {proporcao:.0%}"
        for rotulo, proporcao in sorted(percentuais.items(), key=lambda item: -item[1])
    ]
    media = resultado["media_pessoas_por_frame"]
    desatencao_total = percentuais.get("desatento", 0.0) + percentuais.get("usando_celular", 0.0)

    return (
        f"Turma: {' | '.join(partes)} (media {media:.1f} pessoas/frame)"
        f" | Desatencao total: {desatencao_total:.0%}"
    )


def _agora_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _sala_da_turma(turma):
    """sala_id da turma ativa, ou o SALA_ID do config como fallback.

    Fallback cobre: sem turma agendada (turma None) e turma sem sala_id (ex.:
    Row parcial). sqlite3.Row nao tem .get(), entao tratamos por acesso direto
    com protecao. A sala efetiva alimenta o engajamento, que os insights buscam
    pela sala da sessao — precisam bater.
    """
    if turma is None:
        return SALA_ID
    try:
        sala = turma["sala_id"]
    except (KeyError, IndexError, TypeError):
        return SALA_ID
    return sala if sala else SALA_ID


def _turma_escolhida():
    """Turma escolhida a mao pela API via CUPCAM_TURMA_ID, ou None.

    A tela de Camera deixa o professor escolher qual turma iniciar (util pra
    apresentar); a API passa esse id no ambiente ao disparar o main. Sem a var,
    ou com um id vazio/invalido/inexistente, devolve None — e o main cai no
    automatico por horario, sem travar a captura.
    """
    bruto = os.environ.get("CUPCAM_TURMA_ID", "").strip()
    if not bruto:
        return None
    try:
        turma_id = int(bruto)
    except ValueError:
        return None
    return buscar_turma_por_id(turma_id)


def _professor_que_ligou():
    """Conta que ligou a camera pelo app (CUPCAM_PROFESSOR_ID), ou None.

    E' o dono da sessao (papeis, 03/10/2026). Sem a var -- modo automatico,
    disparo por horario -- a sessao nasce sem dono e herda o da aula.
    """
    bruto = os.environ.get("CUPCAM_PROFESSOR_ID", "").strip()
    try:
        return int(bruto) if bruto else None
    except ValueError:
        return None


def _modo_inicial():
    """Modo escolhido a mao pela API via CUPCAM_MODO_INICIAL, ou o PADRAO.

    A tela de Camera deixa o professor escolher o modo junto com a turma antes
    de ligar (ex.: subir ja em Descanso pra uma aula livre). Vale so' pro
    disparo manual: quando a camera sobe sozinha por horario, a var nao existe
    e cai no padrao (Aula), porque cruzar sala + horario significa justamente
    que ha uma aula normal agendada ali.

    Valor invalido cai no padrao em vez de estourar — a captura nunca pode
    deixar de subir por causa de um modo escrito errado.
    """
    return modos.normalizar(os.environ.get("CUPCAM_MODO_INICIAL", "").strip())


def _audio_inicial():
    """Se o professor marcou o microfone na tela ANTES de ligar a camera.

    A tela de Camera mostra o controle do microfone junto do modo inicial, e a
    API passa a escolha por CUPCAM_AUDIO_INICIAL ao disparar o main — mesmo
    caminho de CUPCAM_MODO_INICIAL.

    Qualquer valor diferente de "1" (inclusive ausente ou lixo) e' DESLIGADO:
    gravar audio de uma sala com menores nunca pode acontecer por omissao.
    """
    return os.environ.get("CUPCAM_AUDIO_INICIAL", "").strip() == "1"


def _audio_pedido(audio_em_vigor, caminho_comando=COMANDO_AUDIO_PATH):
    """Se o microfone deve estar gravando AGORA. Devolve bool.

    `audio_em_vigor` e' a escolha que ja esta valendo (a inicial, no primeiro
    ciclo; a do ciclo anterior, dali em diante). O comando em disco, quando
    existe, VENCE — e' o professor mexendo no toggle com a aula rodando.

    Por que a escolha inicial nao pode ser um `or` fixo (bug de 31/07/2026): o
    loop decidia `AUDIO_ATIVO or ler_comando_audio(...)`, sem a escolha inicial.
    `ligar()` apaga o comando ao subir a camera, entao no primeiro ciclo — ~1s
    depois — o arquivo estava ausente, o pedido dava False e o `elif` matava o
    gravador que a guarda tinha acabado de criar. O professor marcava o
    microfone na tela e ele "ja comecava desligado".

    A correcao NAO e' somar `_audio_inicial()` aqui dentro: ele le os.environ,
    que e' FIXO no processo, e viraria um piso permanente — desligar o microfone
    no meio da aula seria impossivel, porque o proximo ciclo o religaria. A
    escolha inicial vale como ESTADO INICIAL (entra por `audio_em_vigor`) e o
    comando em disco pode revoga-la a qualquer momento.

    AUDIO_ATIVO continua sendo piso de proposito: e' a config global da
    instalacao ("esta camera sempre grava"), nao a escolha pontual da tela.

    Comando ausente/ilegivel devolve `audio_em_vigor` em vez de False: manter o
    que ja valia e' o unico jeito de a escolha inicial sobreviver ao primeiro
    ciclo. Isso nunca LIGA audio sozinho — so' preserva um "ligado" que o
    professor ja tinha pedido, na tela ou no toggle.
    """
    if AUDIO_ATIVO:
        return True
    pedido = ler_comando_audio_pedido(caminho_comando)
    return audio_em_vigor if pedido is None else pedido


def _registrar_modo_seguro(sessao_id, modo):
    """Grava o periodo de modo sem deixar uma falha derrubar a captura.

    O periodo e' um registro pro relatorio explicar trechos sem engajamento —
    util, mas secundario. Uma falha ao grava-lo (banco travado por outro
    processo, disco cheio) nunca pode interromper a chamada ou a aula, mesmo
    padrao ja usado pelo estado ao vivo e pelos insights.

    Sem sessao (sala sem turma no horario) nao ha o que registrar.
    """
    if sessao_id is None:
        return
    try:
        registrar_modo(sessao_id, modo)
    except Exception as erro:
        # getLogger em vez do `logger` do main(): aquele e' variavel local
        # daquela funcao. Este e' o mesmo logger, ja configurado la'.
        logging.getLogger("cupcam").warning(
            f"[modo] falha ao registrar o periodo de modo: {erro!r}"
        )


def disparar_pos_sessao(sessao_id, caminho_wav):
    """Transcreve num processo SEPARADO, pra nao competir com a visao.

    Usa subprocess em vez de thread por um motivo concreto: o modelo de ASR
    carrega centenas de MB e o GIL nao ajuda em nada aqui — e quando o main
    encerrar, a transcricao continua sozinha ate o fim.

    CREATE_NEW_PROCESS_GROUP nao e' detalhe (bug achado ao vivo em 31/07/2026):
    sem ele o filho HERDA o grupo de processo do main, e no Windows um evento de
    console vai pro GRUPO INTEIRO, nao so' pro PID de destino. Como
    `camera_control.desligar()` para a camera com CTRL_BREAK_EVENT, o transcritor
    recem-disparado levava o mesmo sinal e morria entre `iniciar_transcricao` e
    `concluir_transcricao` — deixando a linha presa em 'transcrevendo' pra
    sempre. Foi o que aconteceu com as sessoes 23 e 24: o professor desligou o
    microfone e a camera em seguida, e as duas transcricoes ficaram orfas.

    O gancho de fechamento e' justamente o pior momento pra isso: `parar()` do
    gravador dispara a transcricao no `finally` do main, milissegundos antes de
    o processo terminar. Com o grupo proprio, o filho ignora o CTRL_BREAK do pai
    e sobrevive ate terminar o trabalho — que era a intencao declarada na
    primeira linha desta docstring.

    DETACHED_PROCESS foi descartado: ele tambem isolaria o sinal, mas tira o
    console do filho e com ele o stderr que hoje cai no log quando a transcricao
    quebra feio.
    """
    # O flag so' existe no Windows; em outros sistemas o valor nem e' definido
    # no modulo subprocess, entao o getattr mantem o codigo portavel (a suite
    # roda em CI Linux) sem `if sys.platform`.
    criacao = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [
            sys.executable,
            "-m",
            "cupcam.audio.transcrever_sessao",
            str(sessao_id),
            caminho_wav,
        ],
        cwd=str(RAIZ_PROJETO),
        creationflags=criacao,
    )


def _capturar_lousa_seguro(frame, sessao_id):
    """Guarda o frame como a lousa da aula. Devolve True se gravou.

    Codifica em JPEG e grava o BLOB; a LEITURA pelo Gemini nao acontece aqui.
    Chamada de rede na thread da captura seguraria o ciclo de frames por
    segundos, derrubando o FPS e atrasando o reconhecimento facial — quem le e'
    a API, depois, sob demanda (ver cupcam/ia/lousa.py).

    Falha nunca derruba a captura, mesmo padrao de _registrar_modo_seguro: a
    aula e a chamada valem mais que uma foto do quadro.

    Sem sessao (sala sem turma no horario) nao ha aula onde guardar a lousa, e
    gravar solto nao serviria pra nada — a imagem so' faz sentido presa a uma
    aula, inclusive pra expirar junto com ela.
    """
    # getLogger em vez do `logger` do main(): aquele e' variavel local daquela
    # funcao. Este e' o mesmo logger, ja configurado la' — mesmo padrao de
    # _registrar_modo_seguro.
    log = logging.getLogger("cupcam")

    if sessao_id is None:
        log.warning("[lousa] captura pedida sem sessao ativa — nada gravado")
        return False

    try:
        imagem = codificar_jpeg(frame)
        if imagem is None:
            log.warning("[lousa] nao foi possivel codificar o frame em JPEG")
            return False
        registrar_lousa(sessao_id, imagem)
        return True
    except Exception as erro:
        log.warning(f"[lousa] falha ao guardar o quadro: {erro!r}")
        return False


def _gravador_de_audio_seguro(sessao_id):
    """Comeca a gravar o audio da aula, se o professor tiver pedido.

    Devolve o gravador, ou None quando o audio esta desligado OU quando falhou.
    Falha aqui nunca derruba a captura: audio e' secundario, chamada nao e' —
    mesmo padrao de _registrar_modo_seguro.
    """
    if not (AUDIO_ATIVO or _audio_inicial() or ler_comando_audio(COMANDO_AUDIO_PATH)):
        return None
    try:
        gravador = GravadorDeAudio(sessao_id, AUDIO_DIR)
        gravador.iniciar()
        logging.getLogger("cupcam").info("[audio] gravando o audio da aula")
        return gravador
    except Exception as erro:
        logging.getLogger("cupcam").warning(
            f"[audio] falha ao iniciar a gravacao: {erro!r}"
        )
        return None


def _parar_audio_seguro(gravador, sessao_id):
    """Fecha o WAV e dispara a transcricao. Tolera gravador None ou quebrado.

    Devolve True quando o pos-sessao foi disparado — e' o que diz ao `finally`
    que o registro de conteudo (feature C) ja tem dono e ele nao deve gravar um
    vazio por cima. Sem esse retorno, a unica pista seria `gravador_audio is
    None`, que tambem e' verdade quando o audio parou no MEIO da aula (troca de
    modo), e ai' o registro bom seria sobrescrito.
    """
    if gravador is None:
        return False
    try:
        caminho = gravador.parar()
    except Exception as erro:
        logging.getLogger("cupcam").warning(
            f"[audio] falha ao encerrar a gravacao: {erro!r}"
        )
        return False
    if caminho is not None:
        disparar_pos_sessao(sessao_id, caminho)
        return True
    return False


def _analisar_pose(extrator, classificador, frame, boxes, boxes_celulares, geracao):
    """Pose + classificador + celular de um frame. Roda no trabalhador "pose".

    Devolve (geracao, boxes, rotulos): as caixas voltam junto porque, quando o
    resultado chega, o video ja andou e o main precisa casar os rotulos com as
    caixas do frame atual (cupcam/vision/casamento.py). A `geracao` e' o
    numero da troca de modo em que o pedido saiu — leitura feita antes de uma
    troca e' descartada ao chegar.
    """
    landmarks = extrator.extrair(frame, boxes)
    rotulos_pose = classificador.classificar_lote(landmarks)
    rotulos = aplicar_deteccao_celular(rotulos_pose, boxes, landmarks, boxes_celulares)
    if boxes_celulares:
        logging.getLogger("cupcam").debug(
            f"[debug celular] {len(boxes_celulares)} celular(es) detectado(s) "
            f"| pose sozinha dizia: {rotulos_pose} | com celular: {rotulos}"
        )
    return geracao, boxes, rotulos


def _reconhecer_rostos(reconhecedor, frame, boxes):
    """Recarrega o roster e reconhece os rostos. Roda no trabalhador "rosto".

    O roster e' recarregado aqui, e nao no loop, porque e' uma ida ao banco: no
    trabalhador ela deixa de competir com o video. Recarregar a cada ciclo e'
    o que pega aluno cadastrado/movido pra turma com a aula rodando (Fase 6).
    """
    reconhecedor.atualizar_roster()
    return boxes, reconhecedor.reconhecer_lote_detalhado(frame, boxes)


def _registrar_reconhecimentos(detalhes, sessao_id, ras_presentes, reconhecedor, mqtt_bus):
    """Marca presenca de quem foi reconhecido pela 1a vez e publica a contagem.

    Fica no loop principal (e nao no trabalhador) de proposito: `ras_presentes`
    e a gravacao no banco tem um dono so', sem trava nem corrida.
    """
    for ra in (det["ra"] for det in detalhes):
        if ra is not None and ra not in ras_presentes:
            ras_presentes.add(ra)
            marcar_presenca(sessao_id, ra)
            logging.getLogger("cupcam").info(f"[chamada] presenca confirmada: {ra}")

    mqtt_bus.publicar(
        "chamada",
        {
            "timestamp": _agora_iso(),
            "sessao_id": sessao_id,
            "total_detectados": len(ras_presentes),
            "total_esperado": len(reconhecedor.roster),
        },
    )


def _copia_para_analise(frame):
    """O frame que vai pro trabalhador em thread precisa ser uma COPIA.

    O painel desenha caixas e texto por cima do frame logo depois; sem a copia,
    a pose ou o rosto poderiam ler a imagem ja rabiscada, no meio do desenho.
    No modo sincrono a analise termina antes do desenho, entao nao precisa.
    """
    return frame.copy() if PROCESSAMENTO_EM_SEGUNDO_PLANO else frame


def _preparar_ia_visao():
    """Estado + trabalhador da IA de visao (cupcam/ia_visao).

    So' existe com o painel: a decisao de 05/10/2026 e' que o resultado aparece
    SO' na janela da camera. Sem chave, o estado nasce "indisponivel" e a tecla
    i so' avisa — a camera nunca deixa de subir por causa da IA.
    """
    # getLogger em vez do `logger` do main(): aquele e' variavel local.
    log = logging.getLogger("cupcam")
    try:
        analisador = criar_analisador()
    except Exception as erro:
        # Sem a mensagem: ela pode trazer trecho da chave/requisicao. Nem a
        # janela nem o log afirmam "sem chave" aqui: a chave pode existir, e
        # dizer a causa errada mandaria o usuario procurar no lugar errado.
        log.warning(f"[ia-visao] nao consegui criar o cliente do Gemini: {type(erro).__name__}")
        return EstadoIaVisao(disponivel=False, motivo_indisponivel="ver cupcam.log"), None
    estado = EstadoIaVisao(disponivel=analisador is not None)
    if analisador is None:
        log.info("[ia-visao] sem GEMINI_API_KEY — tecla i fica indisponivel")
        return estado, None
    trabalhador = GrupoDeTrabalhadores(
        analisador, "ia-visao", IA_VISAO_CHAMADAS_SIMULTANEAS, em_thread=PROCESSAMENTO_EM_SEGUNDO_PLANO
    )
    return estado, trabalhador


def limpar_estado_camera():
    """Remove o estado_camera.json ao encerrar — arquivo ausente = camera parada.

    Silencioso se o arquivo nao existe: a limpeza roda no finally e nunca pode
    estourar (ex.: encerramento antes do primeiro estado ser escrito).
    """
    try:
        os.remove(ESTADO_CAMERA_PATH)
    except FileNotFoundError:
        pass


def _configurar_logging():
    """Grava tudo em cupcam.log (com rotacao) alem de continuar mostrando no terminal.

    Recria os handlers a cada chamada (em vez de so adicionar) pra nao duplicar
    saida quando main() roda mais de uma vez no mesmo processo (ex.: nos testes).
    """
    logger = logging.getLogger("cupcam")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.handlers.clear()

    manipulador_arquivo = RotatingFileHandler(LOG_PATH, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    manipulador_arquivo.setLevel(logging.INFO)
    manipulador_arquivo.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(manipulador_arquivo)

    # StreamHandler() sem argumento usa sys.stderr por padrao — forcamos stdout
    # pra manter o mesmo comportamento visual do print() de antes.
    manipulador_console = logging.StreamHandler(sys.stdout)
    manipulador_console.setLevel(logging.INFO)
    manipulador_console.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(manipulador_console)

    return logger


def _inicializar_e_sincronizar_banco():
    """Cria/migra o banco local e sincroniza com a nuvem. True = cadastro pode estar velho.

    Roda na thread de preparo (ver main): tudo aqui e' disco e rede, sem nada
    dos modelos de visao.
    """
    inicializar_banco()
    return _preparar_banco_da_aula()


def _preparar_banco_da_aula():
    """Sobe as aulas recentes/pendentes e desce o cadastro da nuvem. True = cadastro pode estar velho.

    Nessa ordem, e nao ao contrario: a descida substitui sessoes que a nuvem
    conhece, e subir antes garante que uma aula que ficou sem Wi-Fi ja' esteja
    la' (spec 2026-09-27-sync-sem-apagar-a-nuvem, secao 5).

    Se a sincronizacao falhar (qualquer causa: rede, Turso, schema), a aula
    NAO e' bloqueada (decisao dele, 27/09/2026): segue com a copia do notebook
    e a tela de Camera avisa.
    """
    if subir_sem_falhar() is None:
        # Subida falhou (ou nao ha' nuvem). Descer agora poderia trocar
        # conteudo local ainda nao enviado pela versao velha da nuvem — entao
        # nao desce. Com nuvem configurada, isso e' cadastro desatualizado.
        return ha_nuvem()
    return descer_sem_falhar() is False


def main():
    logger = _configurar_logging()

    # Primeira coisa, antes de carregar modelo: a captura roda sem janela em
    # foco (o professor esta no navegador) e o Windows a trataria como processo
    # em segundo plano, com a CPU 20-35x mais lenta. Ver cupcam/prioridade_cpu.py.
    if desligar_limitacao_de_energia():
        logger.info("[cpu] limitacao de energia do Windows desligada para a captura")

    # A CAPTURA LE E GRAVA NO ARQUIVO LOCAL, sempre — mesmo nesta maquina, onde
    # CUPCAM_TURSO_URL existe no ambiente permanente do Windows por causa da
    # sincronizacao.
    #
    # Sem esta linha, toda consulta desta captura vira requisicao de rede: foi
    # medido em 21/08/2026 em 1,7-2,4s por consulta, e o processo travava em
    # ler_inicio_da_sessao antes de escrever o primeiro estado_camera.json — a
    # tela de Camera ficava em "ligando" pra sempre, sem erro em lugar nenhum.
    # Durante a aula seria pior: escrita por rede a cada frame perde dado quando
    # o Wi-Fi oscila, que e' o motivo de a captura ser local desde o inicio.
    #
    # Nao apaga CUPCAM_TURSO_URL: subir_sem_falhar, no fim da sessao,
    # continua achando o destino pela mesma variavel (ver ha_nuvem no banco.py).
    forcar_banco_local()

    # A API (cupcam.web.camera_control) para a captura enviando CTRL_BREAK_EVENT
    # a este processo. No Windows, esse evento chega como SIGBREAK — que por
    # padrao NAO vira KeyboardInterrupt (so' CTRL_C_EVENT viraria). Sem tratar,
    # o botao "Desligar" do app mandava o sinal e o main o ignorava, seguindo
    # vivo. Registramos SIGBREAK pra levantar KeyboardInterrupt e cair no mesmo
    # encerramento limpo do Ctrl+C / tecla Q: encerra a sessao, gera insights e
    # libera a camera (ver except/finally la embaixo). SIGBREAK so' existe no
    # Windows; noutros SOs a captura para por Ctrl+C (SIGINT) como sempre.
    if hasattr(signal, "SIGBREAK"):

        def _parar_por_sigbreak(_sinal, _quadro):
            raise KeyboardInterrupt()

        signal.signal(signal.SIGBREAK, _parar_por_sigbreak)

    camera = None
    extrator = None
    # Trabalhadores de pose e rosto (cupcam/concorrencia.py). Fora do try pelo
    # mesmo motivo da camera: o finally precisa para-los ANTES de liberar o
    # extrator, senao o MediaPipe seria fechado com uma pose em andamento.
    analise_pose = None
    # IA de visao: so' com painel. Fora do try pelo mesmo motivo das irmas — o
    # finally precisa encerrar o trabalhador.
    estado_ia = None
    analise_ia = None
    analise_rosto = None
    sessao_id = None
    # Quando a sessao comecou. Fica None junto de `sessao_id` (sala sem aula no
    # horario): o estado ao vivo entao nao tem duracao pra mostrar, que e' a
    # verdade, em vez de contar a partir de um zero inventado.
    sessao_iniciada_em = None
    mqtt_bus = None
    painel = None
    # Fora do try junto das irmas: o finally le esta variavel, e uma falha na
    # abertura da camera (antes da atribuicao la' dentro) viraria UnboundLocalError
    # — mascarando o erro real do encerramento.
    gravador_audio = None
    # Marca se o pos-sessao chegou a ser disparado nesta aula. Acumulado, e nao
    # lido do gravador no fim, porque o audio pode parar no MEIO da aula (troca
    # de modo) — ver _parar_audio_seguro.
    audio_foi_transcrito = False
    # Escolha de microfone em vigor. Nasce da MESMA condicao que a guarda
    # _gravador_de_audio_seguro usa pra decidir criar o gravador — as duas
    # precisam concordar, senao o loop desfaz no primeiro ciclo o que a guarda
    # acabou de fazer (foi exatamente o bug de 31/07/2026). O loop carrega esta
    # variavel de um ciclo pro outro ate o professor mexer no toggle.
    # Aqui, e nao dentro do try, pelo mesmo motivo de gravador_audio.
    audio_em_vigor = (
        AUDIO_ATIVO or _audio_inicial() or ler_comando_audio(COMANDO_AUDIO_PATH)
    )
    # Fora do try pelo mesmo motivo de gravador_audio: o ciclo do estado ao
    # vivo le esta variavel.
    cadastro_desatualizado = False

    try:
        # O banco sobe e desce da nuvem EM PARALELO com a carga dos modelos
        # (29/09/2026). Medido no cupcam.log de 28/09: modelos 6-15s e
        # sincronizacao 13-17s, uma atras da outra, antes do primeiro frame.
        # As duas nao dependem uma da outra; quem precisa do cadastro
        # atualizado e' so' a escolha da turma, logo abaixo, e ela espera.
        #
        # Executor (e nao thread daemon): se a captura falhar no meio da carga,
        # o Python espera a sincronizacao acabar antes de sair. Cortar uma
        # descida no meio da gravacao local seria pior do que atrasar a saida.
        inicio_da_partida = time.monotonic()
        preparo = ThreadPoolExecutor(max_workers=1, thread_name_prefix="preparo-banco")
        banco_pronto = preparo.submit(_inicializar_e_sincronizar_banco)
        preparo.shutdown(wait=False)

        camera = Camera()
        if PROCESSAMENTO_EM_SEGUNDO_PLANO:
            camera = LeitorContinuo(camera)
        detector = Detector()
        extrator = ExtractorLandmarks()
        classificador = Classificador()
        agregador = Agregador()
        intervalo = 1.0 / FPS_ALVO
        analise_pose = TrabalhadorEmSegundoPlano(
            functools.partial(_analisar_pose, extrator, classificador),
            "pose",
            em_thread=PROCESSAMENTO_EM_SEGUNDO_PLANO,
        )

        mqtt_bus = CupcamMQTT()
        # Guardamos o resultado da conexao: o painel mostra o status MQTT, e' o
        # mesmo bool decidido aqui (nao ha reconexao no meio da sessao hoje).
        mqtt_conectado = mqtt_bus.conectar()
        if mqtt_conectado:
            logger.info("MQTT conectado.")
        else:
            logger.warning("MQTT indisponivel — sistema continua sem tempo real (SQLite segue normalmente).")

        logger.info(
            "[partida] modelos e MQTT prontos em {:.1f}s".format(time.monotonic() - inicio_da_partida)
        )
        # Antes de ler QUALQUER cadastro (aula em curso, roster do
        # reconhecedor): e' aqui que o aluno cadastrado pelo site chega.
        # .result() relanca aqui qualquer erro da thread (ex.: banco local
        # ilegivel), igual a quando isto rodava direto nesta linha.
        cadastro_desatualizado = banco_pronto.result()
        logger.info(
            "[partida] banco pronto em {:.1f}s desde o inicio".format(
                time.monotonic() - inicio_da_partida
            )
        )
        # Selecao: por padrao automatica pela AULA em curso (sala+dia+horario);
        # se a API disparou com turma escolhida a mao (CUPCAM_TURMA_ID), essa
        # vence e a sessao fica sem aula (aula_id None). A turma escolhida que
        # nao existe cai no automatico.
        turma_escolhida = _turma_escolhida()
        if turma_escolhida is not None:
            turma_atual = turma_escolhida
            aula_atual = None
        else:
            aula_atual = buscar_aula_atual(SALA_ID)
            turma_atual = buscar_turma_por_id(aula_atual["turma_id"]) if aula_atual is not None else None

        # Sala efetiva da captura: a da turma ativa (quando ha uma), senao a fixa
        # do config. Importa porque o engajamento e' gravado por sala e os
        # insights o buscam pela sala da sessao — se a turma escolhida for de
        # outra sala (ex.: selecao manual pra apresentar), gravar com SALA_ID
        # fixo faria os insights procurarem na sala errada e virem vazios.
        # Fallback pro SALA_ID do config se a turma nao trouxer sala_id.
        sala_ativa = _sala_da_turma(turma_atual)

        reconhecedor = None
        ras_presentes = set()
        ultimo_reconhecimento = time.monotonic()
        # Modo de operacao (ver cupcam/modos.py). Comeca no escolhido a mao pela
        # tela de Camera, ou em Aula; dali em diante o professor troca ao vivo e
        # o main le o pedido no ritmo do agregador, nunca por frame.
        modo_atual = _modo_inicial()
        ultima_leitura_modo = time.monotonic()
        # Id do ultimo pedido de lousa ja atendido. E' o que distingue "o
        # professor pediu de novo" de "o pedido de 3s atras continua em disco":
        # sem isso a captura viraria um loop, uma foto por ciclo. Comeca None
        # porque Ligar apaga qualquer pedido pendente da captura anterior.
        ultima_lousa_atendida = None

        ultimo_resultado = None  # ultimo resultado do agregador (pro painel)
        ultimo_resultado_texto = "Turma: aguardando dados..."
        celular_presente_anteriormente = False
        # Contador da peneira da pose (POSE_1_FRAME_A_CADA) e a ultima leitura
        # (caixas, rotulos) que chegou do trabalhador — o painel a reaproveita
        # nos frames seguintes, casada com as caixas atuais por sobreposicao.
        frames_no_modo = 0
        ultima_leitura_pose = ([], [])
        # Sobe a cada troca de modo. Leitura de pose que chega com geracao velha
        # foi medida no modo anterior e nao entra no agregador do modo novo.
        geracao_pose = 0
        # Ultimo (caixas, detalhes) do reconhecimento facial, pra o RA continuar
        # sobre a pessoa entre um ciclo e outro. None ate o primeiro ciclo.
        ultima_leitura_rosto = None
        fps = None  # media movel do FPS real; None ate a primeira iteracao completa

        if turma_atual is not None:
            reconhecedor = Reconhecedor(turma_atual["id"])
            # Mesma guarda que o loop sempre teve (`reconhecedor is not None`):
            # sem reconhecedor nao ha chamada automatica, so' engajamento.
            if reconhecedor is not None:
                analise_rosto = TrabalhadorEmSegundoPlano(
                    functools.partial(_reconhecer_rostos, reconhecedor),
                    "rosto",
                    em_thread=PROCESSAMENTO_EM_SEGUNDO_PLANO,
                )
            aula_id = aula_atual["aula_id"] if aula_atual is not None else None
            sessao_id = iniciar_sessao(
                turma_atual["id"], aula_id, professor_id=_professor_que_ligou()
            )
            # Lido UMA vez, aqui: o valor nao muda enquanto a sessao vive, e
            # consultar o banco a cada ciclo do estado ao vivo (1x por segundo)
            # seria uma ida ao disco por nada.
            sessao_iniciada_em = ler_inicio_da_sessao(sessao_id)
            # Abre o primeiro periodo de modo junto com a sessao, pra o
            # relatorio ter a linha do tempo completa desde o segundo zero.
            _registrar_modo_seguro(sessao_id, modo_atual)

            # Limpeza dos 60 dias no gancho que ja existe: sem cron, sem
            # processo extra. Falha nao pode impedir a aula de comecar.
            try:
                apagadas = apagar_transcricoes_expiradas()
                if apagadas:
                    logger.info(
                        f"[audio] {apagadas} transcricao(oes) expirada(s) apagada(s)"
                    )
            except Exception as erro:
                logger.warning(f"[audio] falha na limpeza de transcricoes: {erro!r}")

            # Varredura de WAV orfao: quando o processo de transcricao morre no
            # meio (kill, queda de energia), nenhum dos caminhos de pos_sessao
            # roda e o audio ficaria no disco pra sempre. Mesmo gancho da
            # limpeza acima, e igualmente incapaz de impedir a aula de comecar.
            try:
                orfaos = apagar_wavs_orfaos(AUDIO_DIR)
                if orfaos:
                    logger.info(f"[audio] {orfaos} WAV(s) orfao(s) apagado(s)")
            except Exception as erro:
                logger.warning(f"[audio] falha na varredura de WAVs orfaos: {erro!r}")

            # Mesmo gancho, mesma regra dos 60 dias: a foto do quadro e' a
            # unica imagem de frame que o projeto guarda, e o prazo e' o que
            # garante que essa excecao de privacidade tem fim.
            try:
                lousas_apagadas = apagar_lousas_expiradas()
                if lousas_apagadas:
                    logger.info(
                        f"[lousa] {lousas_apagadas} lousa(s) expirada(s) apagada(s)"
                    )
            except Exception as erro:
                logger.warning(f"[lousa] falha na limpeza de lousas: {erro!r}")

            gravador_audio = _gravador_de_audio_seguro(sessao_id)
            logger.info(
                f"Chamada ativa: turma '{turma_atual['nome']}' (sessao {sessao_id}) "
                f"| modo {modo_atual}"
            )
            mqtt_bus.publicar(
                "sessao",
                {
                    "evento": "inicio",
                    "sessao_id": sessao_id,
                    "turma": turma_atual["nome"],
                    "timestamp": _agora_iso(),
                },
            )
        else:
            logger.info("Nenhuma turma agendada para esta sala/horario — chamada automatica desativada.")

        # So' cria o painel se o debug visual estiver ligado — sem MOSTRAR_DEBUG,
        # nada de janela nem custo de desenho. Instanciamos aqui, ja com turma/sessao
        # conhecidas, pra o painel exibir esse contexto fixo.
        if MOSTRAR_DEBUG:
            painel = Painel(
                sala_ativa,
                nome_turma=(turma_atual["nome"] if turma_atual is not None else None),
                sessao_id=sessao_id,
            )
            estado_ia, analise_ia = _preparar_ia_visao()

        while True:
            inicio = time.time()

            frame = camera.ler_frame()
            if frame is None:
                break

            try:
                boxes, boxes_celulares = detector.detectar_pessoas_e_celulares(frame)

                # Pose e' a etapa mais cara depois do YOLO (MediaPipe + o
                # classificador do .pkl). Fora do modo Aula ela e' pulada
                # inteira: "atento"/"desatento" nao significa nada em aula livre
                # nem numa prova (aluno olhando pra baixo esta escrevendo), e
                # medir isso ali sujaria a media historica da turma. A CPU que
                # sobra vai pro reconhecimento facial, que continua em todos os
                # modos porque a presenca importa sempre.
                # Alem do modo, a pose roda 1 frame a cada N (POSE_1_FRAME_A_CADA).
                # Com a GPU ligada o MediaPipe virou o gargalo — ~55 ms POR
                # PESSOA, o que numa sala de 20 alunos da' 1,1 s por frame. Ver
                # o comentario do config: engajamento nao muda a 15 Hz, e o
                # agregador usa janela por TEMPO, entao amostrar a ~5 Hz nao
                # desloca a media.
                #
                # O contador anda SO' quando o modo grava engajamento: assim
                # entrar e sair do modo Descanso nao muda quais frames caem na
                # peneira, e a primeira pose depois da volta sai na hora, em vez
                # de esperar o resto de uma divisao feita durante a pausa.
                mede_engajamento = modos.grava_engajamento(modo_atual)
                deve_rodar_pose = (
                    mede_engajamento and frames_no_modo % POSE_1_FRAME_A_CADA == 0
                )
                if mede_engajamento:
                    frames_no_modo += 1

                # Desde 28/09/2026 a pose roda no trabalhador "pose": aqui o
                # frame so' e' OFERECIDO (recusado se a leitura anterior ainda
                # nao acabou) e o resultado e' colhido quando fica pronto.
                if deve_rodar_pose:
                    analise_pose.enviar(
                        _copia_para_analise(frame), boxes, boxes_celulares, geracao_pose
                    )

                leitura_pose = analise_pose.coletar()
                if leitura_pose is not None:
                    geracao_da_leitura, boxes_da_leitura, rotulos_da_leitura = leitura_pose
                    # Cada leitura entra no agregador UMA vez, na chegada — frame
                    # que so' reaproveita o rotulo nao conta de novo, senao a
                    # mesma postura pesaria tres vezes na media.
                    if geracao_da_leitura == geracao_pose and mede_engajamento:
                        agregador.adicionar(rotulos_da_leitura)
                        ultima_leitura_pose = (boxes_da_leitura, rotulos_da_leitura)

                if mede_engajamento:
                    # O painel pinta as caixas ATUAIS com a ultima leitura, casada
                    # por sobreposicao: a pessoa pode ter se mexido e a ordem da
                    # lista do YOLO pode ter mudado desde que a pose rodou.
                    rotulos = herdar_por_sobreposicao(boxes, *ultima_leitura_pose)
                else:
                    # Sem pose nao ha rotulo por pessoa pra agregar, entao o
                    # agregador fica parado e nenhum engajamento e' gravado.
                    # O painel mostra o ultimo resultado com o modo ao lado, em
                    # vez de zerar (zero significaria "turma 100% desatenta").
                    rotulos = []

                # "eventos" e' pra transicoes pontuais (celular apareceu/sumiu), nao o estado
                # a cada frame — sem isso, um celular parado na mesa publicaria a 15Hz.
                #
                # No modo Descanso nao ha o que fiscalizar (a aula esta livre),
                # entao o evento nem chega a ser publicado; o `and` abaixo zera
                # o estado e a transicao "sumiu" dispara uma vez na entrada do
                # modo, sem ficar pendurada.
                celular_presente_agora = bool(boxes_celulares) and modos.detecta_celular(modo_atual)
                if celular_presente_agora and not celular_presente_anteriormente:
                    mqtt_bus.publicar(
                        "eventos",
                        {
                            "timestamp": _agora_iso(),
                            "tipo": "celular_detectado",
                            "quantidade": len(boxes_celulares),
                        },
                    )
                elif celular_presente_anteriormente and not celular_presente_agora:
                    mqtt_bus.publicar(
                        "eventos",
                        {
                            "timestamp": _agora_iso(),
                            "tipo": "celular_removido",
                            "quantidade": 0,
                        },
                    )
                celular_presente_anteriormente = celular_presente_agora

                # Reconhecimento facial e' a etapa mais cara (~500 ms por ciclo com
                # 2-4 pessoas, medido em 28/09/2026), entao roda no ritmo do
                # agregador (nao a cada frame) e, desde 28/09, no trabalhador
                # "rosto" — antes ele congelava o video por meio segundo, todo
                # segundo. O relogio so' reinicia quando o pedido e' ACEITO: com
                # o trabalhador ocupado, o proximo frame tenta de novo.
                if analise_rosto is not None:
                    if time.monotonic() - ultimo_reconhecimento >= ATUALIZACAO_AGREGACAO_SEGUNDOS:
                        if analise_rosto.enviar(_copia_para_analise(frame), boxes):
                            ultimo_reconhecimento = time.monotonic()

                    leitura_rosto = analise_rosto.coletar()
                    if leitura_rosto is not None:
                        ultima_leitura_rosto = leitura_rosto
                        _registrar_reconhecimentos(
                            leitura_rosto[1], sessao_id, ras_presentes, reconhecedor, mqtt_bus
                        )

                # Versao detalhada (RA + similaridade/candidato) pro painel, levada
                # pras caixas atuais: o RA fica sobre a pessoa entre um ciclo e
                # outro, em vez de piscar so' no frame em que o ciclo rodou.
                reconhecimentos = (
                    herdar_por_sobreposicao(boxes, *ultima_leitura_rosto)
                    if ultima_leitura_rosto is not None
                    else None
                )

                # A pasta entrada/ (Fase 7) nao roda mais aqui desde 27/09/2026:
                # ela gravava cadastro so' no notebook, e a descida apagaria na
                # aula seguinte. Cadastro e' pelo site.

                # A checagem de modo aqui e' redundante na pratica (sem pose
                # ninguem alimenta o agregador, entao ele nao fecha janela), mas
                # explicita: gravar engajamento e' justamente o que o modo
                # decide, e nao pode depender de um efeito colateral de outra
                # etapa pra acontecer.
                resultado = agregador.calcular_se_pronto() if modos.grava_engajamento(modo_atual) else None
                if resultado is not None:
                    ultimo_resultado = resultado  # guarda pro painel (barras de percentual)
                    ultimo_resultado_texto = _formatar_resultado(resultado)
                    logger.info(ultimo_resultado_texto)
                    # FPS medio junto do resultado, em DEBUG: da' um rastro de desempenho
                    # com N pessoas no arquivo, sem poluir o INFO a cada leitura.
                    logger.debug(f"[desempenho] fps medio ~= {fps:.1f}" if fps is not None else "[desempenho] fps medio ~= --")
                    registrar_engajamento(sala_ativa, resultado["media_pessoas_por_frame"], resultado["percentuais"])
                    mqtt_bus.publicar(
                        "engajamento",
                        {
                            "timestamp": _agora_iso(),
                            "media_pessoas_por_frame": resultado["media_pessoas_por_frame"],
                            "percentuais": resultado["percentuais"],
                        },
                    )

                # Modo e estado ao vivo andam pelo RELOGIO, nao pelo agregador.
                # Fora do modo Aula o agregador nunca fica pronto (ninguem chama
                # adicionar), entao deixar estas duas coisas dentro do `if
                # resultado is not None` faria a camera parar de escrever o
                # estado — e a API, que considera viva so' uma camera com estado
                # de menos de 3s, concluiria que ela morreu. O painel ficaria
                # certo e o site diria "parada".
                if time.monotonic() - ultima_leitura_modo >= ATUALIZACAO_AGREGACAO_SEGUNDOS:
                    ultima_leitura_modo = time.monotonic()

                    # ler_modo_pedido (nao ler_modo): None = "sem pedido", que
                    # e' diferente de "pediu Aula". Ligar() apaga o arquivo de
                    # comando a cada captura, entao com ler_modo() uma camera
                    # iniciada em Descanso pela tela voltava pra Aula ~1s depois
                    # de subir, sem ninguem ter pedido.
                    modo_pedido = ler_modo_pedido()
                    if modo_pedido is not None and modo_pedido != modo_atual:
                        logger.info(f"[modo] {modo_atual} -> {modo_pedido}")
                        modo_atual = modo_pedido
                        _registrar_modo_seguro(sessao_id, modo_atual)
                        # Zera a agregacao pendente na troca: pedacos de janela
                        # medidos no modo anterior nao podem entrar na primeira
                        # leitura do modo novo.
                        agregador.reiniciar()
                        # A peneira da pose zera junto, pelo mesmo motivo: ao
                        # voltar pro modo Aula, a primeira pose sai no frame
                        # seguinte em vez de esperar o resto de uma divisao
                        # herdada do modo anterior. E os rotulos velhos saem de
                        # cena — pintar o painel com o que foi medido antes da
                        # troca mostraria engajamento de um periodo que nao
                        # conta. A geracao nova descarta a pose que ainda
                        # estiver em andamento no trabalhador quando chegar.
                        frames_no_modo = 0
                        ultima_leitura_pose = ([], [])
                        geracao_pose += 1

                    # Captura do quadro (modo Lousa). Comparar o id do pedido
                    # com o ultimo atendido e' o que faz o "ler de novo"
                    # funcionar sem virar captura em loop: o arquivo continua
                    # em disco depois de atendido, e e' o id igual que o
                    # silencia.
                    #
                    # A checagem do modo e' de seguranca, nao de conveniencia:
                    # a rota so' aceita o pedido no modo Lousa, mas se um
                    # arquivo antigo sobrevivesse a uma troca de modo, a camera
                    # gravaria uma foto da sala durante uma aula comum — o
                    # exato oposto do que a excecao de privacidade autoriza.
                    pedido_de_lousa = ler_pedido_de_lousa()
                    if (
                        pedido_de_lousa is not None
                        and pedido_de_lousa != ultima_lousa_atendida
                    ):
                        # Marca como atendido ANTES de decidir se captura. Um
                        # pedido feito fora do modo Lousa e' descartado aqui e
                        # nunca mais volta — se ficasse pendente, trocar pra
                        # Lousa dez minutos depois dispararia uma foto que o
                        # professor pediu noutro contexto e ja esqueceu.
                        ultima_lousa_atendida = pedido_de_lousa
                        if modo_atual != modos.LOUSA:
                            logger.warning(
                                f"[lousa] captura pedida no modo {modo_atual} — "
                                "ignorada; o quadro so' e' guardado no modo Lousa"
                            )
                        elif _capturar_lousa_seguro(frame, sessao_id):
                            logger.info("[lousa] quadro capturado")

                    # Microfone pode ser ligado/desligado com a aula rodando.
                    # Lido no mesmo ritmo do modo (nao por frame) pra nao fazer
                    # I/O na taxa de quadros.
                    #
                    # `audio_em_vigor` carrega a escolha de um ciclo pro outro,
                    # comecando na que o professor fez na tela antes de ligar.
                    # Sem isso a escolha inicial morria no primeiro ciclo — ver
                    # o racional completo em _audio_pedido.
                    audio_em_vigor = _audio_pedido(audio_em_vigor)
                    if audio_em_vigor and gravador_audio is None and sessao_id is not None:
                        gravador_audio = _gravador_de_audio_seguro(sessao_id)
                    elif not audio_em_vigor and gravador_audio is not None:
                        if _parar_audio_seguro(gravador_audio, sessao_id):
                            audio_foi_transcrito = True
                        gravador_audio = None

                    # Estado ao vivo pro site ler via API (Task 5) — reusa os
                    # valores que ja estao em maos neste ciclo, sem recalcular.
                    # `ultimo_resultado or {}` cobre o modo sem engajamento e os
                    # primeiros segundos antes da primeira janela fechar:
                    # montar_estado usa .get com default em tudo que le dali.
                    try:
                        escrever_estado(
                            ESTADO_CAMERA_PATH,
                            montar_estado(
                                pid=os.getpid(),
                                turma=(
                                    {"id": turma_atual["id"], "nome": turma_atual["nome"]}
                                    if turma_atual is not None
                                    else None
                                ),
                                sessao_id=sessao_id,
                                presentes=len(ras_presentes),
                                total=(len(reconhecedor.roster) if reconhecedor is not None else 0),
                                resultado=(ultimo_resultado or {}),
                                fps=fps,
                                mqtt=mqtt_conectado,
                                modo=modo_atual,
                                audio_ativo=gravador_audio is not None,
                                iniciada_em=sessao_iniciada_em,
                                cadastro_desatualizado=cadastro_desatualizado,
                            ),
                        )
                    except Exception as erro:
                        # Estado ao vivo e secundario: falha ao grava-lo (disco cheio, permissao)
                        # nunca pode interromper a captura/chamada/engajamento da sessao.
                        logger.warning(f"[estado ao vivo] falha ao escrever estado_camera.json: {erro!r}")

                acoes_ia = None
                if estado_ia is not None:
                    acoes_ia = rodar_ciclo_ia(
                        estado_ia,
                        analise_ia,
                        functools.partial(_copia_para_analise, frame),
                        boxes,
                        mede_engajamento,
                        ultima_leitura_pose,
                        IA_VISAO_LOG_PATH,
                    )

                if painel is not None:
                    pedido_saida = painel.desenhar(
                        frame,
                        {
                            "boxes": boxes,
                            "rotulos": rotulos,
                            "boxes_celulares": boxes_celulares,
                            "reconhecimentos": reconhecimentos,
                            "resultado": ultimo_resultado,
                            "ras_presentes": ras_presentes,
                            "total_esperado": (len(reconhecedor.roster) if reconhecedor is not None else None),
                            "fps": fps,
                            "mqtt_conectado": mqtt_conectado,
                            "modo_calibracao": MODO_CALIBRACAO,
                            "modo": modo_atual,
                            "acoes_ia": acoes_ia,
                            "status_ia": (
                                estado_ia.texto_status(mede_engajamento) if estado_ia is not None else None
                            ),
                        },
                    )
                    if estado_ia is not None and painel.consumir_pedido_ia():
                        estado_ia.alternar()
                        logger.info(f"[ia-visao] tecla i: {estado_ia.texto_status(mede_engajamento)}")
                    if pedido_saida:
                        break
            except Exception as erro:
                # Falha isolada num frame nao pode derrubar a sessao inteira — registra
                # o erro (com stack trace no arquivo, pra investigar depois) e segue
                # pro proximo frame, mantendo chamada/engajamento rodando.
                logger.exception(f"[erro] falha ao processar frame, pulando para o proximo: {erro!r}")

            decorrido = time.time() - inicio
            espera = intervalo - decorrido
            if espera > 0:
                time.sleep(espera)

            # FPS real da iteracao (inclui o sleep) via media movel exponencial: suaviza
            # os picos de um frame pesado pontual. Protege divisao por zero (duracao ~0).
            duracao_iteracao = time.time() - inicio
            if duracao_iteracao > 0:
                fps_instantaneo = 1.0 / duracao_iteracao
                fps = fps_instantaneo if fps is None else 0.9 * fps + 0.1 * fps_instantaneo

    except KeyboardInterrupt:
        logger.info("Encerrando...")

    finally:
        # Para os trabalhadores ANTES de tudo: o de pose usa o extrator, que e'
        # fechado la' embaixo. O de rosto e' esperado terminar e o resultado
        # dele ainda e' registrado — um aluno reconhecido no ultimo segundo da
        # aula nao pode sair como falta so' porque a camera desligou no meio do
        # ciclo. Falha aqui nunca impede o resto do encerramento.
        if analise_pose is not None:
            analise_pose.encerrar()
        if analise_ia is not None:
            # espera_maxima=0: ninguem usa o resultado da IA no desligamento, e o
            # launcher mata o processo 10 s depois do pedido de parada (pulando
            # este finally); esperar ate' 5 s pelo Gemini atrasaria o encerramento
            # da sessao e o upload. A thread e' daemon, entao nao segura o processo.
            analise_ia.encerrar(espera_maxima=0)
        if analise_rosto is not None:
            try:
                analise_rosto.encerrar()
                leitura_final = analise_rosto.coletar()
                if leitura_final is not None:
                    _registrar_reconhecimentos(
                        leitura_final[1], sessao_id, ras_presentes, reconhecedor, mqtt_bus
                    )
            except Exception as erro:
                logger.warning(f"[chamada] falha ao registrar o ultimo reconhecimento: {erro!r}")

        # Antes de encerrar_sessao: fecha o WAV e dispara a transcricao no
        # processo separado. Fora do `if sessao_id` porque o gravador so' existe
        # quando ha sessao — e uma falha aqui nao pode impedir o encerramento
        # limpo da camera logo abaixo (a propria funcao ja engole excecao).
        if _parar_audio_seguro(gravador_audio, sessao_id):
            audio_foi_transcrito = True

        if sessao_id is not None:
            encerrar_sessao(sessao_id)
            # Registro do conteudo (feature C) SO' quando nao houve audio: com
            # audio, quem registra e' o pos-sessao, depois de a transcricao
            # ficar pronta — la' ele tem a fala, aqui so' teria o quadro.
            # Gravar aqui tambem produziria um registro pobre que o pos-sessao
            # depois nao substituiria.
            if not audio_foi_transcrito:
                try:
                    from cupcam.ia.registro_aula import registrar_conteudo_da_sessao

                    registrar_conteudo_da_sessao(sessao_id)
                except Exception as erro:
                    logger.warning(
                        f"[conteudo] falha ao registrar a sessao {sessao_id}: {erro!r}"
                    )
            # Insights (Fase 8) leem encerrada_em, entao rodam DEPOIS de encerrar.
            # Ficam num try/except proprio: se a geracao falhar, ainda precisamos
            # liberar camera/extrator/MQTT logo abaixo — um insight quebrado nunca
            # pode impedir o encerramento limpo da sessao.
            try:
                tipos = gerar_insights_da_sessao(sessao_id)
                logger.info(f"[insights] gerados ao encerrar a sessao {sessao_id}: {', '.join(tipos)}")
            except Exception as erro:
                logger.exception(f"[insights] falha ao gerar insights da sessao {sessao_id}: {erro!r}")
            if mqtt_bus is not None:
                mqtt_bus.publicar(
                    "sessao",
                    {"evento": "fim", "sessao_id": sessao_id, "timestamp": _agora_iso()},
                )
            # Sobe esta aula pro Turso, pra o professor ver ela no site sem o
            # notebook ligado. Vai DEPOIS dos insights de proposito: eles sao
            # parte do que ele abre pra ver.
            #
            # Quando a aula teve audio, a transcricao e o conteudo ainda estao
            # sendo processados noutro processo — quem sobe aquilo e' o
            # pos_sessao, quando termina.
            #
            # `sem_falhar` porque Wi-Fi caindo agora nao pode impedir a camera de
            # encerrar limpo; a proxima subida leva esta sessao como pendente.
            enviadas = subir_sem_falhar([sessao_id])
            if enviadas is not None:
                logger.info(
                    f"[turso] aula enviada ao encerrar a sessao {sessao_id}: "
                    f"{sum(enviadas.values())} linhas"
                )
        if camera is not None:
            camera.liberar()
        if extrator is not None:
            extrator.liberar()
        if mqtt_bus is not None:
            mqtt_bus.desconectar()
        if painel is not None:
            painel.fechar()
        # Arquivo ausente sinaliza pra API que a camera esta parada (Task 5).
        limpar_estado_camera()


if __name__ == "__main__":
    main()
