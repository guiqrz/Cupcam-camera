import json
import os
import signal
import subprocess
import sys

import pytest

import cupcam.web.camera_control as cc


@pytest.fixture
def caminhos(tmp_path, monkeypatch):
    estado = tmp_path / "estado_camera.json"
    pid = tmp_path / "camera.pid"
    monkeypatch.setattr(cc, "ESTADO_CAMERA_PATH", str(estado))
    monkeypatch.setattr(cc, "CAMERA_PID_PATH", str(pid))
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


def test_ligar_dispara_processo_e_grava_pid(caminhos, monkeypatch):
    chamadas = []

    class FakePopen:
        def __init__(self, *a, **k):
            chamadas.append((a, k))
            self.pid = 4242

    monkeypatch.setattr(cc.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(cc, "_camera_ativa", lambda: False)

    resultado = cc.ligar()
    assert resultado == {"iniciando": True}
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


def test_ligar_recusa_se_ja_rodando(caminhos, monkeypatch):
    monkeypatch.setattr(cc, "_camera_ativa", lambda: True)
    with pytest.raises(cc.CameraJaRodando):
        cc.ligar()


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
