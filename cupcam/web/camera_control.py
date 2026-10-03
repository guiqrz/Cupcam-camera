"""Ciclo de vida do processo cupcam.main, comandado pela API.

A API NUNCA abre a camera — ela dispara cupcam.main como processo filho
separado e o controla pelo PID. main permanece um programa autonomo; aqui so'
o ligamos, desligamos e lemos o estado que ele escreve.

Instancia unica: a webcam e' exclusiva. ligar() recusa se ja ha camera viva,
detectada por PID vivo OU estado_camera.json fresco (cobre camera ligada por um
`py -m cupcam.main` manual, sem pid nosso).

Parada limpa: CTRL_BREAK_EVENT chega no main como SIGBREAK, que la' esta
registrado pra levantar KeyboardInterrupt (ver cupcam/main.py) — o finally
encerra a sessao, gera insights e libera a camera.

Se o processo nao morrer dentro de _TIMEOUT_PARADA_SEGUNDOS, vem o SIGTERM, que
no Windows e' TerminateProcess: mata na hora, SEM rodar o finally. A sessao fica
sem encerrada_em e sem insights; o banco nao corrompe (o WAL cobre isso). E' so'
pra processo travado de verdade.

Essa sessao meio-aberta (que tambem sobra de crash ou queda de energia) e'
recuperada no ligar() seguinte, por reconciliar_sessoes_abertas: sem camera em
execucao, nenhuma sessao aberta pode estar legitimamente em andamento. Os
insights daquela sessao continuam perdidos — so' o `finally` os gera.

Tradeoff aceito: existe uma janela TOCTOU minima entre checar _pid_vivo e
enviar o sinal, onde o PID poderia em teoria ja ter sido reciclado pelo SO
pra outro processo — aceitavel de proposito por ser app local single-user,
sem adversario tentando explorar a corrida.
"""

import datetime
import json
import os
import signal
import subprocess
import sys
import time

from cupcam.config import CAMERA_PID_PATH, ESTADO_CAMERA_PATH
from cupcam.persistencia.banco import reconciliar_sessoes_abertas
from cupcam.audio.comando_audio import limpar_comando_audio
from cupcam.web.comando_lousa import limpar_pedido as limpar_pedido_de_lousa
from cupcam.web.comando_modo import limpar_modo

if sys.platform == "win32":
    import ctypes

_FRESCOR_MAXIMO_SEGUNDOS = 3.0
_TIMEOUT_PARADA_SEGUNDOS = 10.0
_FORMATO_TIMESTAMP = "%Y-%m-%dT%H:%M:%S"

# Constantes do Win32 usadas por _pid_vivo. GetExitCodeProcess devolve
# STILL_ACTIVE enquanto o processo roda; PROCESS_QUERY_LIMITED_INFORMATION e' o
# direito minimo pra consultar isso.
_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class CameraJaRodando(Exception):
    """ligar() chamado com uma camera ja em execucao."""


def _pid_vivo(pid):
    """True se o processo com esse PID ainda esta em execucao.

    No Windows perguntamos o codigo de saida direto ao SO: STILL_ACTIVE (259)
    significa rodando, qualquer outro valor significa que ja terminou. E' preciso
    porque os.kill(pid, 0) nao serve pra isso aqui — um processo ENCERRADO cujo
    handle ainda exista em algum lugar continua respondendo como vivo, e era isso
    que fazia _esperar_morte gastar os 10s inteiros (e ainda concluir errado) toda
    vez que a camera encerrava normalmente.

    Fora do Windows vale o os.kill(pid, 0) de sempre: sem erro = vivo,
    ProcessLookupError/OSError = morto.
    """
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    kernel32 = ctypes.windll.kernel32
    # PROCESS_QUERY_LIMITED_INFORMATION: o direito minimo pra ler o codigo de
    # saida. Nao permite mexer no processo, so' perguntar como ele esta.
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        # Sem handle nao ha processo consultavel (PID inexistente ou sem acesso):
        # nos dois casos nao e' a nossa camera rodando.
        return False
    try:
        codigo = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(codigo)):
            return False
        return codigo.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _estado_fresco(estado):
    """True se atualizado_em esta dentro da janela de frescor (camera viva)."""
    marca = estado.get("atualizado_em")
    if marca is None:
        return False
    try:
        quando = datetime.datetime.strptime(marca, _FORMATO_TIMESTAMP)
    except ValueError:
        return False
    idade = (datetime.datetime.now() - quando).total_seconds()
    return idade <= _FRESCOR_MAXIMO_SEGUNDOS


def _ler_json_estado():
    """Conteudo do estado_camera.json, ou None se ausente/ilegivel."""
    try:
        with open(ESTADO_CAMERA_PATH, encoding="utf-8") as arquivo:
            return json.load(arquivo)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _pid_gravado():
    """PID em camera.pid, ou None se ausente/invalido."""
    try:
        with open(CAMERA_PID_PATH, encoding="utf-8") as arquivo:
            return int(arquivo.read().strip())
    except (FileNotFoundError, ValueError):
        return None


def _camera_ativa():
    """Ha camera rodando agora? PID nosso vivo OU estado fresco (camera manual)."""
    pid = _pid_gravado()
    if pid is not None and _pid_vivo(pid):
        return True
    estado = _ler_json_estado()
    return estado is not None and _estado_fresco(estado)


def _esperar_morte(pid, timeout):
    """Espera ate `timeout`s o PID morrer. True se morreu, False se ainda vivo."""
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        if not _pid_vivo(pid):
            return True
        time.sleep(0.2)
    return not _pid_vivo(pid)


def ligar(turma_id=None, modo=None, audio=None, professor_id=None):
    """Dispara cupcam.main como processo filho desacoplado. Recusa se ja rodando.

    turma_id (opcional): turma escolhida a mao na tela de Camera. Passada ao
    main via CUPCAM_TURMA_ID no ambiente. None = o main escolhe automatico por
    horario (comportamento padrao de producao).

    modo (opcional): modo inicial da captura (ver cupcam/modos.py), tambem
    escolhido a mao antes de ligar. None = o main sobe no padrao (Aula).

    audio (opcional): True se o professor marcou o microfone antes de ligar.
    None/False = a captura sobe sem gravar audio.

    professor_id (opcional): quem ligou, mandado pela ponte da Vercel (papeis,
    03/10/2026). Vai ao main por CUPCAM_PROFESSOR_ID e vira o dono da sessao.
    """
    if _camera_ativa():
        raise CameraJaRodando("uma camera ja esta em execucao")

    # Cada captura comeca do zero: um comando de modo deixado pela sessao
    # anterior nao pode calar o engajamento da proxima aula. O modo inicial
    # escolhido a mao vai por ambiente, nao por este arquivo.
    limpar_modo()
    # O mesmo pro microfone, com um motivo mais forte: um comando esquecido de
    # ontem faria a aula de hoje gravar audio sem ninguem ter pedido. Toda
    # captura comeca com o microfone DESLIGADO.
    limpar_comando_audio()
    # E o mesmo pra lousa, pelo motivo mais forte dos tres: um clique esquecido
    # de ontem viraria uma FOTO da sala de hoje, tirada sem ninguem pedir.
    limpar_pedido_de_lousa()

    # Daqui pra baixo nao ha camera em execucao, entao NENHUMA sessao aberta no
    # banco pode estar legitimamente em andamento: o que sobrou e' orfao de um
    # processo morto sem rodar o finally (ver reconciliar_sessoes_abertas). Este
    # e' o unico ponto do sistema onde essa garantia existe de graca — por isso
    # a limpeza mora aqui, e nao na subida da API, que pode ocorrer com a camera
    # ja rodando. Fechar antes do Popen tambem evita a sessao nova nascer com
    # uma antiga ainda aberta, que era o que acontecia no banco real.
    reconciliadas = reconciliar_sessoes_abertas()

    # Ambiente do filho: herda o nosso e, se veio turma escolhida, injeta o id.
    # So' setamos quando ha escolha — sem a var, o main cai no automatico.
    ambiente = os.environ.copy()
    if turma_id is not None:
        ambiente["CUPCAM_TURMA_ID"] = str(turma_id)
    if modo is not None:
        ambiente["CUPCAM_MODO_INICIAL"] = str(modo)
    if professor_id is not None:
        ambiente["CUPCAM_PROFESSOR_ID"] = str(professor_id)
    else:
        # Uma var herdada do ambiente da API nao pode dar dono a sessao de
        # ninguem: so' vale o id que veio NESTE pedido.
        ambiente.pop("CUPCAM_PROFESSOR_ID", None)
    if audio:
        # So' quando True: sem a var, o main cai no padrao (desligado). Passar
        # "0" seria equivalente, mas a ausencia deixa o padrao explicito.
        ambiente["CUPCAM_AUDIO_INICIAL"] = "1"
    # CREATE_NEW_PROCESS_GROUP: necessario pra depois enviar CTRL_BREAK_EVENT so'
    # a este processo. DETACHED nao — queremos que ele sobreviva se a API cair,
    # o que ja acontece por ser um processo separado sem esperar por ele.
    processo = subprocess.Popen(
        [sys.executable, "-m", "cupcam.main"],
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        cwd=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        env=ambiente,
    )
    with open(CAMERA_PID_PATH, "w", encoding="utf-8") as arquivo:
        arquivo.write(str(processo.pid))
    # sessoes_reconciliadas: ids das sessoes orfas fechadas nesta chamada. Quase
    # sempre vazia; quando nao esta, houve um encerramento sujo antes.
    return {"iniciando": True, "sessoes_reconciliadas": reconciliadas}


def desligar():
    """Para a camera limpo (CTRL_BREAK). Idempotente: {"parado": False} se nada roda."""
    pid = _pid_gravado()
    if pid is None or not _pid_vivo(pid):
        _limpar_pid()
        limpar_modo()
        limpar_comando_audio()
        limpar_pedido_de_lousa()
        return {"parado": False}
    os.kill(pid, signal.CTRL_BREAK_EVENT)
    if not _esperar_morte(pid, _TIMEOUT_PARADA_SEGUNDOS):
        # Ultimo recurso, para um processo que travou de verdade e nao respondeu
        # ao CTRL_BREAK. No Windows, SIGTERM vira TerminateProcess: mata na hora,
        # SEM rodar o finally do main — a sessao fica sem encerrada_em e sem
        # insights. Nao corrompe o banco (o WAL cobre isso), so' perde o
        # fechamento limpo.
        #
        # O except cobre a corrida: entre _esperar_morte desistir e o sinal sair,
        # o processo pode ter terminado sozinho. Ai o Windows recusa o SIGTERM
        # com PermissionError, ou o PID ja sumiu (ProcessLookupError) — nos dois
        # casos o processo nao esta mais rodando, que era o objetivo. Sem isso a
        # excecao subia e virava HTTP 500 no botao "Desligar".
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            # Cobre PermissionError (processo zumbi) e ProcessLookupError (PID
            # ja sumiu): nos dois casos o processo nao esta mais rodando, que e'
            # justamente o que desligar() queria.
            pass
    _limpar_pid()
    # Sem camera rodando o comando nao tem quem o leia: deixa-lo pendurado so'
    # criaria um arquivo enganoso ate' o proximo Ligar.
    limpar_modo()
    limpar_comando_audio()
    limpar_pedido_de_lousa()
    return {"parado": True}


def _limpar_pid():
    try:
        os.remove(CAMERA_PID_PATH)
    except FileNotFoundError:
        pass


def _estado_de_outra_captura(estado):
    """O estado no disco descreve uma captura que nao e' a que roda agora?

    POR QUE EXISTE (21/08/2026): o professor desliga, escolhe OUTRA turma e liga
    de novo. O processo novo leva ~10s pra escrever o primeiro estado (boot do
    YOLO + insightface), e nessa janela o estado_camera.json ainda e' o da
    sessao passada. Sem esta checagem, a API respondia rodando:True com a turma
    ERRADA por ate' 27s medidos — a tela dizia "32TB - Teste rodando ha 3
    minutos" pra quem tinha acabado de escolher 21TC.

    E' pior que uma tela vazia: nada denuncia o erro, entao o professor acredita
    no que le'. Melhor dizer "iniciando" por 10s do que mentir por 27.

    O pid dentro do JSON e' quem denuncia: cada captura escreve o proprio. Se
    nao bate com o pid gravado em camera.pid, o estado e' de outra.

    JSON sem o campo pid nao conta como de outra captura: foi escrito por uma
    versao anterior do CUPCAM, e recusa-lo deixaria a tela em "iniciando" pra
    sempre depois de uma atualizacao com a camera ligada.
    """
    pid_do_estado = estado.get("pid")
    if pid_do_estado is None:
        return False
    return pid_do_estado != _pid_gravado()


def ler_estado():
    """Estado ao vivo pro app. Tres situacoes:

    - parada:    {"rodando": False}
    - iniciando: {"rodando": False, "iniciando": True} — o processo ja subiu
                 (PID vivo), mas o boot dos modelos (YOLO + insightface) ainda
                 nao escreveu o primeiro estado_camera.json. Dura alguns segundos.
    - rodando:   {"rodando": True, ...campos do estado...} — SO' quando ha um
                 estado real escrito. Nunca devolvemos rodando:True sem os campos,
                 senao o app tentaria ler media_pessoas/turma/chamada de um dict
                 vazio e estouraria.
    """
    if not _camera_ativa():
        return {"rodando": False}
    estado = _ler_json_estado()
    if not estado or _estado_de_outra_captura(estado):
        # Processo vivo, mas ainda sem o primeiro estado DESTA captura escrito:
        # esta iniciando. Os dois casos caem aqui de proposito — ver
        # _estado_de_outra_captura.
        return {"rodando": False, "iniciando": True}
    return {"rodando": True, **estado}
