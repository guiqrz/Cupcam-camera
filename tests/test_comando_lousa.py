"""Canal de pedido de captura do quadro: API escreve, main le.

O que estes testes protegem, alem do ida-e-volta: o pedido carrega um ID, e e'
o id que faz o "ler de novo" funcionar. Com um booleano, o main atenderia o
mesmo pedido a cada ciclo (captura em loop) ou nunca mais atenderia depois de
limpar (segundo pedido perdido).
"""

import json

from cupcam.web import comando_lousa


def test_sem_arquivo_nao_ha_pedido(tmp_path):
    """Nenhum pedido pendente e' o estado normal: a captura so' acontece quando
    o professor aperta o botao."""
    assert comando_lousa.ler_pedido(str(tmp_path / "nao_existe.json")) is None


def test_pedir_e_ler_de_volta(tmp_path):
    caminho = str(tmp_path / "lousa.json")

    pedido = comando_lousa.pedir_captura(caminho)

    assert comando_lousa.ler_pedido(caminho) == pedido


def test_cada_pedido_tem_id_diferente(tmp_path):
    """E' o coracao do "ler de novo": dois pedidos seguidos precisam ser
    distinguiveis, senao o segundo parece o primeiro e o main o ignora."""
    caminho = str(tmp_path / "lousa.json")

    primeiro = comando_lousa.pedir_captura(caminho)
    segundo = comando_lousa.pedir_captura(caminho)

    assert primeiro != segundo
    assert comando_lousa.ler_pedido(caminho) == segundo


def test_json_corrompido_nao_vira_pedido(tmp_path):
    """Lixo em disco nunca pode disparar uma captura: no pior caso nao acontece
    nada, em vez de o sistema gravar uma imagem que ninguem pediu."""
    caminho = tmp_path / "lousa.json"
    caminho.write_text("{quebrado", encoding="utf-8")

    assert comando_lousa.ler_pedido(str(caminho)) is None


def test_json_que_nao_e_objeto_nao_vira_pedido(tmp_path):
    caminho = tmp_path / "lousa.json"
    caminho.write_text(json.dumps(["captura"]), encoding="utf-8")

    assert comando_lousa.ler_pedido(str(caminho)) is None


def test_pedido_sem_id_e_ignorado(tmp_path):
    """Sem id nao ha como saber se ja foi atendido — atender assim mesmo
    arriscaria capturar em loop a cada ciclo."""
    caminho = tmp_path / "lousa.json"
    caminho.write_text(json.dumps({"outra_coisa": 1}), encoding="utf-8")

    assert comando_lousa.ler_pedido(str(caminho)) is None


def test_pedido_com_id_vazio_e_ignorado(tmp_path):
    caminho = tmp_path / "lousa.json"
    caminho.write_text(json.dumps({"id": ""}), encoding="utf-8")

    assert comando_lousa.ler_pedido(str(caminho)) is None


def test_limpar_e_idempotente(tmp_path):
    """Ligar limpa o pedido pendente; chamar sem arquivo nenhum nao pode estourar."""
    caminho = str(tmp_path / "lousa.json")
    comando_lousa.pedir_captura(caminho)

    comando_lousa.limpar_pedido(caminho)
    comando_lousa.limpar_pedido(caminho)

    assert comando_lousa.ler_pedido(caminho) is None


def test_escrita_nao_deixa_arquivo_temporario(tmp_path):
    """Escrita atomica: o main pode ler exatamente no instante em que a API
    escreve, e um JSON lido pela metade derrubaria o ciclo da captura."""
    caminho = tmp_path / "lousa.json"

    comando_lousa.pedir_captura(str(caminho))

    assert not (tmp_path / "lousa.json.tmp").exists()


def test_ligar_nao_herda_pedido_da_captura_anterior(monkeypatch, tmp_path):
    """Um clique esquecido de ontem nao pode virar uma foto da sala de hoje.

    E' a mesma regra que ja vale pro modo e pro microfone, com a consequencia
    mais seria das tres: aqui o que vazaria de uma captura pra outra e' uma
    IMAGEM gravada sem ninguem ter pedido.
    """
    from cupcam.web import camera_control

    caminho = str(tmp_path / "lousa.json")
    comando_lousa.pedir_captura(caminho)
    monkeypatch.setattr(camera_control, "limpar_pedido_de_lousa", lambda: comando_lousa.limpar_pedido(caminho))
    # Nao deixa o teste subir camera de verdade: so' queremos o efeito das
    # limpezas que ligar() faz antes de qualquer processo nascer.
    monkeypatch.setattr(camera_control, "_camera_ativa", lambda: False)
    monkeypatch.setattr(camera_control, "limpar_modo", lambda: None)
    monkeypatch.setattr(camera_control, "limpar_comando_audio", lambda: None)
    monkeypatch.setattr(camera_control, "reconciliar_sessoes_abertas", lambda: [])
    monkeypatch.setattr(camera_control.subprocess, "Popen", lambda *a, **k: _ProcessoFalso())
    monkeypatch.setattr(camera_control, "_gravar_pid", lambda pid: None, raising=False)

    camera_control.ligar()

    assert comando_lousa.ler_pedido(caminho) is None


class _ProcessoFalso:
    """Dublê de subprocess.Popen: ligar() so' precisa de um pid."""

    pid = 4242
