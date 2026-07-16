import cv2
import numpy as np
import pytest

import cupcam.gestao.alunos as alunos_mod
import cupcam.persistencia.banco as banco
from cupcam.gestao.alunos import (
    HistoricoExistente,
    cadastrar_aluno,
    deletar_aluno,
    gerar_embedding,
    mudar_turma,
)


class _RostoFalso:
    def __init__(self, embedding, bbox, det_score=0.99):
        self.embedding = embedding
        self.bbox = np.array(bbox, dtype="float32")
        self.det_score = det_score


class _AppFalso:
    """Substitui insightface.app.FaceAnalysis nos testes — nunca carrega modelo real."""

    def __init__(self, respostas):
        self._respostas = list(respostas)
        self.det_sizes_usados = []

    def prepare(self, ctx_id, det_size):
        self.det_sizes_usados.append(det_size)

    def get(self, imagem):
        return self._respostas.pop(0)


def _foto_valida(tmp_path):
    caminho = tmp_path / "foto.jpg"
    cv2.imwrite(str(caminho), np.zeros((100, 100, 3), dtype="uint8"))
    return caminho


def test_gerar_embedding_foto_inexistente():
    with pytest.raises(ValueError, match="nao encontrada"):
        gerar_embedding("caminho/que/nao/existe.jpg")


def test_gerar_embedding_sucesso(tmp_path, monkeypatch):
    caminho = _foto_valida(tmp_path)
    embedding_esperado = np.array([1.0, 0.0, 0.0], dtype="float32")
    app_falso = _AppFalso(respostas=[[_RostoFalso(embedding_esperado, (0, 0, 10, 10))]])
    monkeypatch.setattr(alunos_mod, "FaceAnalysis", lambda providers: app_falso)

    resultado = gerar_embedding(str(caminho))

    assert resultado == embedding_esperado.tobytes()


def test_gerar_embedding_sem_rosto_tenta_det_size_menor(tmp_path, monkeypatch):
    caminho = _foto_valida(tmp_path)
    embedding_esperado = np.array([0.0, 1.0, 0.0], dtype="float32")
    app_falso = _AppFalso(respostas=[[], [_RostoFalso(embedding_esperado, (0, 0, 10, 10))]])
    monkeypatch.setattr(alunos_mod, "FaceAnalysis", lambda providers: app_falso)

    resultado = gerar_embedding(str(caminho))

    assert resultado == embedding_esperado.tobytes()
    assert app_falso.det_sizes_usados == [(640, 640), (320, 320)]


def test_gerar_embedding_nenhum_rosto_mesmo_com_fallback(tmp_path, monkeypatch):
    caminho = _foto_valida(tmp_path)
    app_falso = _AppFalso(respostas=[[], []])
    monkeypatch.setattr(alunos_mod, "FaceAnalysis", lambda providers: app_falso)

    with pytest.raises(ValueError, match="nenhum rosto"):
        gerar_embedding(str(caminho))


def test_gerar_embedding_multiplos_rostos(tmp_path, monkeypatch):
    caminho = _foto_valida(tmp_path)
    rosto1 = _RostoFalso(np.zeros(3, dtype="float32"), (0, 0, 10, 10))
    rosto2 = _RostoFalso(np.zeros(3, dtype="float32"), (20, 20, 30, 30))
    app_falso = _AppFalso(respostas=[[rosto1, rosto2]])
    monkeypatch.setattr(alunos_mod, "FaceAnalysis", lambda providers: app_falso)

    with pytest.raises(ValueError, match="2 rostos detectados"):
        gerar_embedding(str(caminho))


def _criar_turma(conn, nome, sala_id="sala_32A"):
    cursor = conn.execute(
        "INSERT INTO turmas (nome, sala_id, dia_semana, hora_inicio, hora_fim) VALUES (?, ?, ?, ?, ?)",
        (nome, sala_id, 1, "08:00", "09:40"),
    )
    return cursor.lastrowid


def test_cadastrar_aluno_novo_nao_tem_turma_anterior(banco_temporario):
    with banco.get_connection() as conn:
        _criar_turma(conn, "32TB - Biologia")

    turma_anterior = cadastrar_aluno("32TB-01", "Ana", "32TB - Biologia", b"embedding-falso")

    assert turma_anterior is None
    with banco.get_connection() as conn:
        aluno = conn.execute("SELECT * FROM alunos WHERE ra = ?", ("32TB-01",)).fetchone()
    assert aluno["nome"] == "Ana"


def test_cadastrar_aluno_turma_inexistente(banco_temporario):
    with pytest.raises(ValueError, match="nao cadastrada"):
        cadastrar_aluno("32TB-01", "Ana", "Turma Fantasma", b"embedding-falso")


def test_cadastrar_aluno_move_de_turma_anterior(banco_temporario):
    with banco.get_connection() as conn:
        _criar_turma(conn, "Turma A")
        _criar_turma(conn, "Turma B")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")

    turma_anterior = cadastrar_aluno("32TB-01", "Ana", "Turma B", b"embedding-novo")

    assert turma_anterior == "Turma A"


def test_mudar_turma_move_aluno(banco_temporario):
    with banco.get_connection() as conn:
        _criar_turma(conn, "Turma A")
        _criar_turma(conn, "Turma B")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")

    nome, turma_anterior = mudar_turma("32TB-01", "Turma B")

    assert nome == "Ana"
    assert turma_anterior == "Turma A"


def test_mudar_turma_aluno_inexistente(banco_temporario):
    with pytest.raises(ValueError, match="nenhum aluno"):
        mudar_turma("32TB-99", "Turma A")


def test_mudar_turma_turma_nova_inexistente(banco_temporario):
    with banco.get_connection() as conn:
        _criar_turma(conn, "Turma A")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")

    with pytest.raises(ValueError, match="nao cadastrada"):
        mudar_turma("32TB-01", "Turma Fantasma")


def test_deletar_aluno_sem_historico(banco_temporario):
    with banco.get_connection() as conn:
        _criar_turma(conn, "Turma A")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")

    nome = deletar_aluno("32TB-01")

    assert nome == "Ana"
    with banco.get_connection() as conn:
        assert conn.execute("SELECT * FROM alunos WHERE ra = ?", ("32TB-01",)).fetchone() is None


def test_deletar_aluno_inexistente(banco_temporario):
    with pytest.raises(ValueError, match="nenhum aluno"):
        deletar_aluno("32TB-99")


def test_deletar_aluno_com_historico_exige_confirmacao(banco_temporario):
    with banco.get_connection() as conn:
        turma_id = _criar_turma(conn, "Turma A")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")
    sessao_id = banco.iniciar_sessao(turma_id)
    banco.marcar_presenca(sessao_id, "32TB-01")

    with pytest.raises(HistoricoExistente):
        deletar_aluno("32TB-01")

    # sem confirmacao, nada foi apagado
    with banco.get_connection() as conn:
        assert conn.execute("SELECT * FROM alunos WHERE ra = ?", ("32TB-01",)).fetchone() is not None

    nome = deletar_aluno("32TB-01", confirmar_historico=True)

    assert nome == "Ana"
    with banco.get_connection() as conn:
        assert conn.execute("SELECT * FROM alunos WHERE ra = ?", ("32TB-01",)).fetchone() is None
        assert conn.execute("SELECT * FROM chamada WHERE aluno_ra = ?", ("32TB-01",)).fetchone() is None
