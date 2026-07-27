import cv2
import numpy as np
import pytest

import cupcam.gestao.alunos as alunos_mod
import cupcam.persistencia.banco as banco
from cupcam.gestao.alunos import (
    HistoricoExistente,
    cadastrar_aluno,
    cadastrar_aluno_por_id,
    deletar_aluno,
    editar_aluno,
    gerar_embedding,
    gerar_embedding_de_bytes,
    mudar_turma,
    mudar_turma_por_id,
)
from cupcam.gestao.turmas import cadastrar_turma
from cupcam.persistencia.banco import get_connection, inicializar_banco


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


def _bytes_de_imagem_valida():
    ok, buffer = cv2.imencode(".jpg", np.zeros((100, 100, 3), dtype="uint8"))
    assert ok
    return buffer.tobytes()


@pytest.fixture(autouse=True)
def cache_face_analysis_isolado(monkeypatch):
    """Cada teste comeca com o cache de FaceAnalysis vazio.

    Sem isso, a instancia falsa (_AppFalso) de um teste ficaria presa no cache do
    modulo e vazaria pro proximo teste, que espera suas proprias respostas mockadas.
    """
    monkeypatch.setattr(alunos_mod, "_FACE_ANALYSIS", {})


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


def test_gerar_embedding_de_bytes_sucesso(monkeypatch):
    dados = _bytes_de_imagem_valida()
    embedding_esperado = np.array([1.0, 0.0, 0.0], dtype="float32")
    app_falso = _AppFalso(respostas=[[_RostoFalso(embedding_esperado, (0, 0, 10, 10))]])
    monkeypatch.setattr(alunos_mod, "FaceAnalysis", lambda providers: app_falso)

    resultado = gerar_embedding_de_bytes(dados)

    assert resultado == embedding_esperado.tobytes()


def test_gerar_embedding_de_bytes_ilegivel():
    with pytest.raises(ValueError, match="nao foi possivel ler a imagem"):
        gerar_embedding_de_bytes(b"nao sou imagem")


def test_gerar_embedding_de_bytes_sem_rosto(monkeypatch):
    app_falso = _AppFalso(respostas=[[], []])
    monkeypatch.setattr(alunos_mod, "FaceAnalysis", lambda providers: app_falso)

    with pytest.raises(ValueError, match="nenhum rosto"):
        gerar_embedding_de_bytes(_bytes_de_imagem_valida())


def test_gerar_embedding_de_bytes_multiplos_rostos(monkeypatch):
    rosto1 = _RostoFalso(np.zeros(3, dtype="float32"), (0, 0, 10, 10))
    rosto2 = _RostoFalso(np.zeros(3, dtype="float32"), (20, 20, 30, 30))
    app_falso = _AppFalso(respostas=[[rosto1, rosto2]])
    monkeypatch.setattr(alunos_mod, "FaceAnalysis", lambda providers: app_falso)

    with pytest.raises(ValueError, match="2 rostos detectados"):
        gerar_embedding_de_bytes(_bytes_de_imagem_valida())


def test_face_analysis_e_cacheado_por_det_size(monkeypatch):
    """FaceAnalysis so deve ser criado uma vez por det_size — recriar a cada chamada
    custaria segundos recarregando modelos do disco a cada requisicao da API."""
    instancias_criadas = []

    def _fabrica(providers):
        app_falso = _AppFalso(respostas=[[_RostoFalso(np.zeros(3, dtype="float32"), (0, 0, 10, 10))]])
        instancias_criadas.append(app_falso)
        return app_falso

    monkeypatch.setattr(alunos_mod, "FaceAnalysis", _fabrica)

    gerar_embedding_de_bytes(_bytes_de_imagem_valida())
    # segunda chamada precisa de nova resposta na MESMA instancia (prova que reusou o cache)
    instancias_criadas[0]._respostas.append([_RostoFalso(np.zeros(3, dtype="float32"), (0, 0, 10, 10))])
    gerar_embedding_de_bytes(_bytes_de_imagem_valida())

    assert len(instancias_criadas) == 1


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


def test_cadastrar_aluno_por_id_sucesso(banco_temporario):
    with banco.get_connection() as conn:
        turma_id = _criar_turma(conn, "32TB - Biologia")

    turma_anterior = cadastrar_aluno_por_id("32TB-01", "Ana", turma_id, b"embedding-falso")

    assert turma_anterior is None
    with banco.get_connection() as conn:
        aluno = conn.execute("SELECT * FROM alunos WHERE ra = ?", ("32TB-01",)).fetchone()
        face = conn.execute(
            "SELECT * FROM faces_cadastradas WHERE aluno_ra = ?", ("32TB-01",)
        ).fetchone()
    assert aluno["nome"] == "Ana"
    assert aluno["turma_id"] == turma_id
    assert face["embedding"] == b"embedding-falso"


def test_cadastrar_aluno_por_id_turma_inexistente(banco_temporario):
    with pytest.raises(ValueError, match="turma id 999 nao cadastrada"):
        cadastrar_aluno_por_id("32TB-01", "Ana", 999, b"embedding-falso")


def test_mudar_turma_por_id_move_aluno(banco_temporario):
    with banco.get_connection() as conn:
        turma_a_id = _criar_turma(conn, "Turma A")
        turma_b_id = _criar_turma(conn, "Turma B")
    cadastrar_aluno_por_id("32TB-01", "Ana", turma_a_id, b"embedding-falso")

    nome, turma_anterior = mudar_turma_por_id("32TB-01", turma_b_id)

    assert nome == "Ana"
    assert turma_anterior == "Turma A"
    with banco.get_connection() as conn:
        aluno = conn.execute("SELECT * FROM alunos WHERE ra = ?", ("32TB-01",)).fetchone()
    assert aluno["turma_id"] == turma_b_id


def test_mudar_turma_por_id_ra_inexistente(banco_temporario):
    with pytest.raises(ValueError, match="nenhum aluno"):
        mudar_turma_por_id("32TB-99", 1)


def test_mudar_turma_por_id_turma_inexistente(banco_temporario):
    with banco.get_connection() as conn:
        turma_id = _criar_turma(conn, "Turma A")
    cadastrar_aluno_por_id("32TB-01", "Ana", turma_id, b"embedding-falso")

    with pytest.raises(ValueError, match="turma id 999 nao cadastrada"):
        mudar_turma_por_id("32TB-01", 999)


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


def _png_bytes(largura, altura):
    imagem = np.full((altura, largura, 3), 127, dtype=np.uint8)
    ok, buffer = cv2.imencode(".png", imagem)
    assert ok
    return buffer.tobytes()


def test_thumbnail_reduz_maior_lado_para_128():
    from cupcam.gestao.alunos import gerar_thumbnail_de_bytes
    dados = _png_bytes(640, 480)
    thumb = gerar_thumbnail_de_bytes(dados)
    imagem = cv2.imdecode(np.frombuffer(thumb, np.uint8), cv2.IMREAD_COLOR)
    assert max(imagem.shape[0], imagem.shape[1]) == 128
    assert imagem.shape[1] == 128 and imagem.shape[0] == 96


def test_thumbnail_imagem_menor_que_128_nao_amplia():
    from cupcam.gestao.alunos import gerar_thumbnail_de_bytes
    dados = _png_bytes(64, 48)
    thumb = gerar_thumbnail_de_bytes(dados)
    imagem = cv2.imdecode(np.frombuffer(thumb, np.uint8), cv2.IMREAD_COLOR)
    assert imagem.shape[1] == 64 and imagem.shape[0] == 48


def test_thumbnail_bytes_ilegiveis_levanta_valueerror():
    from cupcam.gestao.alunos import gerar_thumbnail_de_bytes
    with pytest.raises(ValueError):
        gerar_thumbnail_de_bytes(b"isto nao e uma imagem")


def _tem_face(ra):
    with get_connection() as conn:
        return conn.execute("SELECT 1 FROM faces_cadastradas WHERE aluno_ra = ?", (ra,)).fetchone() is not None


def _thumb(ra):
    with get_connection() as conn:
        linha = conn.execute("SELECT foto_thumb FROM alunos WHERE ra = ?", (ra,)).fetchone()
        return linha["foto_thumb"] if linha else None


def test_cadastrar_aluno_sem_foto_nao_cria_face(banco_temporario):
    inicializar_banco()
    tid = cadastrar_turma("T1", "SALA-1", 1, "08:00", "09:00")
    cadastrar_aluno_por_id("111", "Ana", tid, embedding=None, thumb=None)
    assert not _tem_face("111")
    assert _thumb("111") is None


def test_cadastrar_aluno_com_foto_cria_face_e_thumb(banco_temporario):
    inicializar_banco()
    tid = cadastrar_turma("T1", "SALA-1", 1, "08:00", "09:00")
    cadastrar_aluno_por_id("222", "Bia", tid, embedding=b"emb", thumb=b"thumbjpeg")
    assert _tem_face("222")
    assert _thumb("222") == b"thumbjpeg"


def test_editar_aluno_manter_foto_muda_so_nome_e_turma(banco_temporario):
    inicializar_banco()
    t1 = cadastrar_turma("T1", "SALA-1", 1, "08:00", "09:00")
    t2 = cadastrar_turma("T2", "SALA-2", 2, "08:00", "09:00")
    cadastrar_aluno_por_id("333", "Carla", t1, embedding=b"emb", thumb=b"thumb1")
    editar_aluno("333", "Carla Nova", t2, acao_foto="manter")
    with get_connection() as conn:
        linha = conn.execute("SELECT nome, turma_id FROM alunos WHERE ra = ?", ("333",)).fetchone()
    assert linha["nome"] == "Carla Nova" and linha["turma_id"] == t2
    assert _tem_face("333") and _thumb("333") == b"thumb1"


def test_editar_aluno_remover_foto_apaga_face_e_thumb(banco_temporario):
    inicializar_banco()
    t1 = cadastrar_turma("T1", "SALA-1", 1, "08:00", "09:00")
    cadastrar_aluno_por_id("444", "Duda", t1, embedding=b"emb", thumb=b"thumb1")
    editar_aluno("444", "Duda", t1, acao_foto="remover")
    assert not _tem_face("444") and _thumb("444") is None


def test_editar_aluno_nova_foto_troca_embedding_e_thumb(banco_temporario):
    inicializar_banco()
    t1 = cadastrar_turma("T1", "SALA-1", 1, "08:00", "09:00")
    cadastrar_aluno_por_id("555", "Edu", t1, embedding=b"velho", thumb=b"thumbvelho")
    editar_aluno("555", "Edu", t1, embedding=b"novo", thumb=b"thumbnovo", acao_foto="nova")
    with get_connection() as conn:
        emb = conn.execute("SELECT embedding FROM faces_cadastradas WHERE aluno_ra = ?", ("555",)).fetchone()["embedding"]
    assert emb == b"novo" and _thumb("555") == b"thumbnovo"


def test_editar_aluno_inexistente_levanta_valueerror(banco_temporario):
    inicializar_banco()
    with pytest.raises(ValueError):
        editar_aluno("999", "X", 1, acao_foto="manter")


def test_editar_aluno_acao_foto_invalida_levanta_valueerror(banco_temporario):
    """acao_foto fora do conjunto conhecido nao pode virar "manter" em silencio: um typo
    numa remocao de biometria retornaria sucesso com a foto intacta."""
    inicializar_banco()
    t1 = cadastrar_turma("T1", "SALA-1", 1, "08:00", "09:00")
    cadastrar_aluno_por_id("556", "Edu", t1, embedding=b"emb", thumb=b"thumb")

    with pytest.raises(ValueError, match="acao_foto"):
        editar_aluno("556", "Edu", t1, acao_foto="remove")

    assert _thumb("556") == b"thumb"


def test_cadastrar_aluno_por_id_recadastro_sem_foto_preserva_thumb(banco_temporario):
    """Recadastrar um RA que ja existe SEM mandar foto nao pode apagar a miniatura ja
    gravada. O INSERT OR REPLACE substitui a linha inteira, entao passar thumb=None
    zerava a coluna silenciosamente — atinge o fluxo diario da pasta entrada/."""
    inicializar_banco()
    t1 = cadastrar_turma("T1", "SALA-1", 1, "08:00", "09:00")
    cadastrar_aluno_por_id("557", "Edu", t1, embedding=b"emb", thumb=b"thumbvelha")

    cadastrar_aluno_por_id("557", "Eduardo", t1)

    with get_connection() as conn:
        aluno = conn.execute("SELECT nome FROM alunos WHERE ra = ?", ("557",)).fetchone()
    assert aluno["nome"] == "Eduardo"
    assert _thumb("557") == b"thumbvelha"


def test_cadastrar_aluno_recadastro_preserva_thumb(banco_temporario):
    """Mesmo caso pelo caminho por nome de turma (tools/ e pasta entrada/), que passa
    thumb=None fixo."""
    inicializar_banco()
    t1 = cadastrar_turma("T1", "SALA-1", 1, "08:00", "09:00")
    cadastrar_aluno_por_id("558", "Edu", t1, embedding=b"emb", thumb=b"thumbvelha")

    cadastrar_aluno("558", "Eduardo", "T1", b"embedding-novo")

    assert _thumb("558") == b"thumbvelha"
