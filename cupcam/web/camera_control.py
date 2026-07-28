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

_FRESCOR_MAXIMO_SEGUNDOS = 3.0
_TIMEOUT_PARADA_SEGUNDOS = 10.0
_FORMATO_TIMESTAMP = "%Y-%m-%dT%H:%M:%S"


class CameraJaRodando(Exception):
    """ligar() chamado com uma camera ja em execucao."""


def _pid_vivo(pid):
    """True se existe um processo com esse PID. os.kill(pid, 0) nao mata —
    so' testa: sem erro = vivo, ProcessLookupError/OSError = morto.

    Cuidado no Windows: um processo que ja encerrou mas cujo handle continua
    aberto (zumbi) ainda responde aqui como vivo, porque o PID so' some de vez
    quando o ultimo handle fecha. Por isso _esperar_morte pode estourar o
    timeout mesmo com o encerramento tendo funcionado — ver o tratamento do
    SIGTERM em desligar()."""
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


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


def ligar(turma_id=None):
    """Dispara cupcam.main como processo filho desacoplado. Recusa se ja rodando.

    turma_id (opcional): turma escolhida a mao na tela de Camera. Passada ao
    main via CUPCAM_TURMA_ID no ambiente. None = o main escolhe automatico por
    horario (comportamento padrao de producao).
    """
    if _camera_ativa():
        raise CameraJaRodando("uma camera ja esta em execucao")
    # Ambiente do filho: herda o nosso e, se veio turma escolhida, injeta o id.
    # So' setamos quando ha escolha — sem a var, o main cai no automatico.
    ambiente = os.environ.copy()
    if turma_id is not None:
        ambiente["CUPCAM_TURMA_ID"] = str(turma_id)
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
    return {"iniciando": True}


def desligar():
    """Para a camera limpo (CTRL_BREAK). Idempotente: {"parado": False} se nada roda."""
    pid = _pid_gravado()
    if pid is None or not _pid_vivo(pid):
        _limpar_pid()
        return {"parado": False}
    os.kill(pid, signal.CTRL_BREAK_EVENT)
    if not _esperar_morte(pid, _TIMEOUT_PARADA_SEGUNDOS):
        # Ultimo recurso, para um processo que travou e nao respondeu ao
        # CTRL_BREAK. No Windows, SIGTERM vira TerminateProcess: mata na hora,
        # SEM rodar o finally do main — a sessao fica sem encerrada_em e sem
        # insights. Nao corrompe o banco (o WAL cobre isso), so' perde o
        # fechamento limpo.
        #
        # O PermissionError e' esperado e nao e' erro: os.kill(pid, 0) do
        # _pid_vivo so' falha quando o PID sumiu de vez, entao um processo que
        # JA encerrou direitinho mas ainda tem handle aberto (zumbi) e' lido
        # como vivo e faz _esperar_morte estourar o timeout a toa. O SIGTERM
        # cai num processo morto e o Windows recusa com 'Acesso negado'. Antes
        # isso subia e virava HTTP 500 no botao "Desligar" com a camera ja
        # parada.
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            # Cobre PermissionError (processo zumbi) e ProcessLookupError (PID
            # ja sumiu): nos dois casos o processo nao esta mais rodando, que e'
            # justamente o que desligar() queria.
            pass
    _limpar_pid()
    return {"parado": True}


def _limpar_pid():
    try:
        os.remove(CAMERA_PID_PATH)
    except FileNotFoundError:
        pass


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
    if not estado:
        # Processo vivo, mas ainda sem o primeiro estado escrito: esta iniciando.
        return {"rodando": False, "iniciando": True}
    return {"rodando": True, **estado}
