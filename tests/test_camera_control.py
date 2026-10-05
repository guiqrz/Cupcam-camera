import json
import os
import signal
import subprocess
import sys
import time

import pytest

import cupcam.web.camera_control as cc


@pytest.fixture
def caminhos(tmp_path, monkeypatch):
    estado = tmp_path / "estado_camera.json"
    pid = tmp_path / "camera.pid"
    monkeypatch.setattr(cc, "ESTADO_CAMERA_PATH", str(estado))
    monkeypatch.setattr(cc, "CAMERA_PID_PATH", str(pid))
    # ligar() reconcilia sessoes orfas antes de subir o processo. Estes testes
    # nao usam banco_temporario, entao sem o stub a chamada iria no cupcam.db
    # de verdade. Quem testa a reconciliacao em si e' test_banco.py; aqui so'
    # nos importa que ligar() a invoque (ver test_ligar_reconcilia_*).
    monkeypatch.setattr(cc, "reconciliar_sessoes_abertas", lambda: [])
    return {"estado": estado, "pid": pid}


def test_ler_estado_parada_quando_sem_arquivos(caminhos):
    assert cc.ler_estado() == {"rodando": False}


def test_ler_estado_rodando_le_o_json(caminhos, monkeypatch):
    caminhos["estado"].write_text(json.dumps({"fps": 9.0, "sessao_id": 6}), encoding="utf-8")
    caminhos["pid"].write_text("123", encoding="utf-8")
    monkeypatch.setattr(cc, "_pid_vivo", lambda pid: True)
    monkeypatch.setattr(cc, "_estado_fresco", lambda est: True)

    estado = cc.ler_estado()
    assert estado["rodando"] is True
    assert estado["fps"] == 9.0
    assert estado["sessao_id"] == 6


def test_ler_estado_iniciando_pid_vivo_sem_json(caminhos, monkeypatch):
    """Processo subiu (PID vivo) mas o boot ainda nao escreveu o estado:
    NAO devolve rodando:True com dict vazio (o app estouraria ao ler os
    campos). Devolve rodando:False + iniciando:True."""
    caminhos["pid"].write_text("123", encoding="utf-8")
    monkeypatch.setattr(cc, "_pid_vivo", lambda pid: True)
    # sem arquivo de estado no disco -> _ler_json_estado devolve None

    estado = cc.ler_estado()
    assert estado["rodando"] is False
    assert estado["iniciando"] is True
    # Nunca devolve campos de numero num estado iniciando.
    assert "media_pessoas" not in estado
    assert "turma" not in estado


def test_ler_estado_iniciando_quando_o_json_e_da_sessao_ANTERIOR(caminhos, monkeypatch):
    """O arquivo existe, mas descreve a captura que acabou de ser desligada.

    Cenario real (21/08/2026): o professor desliga, escolhe OUTRA turma e liga
    de novo. O processo novo leva ~10s pra escrever o primeiro estado (boot do
    YOLO + insightface), e nessa janela o estado_camera.json ainda e' o da
    sessao passada — com a turma passada.

    Sem esta regra a API respondia rodando:True com a turma ERRADA por ate' 27s
    medidos, e a tela mostrava "32TB - Teste rodando ha 3 minutos" pra quem
    tinha acabado de escolher 21TC. Pior que uma tela vazia: o professor
    acredita no que le'.

    O pid dentro do JSON e' o que denuncia: se nao e' o processo que estamos
    rodando agora, o estado e' de outra captura.
    """
    caminhos["estado"].write_text(
        json.dumps({"pid": 111, "turma": {"id": 2, "nome": "32TB - Teste"}, "sessao_id": 51}),
        encoding="utf-8",
    )
    caminhos["pid"].write_text("222", encoding="utf-8")  # processo NOVO
    monkeypatch.setattr(cc, "_pid_vivo", lambda pid: True)

    estado = cc.ler_estado()
    assert estado["rodando"] is False
    assert estado["iniciando"] is True
    # A turma velha NAO pode vazar pra tela.
    assert "turma" not in estado
    assert "sessao_id" not in estado


def test_ler_estado_rodando_quando_o_json_e_do_processo_atual(caminhos, monkeypatch):
    """O contraponto do teste acima: pid do JSON == pid gravado, entao o estado
    e' desta captura e vale."""
    caminhos["estado"].write_text(
        json.dumps({"pid": 222, "turma": {"id": 13, "nome": "21TC"}, "sessao_id": 52}),
        encoding="utf-8",
    )
    caminhos["pid"].write_text("222", encoding="utf-8")
    monkeypatch.setattr(cc, "_pid_vivo", lambda pid: True)

    estado = cc.ler_estado()
    assert estado["rodando"] is True
    assert estado["turma"]["nome"] == "21TC"


def test_ler_estado_aceita_json_sem_pid(caminhos, monkeypatch):
    """Estado escrito por uma versao anterior, sem o campo pid.

    Nao da pra provar que e' de outra captura, e recusar deixaria a tela em
    "iniciando" pra sempre depois de atualizar o CUPCAM com a camera ligada.
    Na duvida, o estado fresco vale — e' o comportamento de antes desta regra.
    """
    caminhos["estado"].write_text(json.dumps({"fps": 9.0, "sessao_id": 6}), encoding="utf-8")
    caminhos["pid"].write_text("222", encoding="utf-8")
    monkeypatch.setattr(cc, "_pid_vivo", lambda pid: True)
    monkeypatch.setattr(cc, "_estado_fresco", lambda est: True)

    estado = cc.ler_estado()
    assert estado["rodando"] is True
    assert estado["fps"] == 9.0


def test_ligar_dispara_processo_e_grava_pid(caminhos, monkeypatch):
    chamadas = []

    class FakePopen:
        def __init__(self, *a, **k):
            chamadas.append((a, k))
            self.pid = 4242

    monkeypatch.setattr(cc.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(cc, "_camera_ativa", lambda: False)

    resultado = cc.ligar()
    assert resultado["iniciando"] is True
    assert resultado["sessoes_reconciliadas"] == []
    assert caminhos["pid"].read_text(encoding="utf-8").strip() == "4242"

    # Reforco (item 3 do review): o FakePopen acima engole *a/**k, entao um cwd
    # errado (off-by-one no dirname) passaria silencioso sem capturar e assertar
    # os argumentos de verdade.
    args, kwargs = chamadas[0]
    assert args[0] == [sys.executable, "-m", "cupcam.main"]
    assert kwargs["creationflags"] == subprocess.CREATE_NEW_PROCESS_GROUP
    # Raiz esperada calculada a partir do proprio modulo (cupcam/web/camera_control.py
    # -> cupcam/web -> cupcam -> raiz), independente de onde o pytest roda.
    raiz_esperada = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(cc.__file__))))
    assert os.path.normpath(os.path.realpath(kwargs["cwd"])) == os.path.normpath(
        os.path.realpath(raiz_esperada)
    )
    # Sem turma escolhida, o ambiente do filho NAO carrega CUPCAM_TURMA_ID —
    # o main cai no automatico por horario.
    assert "CUPCAM_TURMA_ID" not in kwargs["env"]


def test_ligar_com_turma_injeta_id_no_ambiente(caminhos, monkeypatch):
    """ligar(turma_id=7) passa CUPCAM_TURMA_ID='7' pro processo filho."""
    chamadas = []

    class FakePopen:
        def __init__(self, *a, **k):
            chamadas.append((a, k))
            self.pid = 4243

    monkeypatch.setattr(cc.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(cc, "_camera_ativa", lambda: False)

    cc.ligar(turma_id=7)

    _args, kwargs = chamadas[0]
    assert kwargs["env"]["CUPCAM_TURMA_ID"] == "7"


def test_ligar_passa_audio_inicial_no_ambiente(caminhos, monkeypatch):
    """A escolha do microfone na tela viaja pro subprocess pelo ambiente, mesmo
    caminho de CUPCAM_MODO_INICIAL."""
    chamadas = []

    class FakePopen:
        def __init__(self, *a, **k):
            chamadas.append((a, k))
            self.pid = 4242

    monkeypatch.setattr(cc.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(cc, "_camera_ativa", lambda: False)

    cc.ligar(audio=True)

    _args, kwargs = chamadas[0]
    assert kwargs["env"]["CUPCAM_AUDIO_INICIAL"] == "1"


def test_ligar_sem_audio_nao_poe_a_variavel(caminhos, monkeypatch):
    """Sem escolha, a var nao existe e o main cai no padrao (desligado)."""
    chamadas = []

    class FakePopen:
        def __init__(self, *a, **k):
            chamadas.append((a, k))
            self.pid = 4243

    monkeypatch.setattr(cc.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(cc, "_camera_ativa", lambda: False)

    cc.ligar()

    _args, kwargs = chamadas[0]
    assert "CUPCAM_AUDIO_INICIAL" not in kwargs["env"]


def test_ligar_recusa_se_ja_rodando(caminhos, monkeypatch):
    monkeypatch.setattr(cc, "_camera_ativa", lambda: True)
    with pytest.raises(cc.CameraJaRodando):
        cc.ligar()


def test_ligar_reconcilia_sessoes_orfas_antes_de_subir(caminhos, monkeypatch):
    """A limpeza roda ANTES do Popen: a sessao nova nunca nasce com uma antiga aberta."""
    ordem = []

    class FakePopen:
        def __init__(self, *a, **k):
            ordem.append("popen")
            self.pid = 4244

    monkeypatch.setattr(cc.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(cc, "_camera_ativa", lambda: False)
    monkeypatch.setattr(
        cc, "reconciliar_sessoes_abertas", lambda: ordem.append("reconciliar") or [10]
    )

    resultado = cc.ligar()

    assert ordem == ["reconciliar", "popen"]
    assert resultado["sessoes_reconciliadas"] == [10]


def test_ligar_nao_reconcilia_com_camera_ativa(caminhos, monkeypatch):
    """Guard central: com a camera viva, uma sessao aberta esta LEGITIMAMENTE em
    andamento e nao pode ser fechada. Como a recusa vem antes da reconciliacao,
    o caminho de limpeza nunca e' alcancado."""
    chamou = []
    monkeypatch.setattr(cc, "_camera_ativa", lambda: True)
    monkeypatch.setattr(cc, "reconciliar_sessoes_abertas", lambda: chamou.append(True) or [])

    with pytest.raises(cc.CameraJaRodando):
        cc.ligar()

    assert chamou == []


def test_desligar_sem_processo_e_idempotente(caminhos):
    assert cc.desligar() == {"parado": False}


def test_desligar_manda_sinal_e_limpa_pid(caminhos, monkeypatch):
    caminhos["pid"].write_text("777", encoding="utf-8")
    monkeypatch.setattr(cc, "_pid_vivo", lambda pid: True)
    sinais = []
    monkeypatch.setattr(cc.os, "kill", lambda pid, sig: sinais.append((pid, sig)))
    monkeypatch.setattr(cc, "_esperar_morte", lambda pid, timeout: True)

    resultado = cc.desligar()
    assert resultado == {"parado": True}
    assert sinais[0][0] == 777
    assert not caminhos["pid"].exists()


def test_desligar_fallback_sigterm_se_nao_morre(caminhos, monkeypatch):
    """Item 1 do review: cobre o branch de fallback que o teste acima nao exercita
    (la' _esperar_morte sempre retorna True). Aqui o processo nao morre dentro do
    timeout, entao desligar() precisa mandar SIGTERM como ultimo recurso."""
    caminhos["pid"].write_text("999", encoding="utf-8")
    monkeypatch.setattr(cc, "_pid_vivo", lambda pid: True)
    sinais = []
    monkeypatch.setattr(cc.os, "kill", lambda pid, sig: sinais.append((pid, sig)))
    monkeypatch.setattr(cc, "_esperar_morte", lambda pid, timeout: False)

    resultado = cc.desligar()

    assert resultado == {"parado": True}
    assert sinais == [(999, signal.CTRL_BREAK_EVENT), (999, signal.SIGTERM)]
    assert not caminhos["pid"].exists()


def test_pid_vivo_detecta_processo_ja_encerrado(caminhos):
    """Processo REAL que ja terminou tem que ser lido como morto.

    Sem mock de proposito: o bug so' aparece contra o SO. No Windows,
    os.kill(pid, 0) sozinho nao serve — um processo encerrado cujo handle ainda
    exista responde como vivo, e o PID demora a ser reciclado. E' o que fazia
    desligar() esperar os 10s inteiros mesmo quando a camera ja tinha encerrado
    direitinho.
    """
    processo = subprocess.Popen([sys.executable, "-c", "pass"])
    processo.wait()

    assert cc._pid_vivo(processo.pid) is False


def test_pid_vivo_detecta_processo_rodando():
    """Contraprova do teste acima: processo de verdade vivo continua dando True."""
    processo = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert cc._pid_vivo(processo.pid) is True
    finally:
        processo.kill()
        processo.wait()


def test_esperar_morte_retorna_logo_quando_o_processo_ja_morreu(caminhos):
    """_esperar_morte nao pode gastar o timeout inteiro com um processo ja morto.

    Mede o tempo de parede: antes do fix, o zumbi era lido como vivo e a funcao
    so' voltava depois do timeout completo. O limite generoso (2s pra um timeout
    de 10s) evita teste instavel em maquina lenta e ainda reprova o bug.
    """
    processo = subprocess.Popen([sys.executable, "-c", "pass"])
    processo.wait()

    inicio = time.monotonic()
    resultado = cc._esperar_morte(processo.pid, timeout=10.0)
    decorrido = time.monotonic() - inicio

    assert resultado is True
    assert decorrido < 2.0, f"gastou {decorrido:.1f}s esperando um processo ja morto"


def test_desligar_tolera_processo_que_morreu_durante_a_espera(caminhos, monkeypatch):
    """O CTRL_BREAK funcionou e o processo morreu, mas _esperar_morte nao percebeu.

    No Windows, os.kill(pid, 0) so' falha se o PID nao existir mais: um processo
    ja encerrado cujo handle ainda esta aberto (zumbi) continua respondendo como
    vivo, entao _esperar_morte estoura o timeout mesmo com o encerramento tendo
    dado certo. O SIGTERM de ultimo recurso cai num processo morto e o Windows
    devolve PermissionError(13, 'Acesso negado') — que subia sem tratamento e
    virava HTTP 500 no botao "Desligar" do app, mesmo com a camera ja parada.
    """
    caminhos["pid"].write_text("555", encoding="utf-8")
    monkeypatch.setattr(cc, "_pid_vivo", lambda pid: True)
    monkeypatch.setattr(cc, "_esperar_morte", lambda pid, timeout: False)

    def kill_que_recusa(pid, sig):
        if sig == signal.SIGTERM:
            raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(cc.os, "kill", kill_que_recusa)

    resultado = cc.desligar()

    assert resultado == {"parado": True}
    assert not caminhos["pid"].exists(), "o PID precisa ser limpo mesmo nesse caminho"


def test_ler_estado_parada_com_json_velho_no_disco(caminhos):
    """Item 2 do review: processo morreu, mas o estado_camera.json de uma sessao
    anterior ainda esta no disco com timestamp antigo. _estado_fresco roda de
    verdade (nao mockada) pra provar que o timestamp velho e' rejeitado — sem isso
    ler_estado() vazaria estado velho como se a camera estivesse viva."""
    caminhos["estado"].write_text(
        json.dumps({"atualizado_em": "2020-01-01T00:00:00", "fps": 9.0}),
        encoding="utf-8",
    )
    # Sem pid gravado: cobre o caso mais comum (processo morreu e nem deixou pid,
    # ou o pid ja foi limpo por um desligar() anterior).
    assert cc.ler_estado() == {"rodando": False}


def test_ligar_com_professor_injeta_id_no_ambiente(caminhos, monkeypatch):
    """ligar(professor_id=5) passa CUPCAM_PROFESSOR_ID='5': a sessao nasce com dono."""
    chamadas = []

    class FakePopen:
        def __init__(self, *a, **k):
            chamadas.append((a, k))
            self.pid = 4244

    monkeypatch.setattr(cc.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(cc, "_camera_ativa", lambda: False)

    cc.ligar(professor_id=5)

    _args, kwargs = chamadas[0]
    assert kwargs["env"]["CUPCAM_PROFESSOR_ID"] == "5"


def test_ligar_sem_professor_nao_injeta(caminhos, monkeypatch):
    chamadas = []

    class FakePopen:
        def __init__(self, *a, **k):
            chamadas.append((a, k))
            self.pid = 4245

    monkeypatch.setattr(cc.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(cc, "_camera_ativa", lambda: False)
    monkeypatch.delenv("CUPCAM_PROFESSOR_ID", raising=False)

    cc.ligar()

    _args, kwargs = chamadas[0]
    assert "CUPCAM_PROFESSOR_ID" not in kwargs["env"]
