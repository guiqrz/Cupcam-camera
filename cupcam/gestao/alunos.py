from pathlib import Path

import cv2
import numpy as np
from insightface.app import FaceAnalysis

from cupcam.persistencia.banco import get_connection, inicializar_banco

# Cache de FaceAnalysis por det_size — carregar os modelos do buffalo_l do disco
# custa segundos; um processo de API que recriasse o FaceAnalysis a cada upload
# pagaria esse custo em toda requisicao. Uma entrada por det_size porque
# gerar_embedding tenta 640x640 e cai pra 320x320 quando nao acha rosto.
_FACE_ANALYSIS: dict[tuple, FaceAnalysis] = {}


class HistoricoExistente(ValueError):
    """Aluno tem registros de presenca — precisa de confirmar_historico=True pra apagar."""

    def __init__(self, nome, total):
        self.nome = nome
        self.total = total
        super().__init__(f"{nome} tem {total} registro(s) de presenca associados.")


def _buscar_turma_id(conn, nome_turma):
    linha = conn.execute("SELECT id FROM turmas WHERE nome = ?", (nome_turma,)).fetchone()
    return linha["id"] if linha is not None else None


def _obter_face_analysis(det_size):
    """Devolve um FaceAnalysis pronto para o det_size pedido, reaproveitando do cache.

    So cria (e chama app.prepare, que carrega os modelos do buffalo_l do disco) na
    primeira vez que esse det_size e' pedido no processo — chamadas seguintes, mesmo
    de requisicoes HTTP diferentes, reusam a mesma instancia.
    """
    if det_size not in _FACE_ANALYSIS:
        app = FaceAnalysis(providers=["CPUExecutionProvider"])
        app.prepare(ctx_id=0, det_size=det_size)
        _FACE_ANALYSIS[det_size] = app
    return _FACE_ANALYSIS[det_size]


def _embedding_da_imagem(imagem):
    """Recebe uma imagem BGR (numpy array) ja decodificada e devolve o embedding facial.

    Levanta ValueError se a imagem nao tiver exatamente 1 rosto.
    """
    app = _obter_face_analysis((640, 640))
    rostos = app.get(imagem)

    if not rostos:
        # Selfies com recorte apertado (rosto ocupando quase o quadro todo) escapam
        # das ancoras de escala calibradas para det_size=640 — um det_size menor
        # costuma resolver sem precisar recarregar os modelos do disco.
        app_menor = _obter_face_analysis((320, 320))
        rostos = app_menor.get(imagem)

    if not rostos:
        raise ValueError("nenhum rosto detectado na foto.")
    if len(rostos) > 1:
        linhas = [f"{len(rostos)} rostos detectados na foto. Use uma foto com um unico rosto."]
        for indice, rosto in enumerate(rostos, start=1):
            x1, y1, x2, y2 = rosto.bbox.astype(int)
            linhas.append(f"  Rosto {indice}: bbox=({x1}, {y1}, {x2}, {y2}) confianca={rosto.det_score:.4f}")
        raise ValueError("\n".join(linhas))

    return rostos[0].embedding.astype("float32").tobytes()


def gerar_embedding(caminho_foto):
    """Le uma foto do disco e devolve o embedding facial (bytes) — nunca salva a foto.

    Levanta ValueError se a foto nao existir, nao abrir, ou nao tiver exatamente 1 rosto.
    """
    caminho = Path(caminho_foto)
    if not caminho.exists():
        raise ValueError(f"foto nao encontrada em {caminho_foto}")

    imagem = cv2.imread(str(caminho))
    if imagem is None:
        raise ValueError(f"nao foi possivel abrir a imagem {caminho_foto}")

    return _embedding_da_imagem(imagem)


def gerar_embedding_de_bytes(dados):
    """Decodifica uma foto recebida como bytes (ex.: upload HTTP) e devolve o embedding
    facial (bytes) — a imagem existe so em memoria, nunca toca o disco.

    Levanta ValueError se os bytes nao formarem uma imagem legivel, ou se a imagem
    nao tiver exatamente 1 rosto.
    """
    imagem = cv2.imdecode(np.frombuffer(dados, dtype=np.uint8), cv2.IMREAD_COLOR)
    if imagem is None:
        raise ValueError("nao foi possivel ler a imagem enviada.")

    return _embedding_da_imagem(imagem)


LADO_MAXIMO_THUMBNAIL = 128
QUALIDADE_JPEG_THUMBNAIL = 60


def gerar_thumbnail_de_bytes(dados):
    """Gera uma miniatura JPEG reduzida a partir dos bytes da foto — em memoria, nunca no disco.

    Reduz o maior lado pra no maximo 128px preservando a proporcao (nunca amplia),
    recomprime como JPEG de baixa qualidade e devolve os bytes. E' isso, e so' isso,
    que pode ser persistido em alunos.foto_thumb (ver CLAUDE.md, Privacidade) — a
    foto original em tamanho cheio nunca e' guardada.

    Levanta ValueError se os bytes nao formarem uma imagem legivel.
    """
    imagem = cv2.imdecode(np.frombuffer(dados, dtype=np.uint8), cv2.IMREAD_COLOR)
    if imagem is None:
        raise ValueError("nao foi possivel ler a imagem enviada.")

    altura, largura = imagem.shape[:2]
    maior = max(altura, largura)
    if maior > LADO_MAXIMO_THUMBNAIL:
        escala = LADO_MAXIMO_THUMBNAIL / maior
        nova = (max(1, round(largura * escala)), max(1, round(altura * escala)))
        imagem = cv2.resize(imagem, nova, interpolation=cv2.INTER_AREA)

    ok, buffer = cv2.imencode(".jpg", imagem, [cv2.IMWRITE_JPEG_QUALITY, QUALIDADE_JPEG_THUMBNAIL])
    if not ok:
        raise ValueError("nao foi possivel gerar a miniatura da foto.")
    return buffer.tobytes()


def _cadastrar_aluno_com_turma_id(conn, ra, nome, turma_id, embedding, thumb):
    """Miolo comum de cadastro. embedding e thumb podem ser None (aluno sem foto).

    Devolve o nome da turma anterior (None se o aluno e' novo ou ja estava nessa turma).
    """
    existente = conn.execute(
        """
        SELECT alunos.turma_id, alunos.foto_thumb, turmas.nome AS turma_nome
        FROM alunos JOIN turmas ON turmas.id = alunos.turma_id
        WHERE alunos.ra = ?
        """,
        (ra,),
    ).fetchone()
    turma_anterior = None
    if existente is not None and existente["turma_id"] != turma_id:
        turma_anterior = existente["turma_nome"]

    # INSERT OR REPLACE troca a LINHA inteira, entao thumb=None (recadastro sem foto nova)
    # apagaria a miniatura ja gravada. Sem foto nova, a existente e' preservada; pra
    # remover de proposito existe editar_aluno(acao_foto="remover").
    if thumb is None and existente is not None:
        thumb = existente["foto_thumb"]

    conn.execute(
        "INSERT OR REPLACE INTO alunos (ra, nome, turma_id, foto_thumb) VALUES (?, ?, ?, ?)",
        (ra, nome, turma_id, thumb),
    )
    if embedding is not None:
        conn.execute(
            "INSERT OR REPLACE INTO faces_cadastradas (aluno_ra, embedding) VALUES (?, ?)",
            (ra, embedding),
        )
    else:
        conn.execute("DELETE FROM faces_cadastradas WHERE aluno_ra = ?", (ra,))

    return turma_anterior


def cadastrar_aluno(ra, nome, nome_turma, embedding):
    """Grava aluno + embedding no banco. Devolve o nome da turma anterior (None se e novo).

    Levanta ValueError se a turma nao existir.
    """
    inicializar_banco()

    with get_connection() as conn:
        turma_id = _buscar_turma_id(conn, nome_turma)
        if turma_id is None:
            raise ValueError(f"turma '{nome_turma}' nao cadastrada. Cadastre a turma primeiro.")

        return _cadastrar_aluno_com_turma_id(conn, ra, nome, turma_id, embedding, None)


def cadastrar_aluno_por_id(ra, nome, turma_id, embedding=None, thumb=None):
    """Grava aluno no banco. Foto (embedding + thumb) e' opcional — sem ela, o aluno
    existe mas nao e' reconhecido pela camera. Devolve o nome da turma anterior
    (None se e' novo). Levanta ValueError se a turma nao existir.
    """
    inicializar_banco()

    with get_connection() as conn:
        linha = conn.execute("SELECT id FROM turmas WHERE id = ?", (turma_id,)).fetchone()
        if linha is None:
            raise ValueError(f"turma id {turma_id} nao cadastrada. Cadastre a turma primeiro.")

        return _cadastrar_aluno_com_turma_id(conn, ra, nome, turma_id, embedding, thumb)


def editar_aluno(ra, nome, turma_id, embedding=None, thumb=None, acao_foto="manter"):
    """Edita nome e turma de um aluno existente; RA nunca muda. A foto e' tratada
    conforme acao_foto:
      - "manter": nao mexe em embedding nem thumb.
      - "remover": apaga a linha de faces_cadastradas e zera foto_thumb.
      - "nova": upsert do embedding e da thumb passados.
    Devolve o nome do aluno. Levanta ValueError se o aluno ou a turma nao existirem.
    """
    inicializar_banco()

    with get_connection() as conn:
        aluno = conn.execute("SELECT nome FROM alunos WHERE ra = ?", (ra,)).fetchone()
        if aluno is None:
            raise ValueError(f"nenhum aluno cadastrado com RA {ra}.")
        linha = conn.execute("SELECT id FROM turmas WHERE id = ?", (turma_id,)).fetchone()
        if linha is None:
            raise ValueError(f"turma id {turma_id} nao cadastrada. Cadastre a turma primeiro.")

        conn.execute("UPDATE alunos SET nome = ?, turma_id = ? WHERE ra = ?", (nome, turma_id, ra))

        if acao_foto == "remover":
            conn.execute("DELETE FROM faces_cadastradas WHERE aluno_ra = ?", (ra,))
            conn.execute("UPDATE alunos SET foto_thumb = NULL WHERE ra = ?", (ra,))
        elif acao_foto == "nova":
            conn.execute(
                "INSERT OR REPLACE INTO faces_cadastradas (aluno_ra, embedding) VALUES (?, ?)",
                (ra, embedding),
            )
            conn.execute("UPDATE alunos SET foto_thumb = ? WHERE ra = ?", (thumb, ra))
        elif acao_foto != "manter":
            # Sem este ramo um typo ("remove") caia fora do if/elif e virava "manter":
            # a chamada retornava sucesso com a biometria intacta, em silencio.
            raise ValueError(
                f"acao_foto invalida: {acao_foto!r}. Use 'manter', 'remover' ou 'nova'."
            )

    return nome


def _buscar_aluno_com_turma(conn, ra):
    """Busca o aluno e o nome da turma atual dele. Devolve None se o RA nao existir."""
    return conn.execute(
        """
        SELECT alunos.nome, turmas.nome AS turma_nome
        FROM alunos JOIN turmas ON turmas.id = alunos.turma_id
        WHERE alunos.ra = ?
        """,
        (ra,),
    ).fetchone()


def mudar_turma(ra, nome_turma_novo):
    """Move um aluno ja cadastrado para outra turma, sem precisar de nova foto.

    O embedding facial em faces_cadastradas nao muda — so o vinculo de turma.
    Devolve (nome_aluno, nome_turma_anterior). Levanta ValueError se o aluno
    ou a turma nao existirem.
    """
    inicializar_banco()

    with get_connection() as conn:
        aluno = _buscar_aluno_com_turma(conn, ra)
        if aluno is None:
            raise ValueError(f"nenhum aluno cadastrado com RA {ra}.")

        turma_id_novo = _buscar_turma_id(conn, nome_turma_novo)
        if turma_id_novo is None:
            raise ValueError(f"turma '{nome_turma_novo}' nao cadastrada. Cadastre a turma primeiro.")

        conn.execute("UPDATE alunos SET turma_id = ? WHERE ra = ?", (turma_id_novo, ra))

    return aluno["nome"], aluno["turma_nome"]


def mudar_turma_por_id(ra, turma_id):
    """Igual a mudar_turma, mas recebe o id da turma nova em vez do nome.

    Devolve (nome_aluno, nome_turma_anterior). Levanta ValueError se o aluno
    ou a turma nao existirem.
    """
    inicializar_banco()

    with get_connection() as conn:
        aluno = _buscar_aluno_com_turma(conn, ra)
        if aluno is None:
            raise ValueError(f"nenhum aluno cadastrado com RA {ra}.")

        linha = conn.execute("SELECT id FROM turmas WHERE id = ?", (turma_id,)).fetchone()
        if linha is None:
            raise ValueError(f"turma id {turma_id} nao cadastrada. Cadastre a turma primeiro.")

        conn.execute("UPDATE alunos SET turma_id = ? WHERE ra = ?", (turma_id, ra))

    return aluno["nome"], aluno["turma_nome"]


def deletar_aluno(ra, confirmar_historico=False):
    """Remove aluno e embedding facial do banco. Devolve o nome do aluno deletado.

    Levanta ValueError se o aluno nao existir. Levanta HistoricoExistente (tambem
    um ValueError) se houver registros de presenca associados e confirmar_historico
    nao for True — evita apagar historico de chamada sem confirmacao explicita.
    """
    inicializar_banco()

    with get_connection() as conn:
        aluno = conn.execute("SELECT nome FROM alunos WHERE ra = ?", (ra,)).fetchone()
        if aluno is None:
            raise ValueError(f"nenhum aluno cadastrado com RA {ra}.")

        total_chamada = conn.execute(
            "SELECT COUNT(*) AS total FROM chamada WHERE aluno_ra = ?", (ra,)
        ).fetchone()["total"]

        if total_chamada > 0 and not confirmar_historico:
            raise HistoricoExistente(aluno["nome"], total_chamada)

        if total_chamada > 0:
            conn.execute("DELETE FROM chamada WHERE aluno_ra = ?", (ra,))

        conn.execute("DELETE FROM faces_cadastradas WHERE aluno_ra = ?", (ra,))
        conn.execute("DELETE FROM alunos WHERE ra = ?", (ra,))

    return aluno["nome"]
