import datetime
import logging
import os
import signal
import sys
import time
from logging.handlers import RotatingFileHandler

from cupcam.analytics.aggregator import Agregador
from cupcam.analytics.celular import aplicar_deteccao_celular
from cupcam.analytics.classifier import Classificador
from cupcam.analytics.insights import gerar_insights_da_sessao
from cupcam.capture.camera import Camera
from cupcam.comunicacao.mqtt import CupcamMQTT
from cupcam.gestao.entrada import processar_entrada
from cupcam.persistencia.banco import (
    buscar_aula_atual,
    buscar_turma_por_id,
    encerrar_sessao,
    inicializar_banco,
    iniciar_sessao,
    marcar_presenca,
    registrar_engajamento,
)
from cupcam.reconhecimento.reconhecedor import Reconhecedor
from cupcam.vision.detector import Detector
from cupcam.vision.landmarks import ExtractorLandmarks
from cupcam.visualizacao.painel import Painel
from cupcam.web.estado_camera import escrever_estado, montar_estado
from cupcam.config import (
    ATUALIZACAO_AGREGACAO_SEGUNDOS,
    ESTADO_CAMERA_PATH,
    FPS_ALVO,
    INTERVALO_VERIFICACAO_ENTRADA_SEGUNDOS,
    LOG_PATH,
    MODO_CALIBRACAO,
    MOSTRAR_DEBUG,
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


def main():
    logger = _configurar_logging()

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
    sessao_id = None
    mqtt_bus = None
    painel = None

    try:
        camera = Camera()
        detector = Detector()
        extrator = ExtractorLandmarks()
        classificador = Classificador()
        agregador = Agregador()
        intervalo = 1.0 / FPS_ALVO

        mqtt_bus = CupcamMQTT()
        # Guardamos o resultado da conexao: o painel mostra o status MQTT, e' o
        # mesmo bool decidido aqui (nao ha reconexao no meio da sessao hoje).
        mqtt_conectado = mqtt_bus.conectar()
        if mqtt_conectado:
            logger.info("MQTT conectado.")
        else:
            logger.warning("MQTT indisponivel — sistema continua sem tempo real (SQLite segue normalmente).")

        inicializar_banco()
        # Selecao da turma: por padrao, automatica por sala+horario (principio
        # "zero interacao do professor"). Mas se a API disparou o main com uma
        # turma escolhida a mao (CUPCAM_TURMA_ID no ambiente — a tela de Camera
        # deixa o professor escolher, util pra apresentar), essa escolha vence.
        # Turma escolhida que nao existe cai no automatico (nao trava a captura).
        # ADAPTACAO MINIMA DA TASK 3 (a Task 4 reescreve este trecho de verdade):
        # buscar_turma_atual saiu do banco.py, quem acha a agenda agora e'
        # buscar_aula_atual — mas ela devolve as colunas da AULA (aula_id,
        # turma_id, turma_nome), e o resto desta funcao le turma_atual["id"] /
        # ["nome"] / ["sala_id"]. Traduzimos a Row da aula pro formato que o codigo
        # daqui pra baixo ja espera, em vez de mexer nas ~8 leituras espalhadas.
        # A Task 4 e' que vai usar aula_id de verdade (gravar na sessao, materia
        # no painel); aqui so' mantemos o comportamento atual funcionando.
        turma_atual = _turma_escolhida()
        if turma_atual is None:
            aula_atual = buscar_aula_atual(SALA_ID)
            if aula_atual is not None:
                turma_atual = {
                    "id": aula_atual["turma_id"],
                    "nome": aula_atual["turma_nome"],
                    "sala_id": aula_atual["sala_id"],
                }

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
        ultima_verificacao_entrada = time.monotonic()

        ultimo_resultado = None  # ultimo resultado do agregador (pro painel)
        ultimo_resultado_texto = "Turma: aguardando dados..."
        celular_presente_anteriormente = False
        fps = None  # media movel do FPS real; None ate a primeira iteracao completa

        if turma_atual is not None:
            reconhecedor = Reconhecedor(turma_atual["id"])
            sessao_id = iniciar_sessao(turma_atual["id"])
            logger.info(f"Chamada ativa: turma '{turma_atual['nome']}' (sessao {sessao_id})")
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

        while True:
            inicio = time.time()

            frame = camera.ler_frame()
            if frame is None:
                break

            try:
                boxes, boxes_celulares = detector.detectar_pessoas_e_celulares(frame)
                landmarks = extrator.extrair(frame, boxes)
                rotulos_pose = classificador.classificar_lote(landmarks)
                rotulos = aplicar_deteccao_celular(rotulos_pose, boxes, landmarks, boxes_celulares)

                if boxes_celulares:
                    logger.debug(
                        f"[debug celular] {len(boxes_celulares)} celular(es) detectado(s) "
                        f"| pose sozinha dizia: {rotulos_pose} | com celular: {rotulos}"
                    )

                # "eventos" e' pra transicoes pontuais (celular apareceu/sumiu), nao o estado
                # a cada frame — sem isso, um celular parado na mesa publicaria a 15Hz.
                celular_presente_agora = bool(boxes_celulares)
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

                agregador.adicionar(rotulos)

                reconhecimentos = None
                # Reconhecimento facial e mais pesado que a classificacao de pose, entao
                # roda no mesmo ritmo do agregador (nao a cada frame) e so pra quem ainda
                # nao foi confirmado presente nesta sessao.
                if reconhecedor is not None and time.monotonic() - ultimo_reconhecimento >= ATUALIZACAO_AGREGACAO_SEGUNDOS:
                    ultimo_reconhecimento = time.monotonic()
                    # Recarrega do banco a cada ciclo — pega aluno cadastrado/movido pra
                    # turma depois que a sessao ja comecou, sem precisar reiniciar (Fase 6).
                    reconhecedor.atualizar_roster()
                    # Versao detalhada: alem do RA, traz similaridade/candidato pro painel
                    # (modo calibracao). A logica de presenca so' precisa do RA, entao
                    # extraimos ele da mesma lista — comportamento identico ao de antes.
                    reconhecimentos = reconhecedor.reconhecer_lote_detalhado(frame, boxes)
                    ras_detectados = [det["ra"] for det in reconhecimentos]
                    for ra in ras_detectados:
                        if ra is not None and ra not in ras_presentes:
                            ras_presentes.add(ra)
                            marcar_presenca(sessao_id, ra)
                            logger.info(f"[chamada] presenca confirmada: {ra}")

                    mqtt_bus.publicar(
                        "chamada",
                        {
                            "timestamp": _agora_iso(),
                            "sessao_id": sessao_id,
                            "total_detectados": len(ras_presentes),
                            "total_esperado": len(reconhecedor.roster),
                        },
                    )

                # Fase 7: fila de cadastro/gestao automatico (entrada/) — checada num
                # ritmo bem mais espacado que reconhecimento/engajamento, ja que
                # cadastro nao e' uma operacao com pressa de segundos.
                if time.monotonic() - ultima_verificacao_entrada >= INTERVALO_VERIFICACAO_ENTRADA_SEGUNDOS:
                    ultima_verificacao_entrada = time.monotonic()
                    processar_entrada()

                resultado = agregador.calcular_se_pronto()
                if resultado is not None:
                    ultimo_resultado = resultado  # guarda pro painel (barras de percentual)
                    ultimo_resultado_texto = _formatar_resultado(resultado)
                    logger.info(ultimo_resultado_texto)
                    # FPS medio junto do resultado, em DEBUG: da' um rastro de desempenho
                    # com N pessoas no arquivo, sem poluir o INFO a cada leitura.
                    logger.debug(f"[desempenho] fps medio ~= {fps:.1f}" if fps is not None else "[desempenho] fps medio ~= --")
                    registrar_engajamento(sala_ativa, resultado["media_pessoas_por_frame"], resultado["percentuais"])
                    # Estado ao vivo pro site ler via API (Task 5) — reusa os mesmos
                    # valores que ja estao em maos neste ciclo, sem recalcular nada.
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
                                resultado=resultado,
                                fps=fps,
                                mqtt=mqtt_conectado,
                            ),
                        )
                    except Exception as erro:
                        # Estado ao vivo e secundario: falha ao grava-lo (disco cheio, permissao)
                        # nunca pode interromper a captura/chamada/engajamento da sessao.
                        logger.warning(f"[estado ao vivo] falha ao escrever estado_camera.json: {erro!r}")
                    mqtt_bus.publicar(
                        "engajamento",
                        {
                            "timestamp": _agora_iso(),
                            "media_pessoas_por_frame": resultado["media_pessoas_por_frame"],
                            "percentuais": resultado["percentuais"],
                        },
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
                        },
                    )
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
        if sessao_id is not None:
            encerrar_sessao(sessao_id)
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
