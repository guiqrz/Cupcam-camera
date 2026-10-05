"""Cadastro de aluno COM foto quando a API do site roda sem insightface (Render).

O Render instala so' requirements-nuvem.txt: sem cv2/numpy/insightface, toda
foto enviada pelo site dava erro 500. O rosto passa a ser calculado no notebook
(POST /camera/rosto, que nao grava nada) e o site manda o resultado pronto pra
nuvem nos campos `embedding` e `thumb` (base64) de POST/PUT /admin/alunos.
"""

import base64

import pytest
from fastapi.testclient import TestClient

from cupcam.persistencia import banco
from cupcam.web import api

from conftest import headers_de_admin

CHAVE_TESTE = "chave-de-teste"
HEADERS = {"X-API-Key": CHAVE_TESTE}
CHAVE_CAMERA = "chave-da-camera"
HEADERS_CAMERA = {"X-API-Key": CHAVE_CAMERA}

# Mesmo tamanho do embedding real do buffalo_l: 512 floats de 4 bytes.
EMBEDDING = bytes(range(256)) * 8
THUMB = b"\xff\xd8\xff\xe0" + b"miniatura-jpeg"


def _b64(dados):
    return base64.b64encode(dados).decode("ascii")


@pytest.fixture
def cliente(banco_temporario, monkeypatch):
    monkeypatch.setattr(api, "API_KEY", CHAVE_TESTE)
    monkeypatch.setattr(api.config, "CAMERA_API_KEY", CHAVE_CAMERA)
    return TestClient(api.app, headers=headers_de_admin())


def _criar_turma():
    with banco.get_connection() as conn:
        return conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", ("12A", "sala_12A")
        ).lastrowid


def _rosto_do_banco(ra):
    with banco.get_connection() as conn:
        face = conn.execute(
            "SELECT embedding FROM faces_cadastradas WHERE aluno_ra = ?", (ra,)
        ).fetchone()
        aluno = conn.execute("SELECT foto_thumb FROM alunos WHERE ra = ?", (ra,)).fetchone()
    return (face["embedding"] if face else None), (aluno["foto_thumb"] if aluno else None)


# --- POST /camera/rosto -------------------------------------------------------


def test_rosto_devolve_embedding_e_thumb_em_base64_sem_gravar_nada(cliente, monkeypatch):
    monkeypatch.setattr(api, "gerar_embedding_de_bytes", lambda dados: EMBEDDING)
    monkeypatch.setattr(api, "gerar_thumbnail_de_bytes", lambda dados: THUMB)

    resposta = cliente.post(
        "/camera/rosto",
        headers=HEADERS_CAMERA,
        files={"foto": ("foto.jpg", b"bytes-da-foto", "image/jpeg")},
    )

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert base64.b64decode(corpo["embedding"]) == EMBEDDING
    assert base64.b64decode(corpo["thumb"]) == THUMB
    with banco.get_connection() as conn:
        assert conn.execute("SELECT count(*) FROM faces_cadastradas").fetchone()[0] == 0


def test_rosto_sem_rosto_na_foto_devolve_422(cliente, monkeypatch):
    def _sem_rosto(dados):
        raise ValueError("nenhum rosto detectado na foto.")

    monkeypatch.setattr(api, "gerar_embedding_de_bytes", _sem_rosto)

    resposta = cliente.post(
        "/camera/rosto",
        headers=HEADERS_CAMERA,
        files={"foto": ("foto.jpg", b"bytes-da-foto", "image/jpeg")},
    )

    assert resposta.status_code == 422
    assert "nenhum rosto" in resposta.json()["detail"]


def test_chave_da_camera_continua_sem_abrir_o_cadastro(cliente):
    """O rosto e' calculado com a chave da camera, mas GRAVAR segue so' com a da nuvem."""
    resposta = cliente.post(
        "/admin/alunos",
        headers=HEADERS_CAMERA,
        data={"ra": "RA1", "nome": "Ana", "turma_id": str(_criar_turma()),
              "embedding": _b64(EMBEDDING), "thumb": _b64(THUMB)},
    )

    assert resposta.status_code == 401


# --- POST /admin/alunos com rosto pronto -------------------------------------


def test_cadastrar_aluno_com_rosto_pronto_grava_sem_insightface(cliente, monkeypatch):
    def _nao_pode_rodar(dados):
        raise AssertionError("a nuvem nao tem insightface: nao pode calcular rosto")

    monkeypatch.setattr(api, "gerar_embedding_de_bytes", _nao_pode_rodar)

    resposta = cliente.post(
        "/admin/alunos",
        headers=HEADERS,
        data={"ra": "RA1", "nome": "Ana", "turma_id": str(_criar_turma()),
              "embedding": _b64(EMBEDDING), "thumb": _b64(THUMB)},
    )

    assert resposta.status_code == 201
    assert _rosto_do_banco("RA1") == (EMBEDDING, THUMB)


@pytest.mark.parametrize(
    "campos",
    [
        {"embedding": _b64(EMBEDDING)},  # sem a miniatura
        {"thumb": _b64(THUMB)},  # sem o embedding
        {"embedding": _b64(EMBEDDING[:100]), "thumb": _b64(THUMB)},  # tamanho errado
        {"embedding": _b64(EMBEDDING), "thumb": _b64(b"nao-e-jpeg")},
        {"embedding": "isto nao e base64!!", "thumb": _b64(THUMB)},
        {"embedding": _b64(EMBEDDING), "thumb": _b64(b"\xff\xd8\xff" + b"x" * 70_000)},
    ],
    ids=["so-embedding", "so-thumb", "embedding-curto", "thumb-nao-jpeg", "base64-invalido",
         "thumb-grande-demais"],
)
def test_cadastrar_aluno_com_rosto_invalido_devolve_422_e_nao_grava(cliente, campos):
    resposta = cliente.post(
        "/admin/alunos",
        headers=HEADERS,
        data={"ra": "RA1", "nome": "Ana", "turma_id": str(_criar_turma()), **campos},
    )

    assert resposta.status_code == 422
    assert _rosto_do_banco("RA1") == (None, None)


def test_cadastrar_aluno_com_foto_e_rosto_pronto_ao_mesmo_tempo_devolve_422(cliente):
    resposta = cliente.post(
        "/admin/alunos",
        headers=HEADERS,
        data={"ra": "RA1", "nome": "Ana", "turma_id": str(_criar_turma()),
              "embedding": _b64(EMBEDDING), "thumb": _b64(THUMB)},
        files={"foto": ("foto.jpg", b"bytes-da-foto", "image/jpeg")},
    )

    assert resposta.status_code == 422


# --- PUT /admin/alunos/{ra} com rosto pronto ---------------------------------


def test_editar_aluno_com_rosto_pronto_troca_a_foto(cliente):
    turma_id = _criar_turma()
    cliente.post(
        "/admin/alunos", headers=HEADERS,
        data={"ra": "RA1", "nome": "Ana", "turma_id": str(turma_id)},
    )

    resposta = cliente.put(
        "/admin/alunos/RA1",
        headers=HEADERS,
        data={"nome": "Ana", "turma_id": str(turma_id),
              "embedding": _b64(EMBEDDING), "thumb": _b64(THUMB)},
    )

    assert resposta.status_code == 200
    assert _rosto_do_banco("RA1") == (EMBEDDING, THUMB)


def test_editar_aluno_com_rosto_invalido_devolve_422_e_mantem_o_antigo(cliente):
    turma_id = _criar_turma()
    cliente.post(
        "/admin/alunos", headers=HEADERS,
        data={"ra": "RA1", "nome": "Ana", "turma_id": str(turma_id),
              "embedding": _b64(EMBEDDING), "thumb": _b64(THUMB)},
    )

    resposta = cliente.put(
        "/admin/alunos/RA1",
        headers=HEADERS,
        data={"nome": "Ana", "turma_id": str(turma_id),
              "embedding": _b64(b"curto"), "thumb": _b64(THUMB)},
    )

    assert resposta.status_code == 422
    assert _rosto_do_banco("RA1") == (EMBEDDING, THUMB)
