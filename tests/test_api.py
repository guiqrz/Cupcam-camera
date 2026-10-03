"""Testes da API HTTP pro site (cupcam/web/api.py).

Usa o TestClient do FastAPI: simula requisicoes HTTP reais (rotas, headers,
status code, JSON) sem subir servidor nenhum. O banco vem da fixture
banco_temporario (conftest), igual aos outros testes de persistencia.

A chave de API e' trocada por monkeypatch em cupcam.web.api.API_KEY — os testes
nao dependem do valor real de config.API_KEY (que pode vir de variavel de
ambiente na maquina).
"""

import asyncio
import json
import tempfile

import pytest
from fastapi.testclient import TestClient

import cupcam.persistencia.banco as banco
import cupcam.web.api as api
from cupcam import modos
from cupcam.exportacao.fonte import FonteIndisponivelError
from cupcam.gestao import lembretes as gestao_lembretes
from cupcam.web.api import LimitadorDeCorpo

from conftest import headers_de_admin

CHAVE_TESTE = "chave-de-teste"
HEADERS = {"X-API-Key": CHAVE_TESTE}


@pytest.fixture
def cliente(banco_temporario, monkeypatch):
    """TestClient com banco isolado e chave de API conhecida."""
    monkeypatch.setattr(api, "API_KEY", CHAVE_TESTE)
    return TestClient(api.app, headers=headers_de_admin())


# --- Helpers de montagem (mesmo estilo de test_consultas.py) ------------------

def _criar_turma(nome="32TB - Biologia", sala_id="sala_32A"):
    """Turma e' so' identidade agora (nome + sala) — a agenda vive em `aulas`."""
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            (nome, sala_id),
        )
        return cursor.lastrowid


def _criar_materia(nome="Biologia"):
    with banco.get_connection() as conn:
        cursor = conn.execute("INSERT INTO materias (nome) VALUES (?)", (nome,))
        return cursor.lastrowid


def _criar_aula(turma_id, dia_semana=1, hora_inicio="08:00", hora_fim="09:40", materia_id=None):
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim, materia_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (turma_id, dia_semana, hora_inicio, hora_fim, materia_id),
        )
        return cursor.lastrowid


def _criar_aluno(ra, nome, turma_id):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", (ra, nome, turma_id)
        )


def _criar_sessao(turma_id, iniciada_em="2026-07-10 08:00:00", encerrada_em="2026-07-10 09:40:00"):
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) VALUES (?, ?, ?)",
            (turma_id, iniciada_em, encerrada_em),
        )
        return cursor.lastrowid


def _marcar_chamada(sessao_id, aluno_ra, presente=0, detectado=0):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente, presente) VALUES (?, ?, ?, ?)",
            (sessao_id, aluno_ra, detectado, presente),
        )


def _linha_da_chamada(sessao_id, aluno_ra):
    with banco.get_connection() as conn:
        return conn.execute(
            "SELECT * FROM chamada WHERE sessao_id = ? AND aluno_ra = ?",
            (sessao_id, aluno_ra),
        ).fetchone()


# --- Chave de API ------------------------------------------------------------

def test_sem_chave_devolve_401(cliente):
    resposta = cliente.get("/turmas")
    assert resposta.status_code == 401


def test_chave_errada_devolve_401(cliente):
    resposta = cliente.get("/turmas", headers={"X-API-Key": "chave-errada"})
    assert resposta.status_code == 401


# --- Chave separada da camera (CUPCAM_CAMERA_API_KEY) -------------------------
#
# Desde 20/08/2026 a API roda em dois lugares: na nuvem (banco, no Render) e no
# notebook (camera, exposto por tunel). O notebook tem chave propria, e o que
# faz essa separacao valer alguma coisa e' o ALCANCE dela: /camera/* e mais
# nada. Sem esse limite, um vazamento no tunel entregaria nome e RA de todo
# aluno pelo proprio notebook, e as duas chaves so' protegeriam o Render.
#
# Os testes abaixo cobrem as duas metades da regra — o que a chave da camera
# ABRE e o que ela NAO abre. A segunda metade e' a que importa: e' ela que
# quebra se alguem afrouxar o escopo.

CHAVE_CAMERA = "chave-da-camera"


def test_chave_da_camera_abre_rota_de_camera(cliente, monkeypatch):
    monkeypatch.setattr(api.config, "CAMERA_API_KEY", CHAVE_CAMERA)

    resposta = cliente.get("/camera/estado", headers={"X-API-Key": CHAVE_CAMERA})

    assert resposta.status_code == 200


def test_chave_da_camera_NAO_abre_o_banco(cliente, monkeypatch):
    """O ponto inteiro da separacao: vazou o tunel, o dado do aluno segue fechado."""
    monkeypatch.setattr(api.config, "CAMERA_API_KEY", CHAVE_CAMERA)

    resposta = cliente.get("/turmas", headers={"X-API-Key": CHAVE_CAMERA})

    assert resposta.status_code == 401


@pytest.mark.parametrize(
    "rota",
    [
        "/turmas",
        "/visao-geral",
        "/visao-geral/numeros",
        "/admin/visao",
        "/lembretes",
        "/ia/conversas",
    ],
)
def test_chave_da_camera_nao_abre_nenhuma_rota_de_dado(cliente, monkeypatch, rota):
    """Varre rotas de familias diferentes — o limite nao pode valer so' pra uma."""
    monkeypatch.setattr(api.config, "CAMERA_API_KEY", CHAVE_CAMERA)

    resposta = cliente.get(rota, headers={"X-API-Key": CHAVE_CAMERA})

    assert resposta.status_code == 401


def test_chave_da_nuvem_abre_as_rotas_de_camera_tambem(cliente, monkeypatch):
    """A chave principal nao perde alcance: a segunda ADICIONA, nunca substitui.

    Importa pro desenvolvimento local, onde ha uma API so' na porta 8000
    atendendo as duas coisas.
    """
    monkeypatch.setattr(api.config, "CAMERA_API_KEY", CHAVE_CAMERA)

    assert cliente.get("/camera/estado", headers=HEADERS).status_code == 200
    assert cliente.get("/turmas", headers=HEADERS).status_code == 200


def test_chave_da_camera_nao_vale_quando_nao_definida(cliente, monkeypatch):
    """Sem a variavel no ambiente, existe UMA chave — o comportamento de antes."""
    monkeypatch.setattr(api.config, "CAMERA_API_KEY", "")

    resposta = cliente.get("/camera/estado", headers={"X-API-Key": CHAVE_CAMERA})

    assert resposta.status_code == 401


def test_chave_de_desenvolvimento_nunca_vale_como_chave_de_camera(cliente, monkeypatch):
    """A porta da camera nao aceita a chave publicada no repositorio.

    Ela e' conhecida por qualquer um que clone o projeto, e a instancia do
    notebook fica exposta na internet: aceita-la aqui daria de graca uma
    credencial publica a uma API publica.
    """
    monkeypatch.setattr(api.config, "CAMERA_API_KEY", api.config.CHAVE_DE_DESENVOLVIMENTO)

    resposta = cliente.get(
        "/camera/estado",
        headers={"X-API-Key": api.config.CHAVE_DE_DESENVOLVIMENTO},
    )

    assert resposta.status_code == 401


def test_todas_as_rotas_de_camera_ficam_sob_o_prefixo_vigiado():
    """Trava de manutencao: rota de camera fora de /camera/ perderia o escopo.

    `exigir_chave` decide pelo CAMINHO. Uma rota de camera criada em outro
    prefixo (ex.: /captura/ligar) nao seria alcancada pela chave da camera e
    quebraria o notebook em producao — sintoma dificil de ligar a esta causa.
    Este teste falha na hora em que isso acontecer.
    """
    rotas_de_camera = [
        rota.path
        for rota in api.app.routes
        if "camera" in rota.path or "lousa/capturar" in rota.path
    ]

    assert rotas_de_camera, "nenhuma rota de camera encontrada — o filtro mudou?"
    for caminho in rotas_de_camera:
        assert caminho.startswith(api.PREFIXO_ROTAS_DE_CAMERA), caminho


def test_ha_chave_de_camera(monkeypatch):
    monkeypatch.setattr(api.config, "CAMERA_API_KEY", CHAVE_CAMERA)
    assert api.config.ha_chave_de_camera() is True

    monkeypatch.setattr(api.config, "CAMERA_API_KEY", "")
    assert api.config.ha_chave_de_camera() is False

    monkeypatch.setattr(api.config, "CAMERA_API_KEY", api.config.CHAVE_DE_DESENVOLVIMENTO)
    assert api.config.ha_chave_de_camera() is False


# --- GET /turmas -------------------------------------------------------------

def test_listar_turmas(cliente):
    turma_id = _criar_turma()

    resposta = cliente.get("/turmas", headers=HEADERS)

    assert resposta.status_code == 200
    turmas = resposta.json()
    assert len(turmas) == 1
    assert turmas[0]["id"] == turma_id
    assert turmas[0]["nome"] == "32TB - Biologia"


# --- GET /turmas/{id}/aulas --------------------------------------------------

def test_aulas_turma_inexistente_devolve_404(cliente):
    resposta = cliente.get("/turmas/999/aulas", headers=HEADERS)
    assert resposta.status_code == 404


def test_aulas_da_turma(cliente):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.get(f"/turmas/{turma_id}/aulas", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["turma"]["id"] == turma_id
    assert corpo["aulas"][0]["sessao_id"] == sessao_id


# --- GET /sessoes/{id}/relatorio ---------------------------------------------

def test_relatorio_sessao_inexistente_devolve_404(cliente):
    resposta = cliente.get("/sessoes/999/relatorio", headers=HEADERS)
    assert resposta.status_code == 404


def test_relatorio_da_sessao(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "RA1", presente=1, detectado=1)
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame, percentuais_json) VALUES (?, ?, 1.0, ?)",
            ("sala_32A", "2026-07-10 08:00:30", json.dumps({"atento": 0.8, "desatento": 0.2})),
        )

    resposta = cliente.get(f"/sessoes/{sessao_id}/relatorio", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["engajamento_medio_pct"] == 80
    assert corpo["presenca"] == {
        "detectados": 1, "presentes": 1, "total": 1, "pct": 100.0, "ausentes": 0,
    }
    assert corpo["linha_do_tempo"] == [{"minuto": 0, "horario": "08:00", "atencao_pct": 80}]


# --- GET /sessoes/{id}/chamada -----------------------------------------------

def test_chamada_sessao_inexistente_devolve_404(cliente):
    resposta = cliente.get("/sessoes/999/chamada", headers=HEADERS)
    assert resposta.status_code == 404


def test_chamada_da_sessao(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "RA1", presente=1, detectado=1)

    resposta = cliente.get(f"/sessoes/{sessao_id}/chamada", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["resumo"]["presentes"] == 1
    assert corpo["alunos"][0]["ra"] == "RA1"
    assert "frequencia_pct" in corpo["alunos"][0]


# --- GET /turmas/{id}/estatisticas -------------------------------------------

def test_estatisticas_turma_inexistente_devolve_404(cliente):
    resposta = cliente.get("/turmas/999/estatisticas", headers=HEADERS)
    assert resposta.status_code == 404


def test_estatisticas_da_turma(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    _criar_sessao(turma_id)

    resposta = cliente.get(f"/turmas/{turma_id}/estatisticas", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["aulas_monitoradas"] == 1
    assert corpo["alunos_analisados"] == 1


# --- POST /sessoes/{id}/chamada/{ra}/confirmar -------------------------------

def test_confirmar_presenca_atualiza_linha_existente(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "RA1", presente=1, detectado=1)

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chamada/RA1/confirmar",
        headers=HEADERS,
        json={"presente": False},  # professor corrige a deteccao pra falta
    )

    assert resposta.status_code == 200
    linha = _linha_da_chamada(sessao_id, "RA1")
    assert linha["presente"] == 0
    assert linha["confirmado_professor"] == 1
    assert linha["detectado_automaticamente"] == 1  # registro da camera preservado


def test_confirmar_presenca_cria_linha_quando_nao_existe(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)  # sem linha de chamada pro RA1

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chamada/RA1/confirmar",
        headers=HEADERS,
        json={"presente": True},
    )

    assert resposta.status_code == 200
    linha = _linha_da_chamada(sessao_id, "RA1")
    assert linha["presente"] == 1
    assert linha["confirmado_professor"] == 1


def test_confirmar_presenca_aluno_inexistente_devolve_404(cliente):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chamada/RA_FANTASMA/confirmar",
        headers=HEADERS,
        json={"presente": True},
    )

    assert resposta.status_code == 404


def test_confirmar_presenca_corpo_invalido_devolve_422(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chamada/RA1/confirmar",
        headers=HEADERS,
        json={},  # falta o campo "presente" — FastAPI valida sozinho
    )

    assert resposta.status_code == 422


# --- GET /admin/visao ---------------------------------------------------------

def test_visao_admin_sem_chave_devolve_401(cliente):
    resposta = cliente.get("/admin/visao")
    assert resposta.status_code == 401


def test_visao_admin_banco_vazio(cliente):
    resposta = cliente.get("/admin/visao", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["turmas"] == []
    assert corpo["alunos"] == []
    assert corpo["totais"] == {"turmas": 0, "alunos": 0}


def test_visao_admin_com_dados(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)

    resposta = cliente.get("/admin/visao", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["totais"] == {"turmas": 1, "alunos": 1}
    assert corpo["turmas"][0]["id"] == turma_id
    assert corpo["turmas"][0]["total_alunos"] == 1
    assert corpo["alunos"][0]["ra"] == "RA1"


# --- GET /admin/panorama ------------------------------------------------------

def test_panorama_sem_chave_devolve_401(cliente):
    resposta = cliente.get("/admin/panorama")
    assert resposta.status_code == 401


def test_panorama_banco_vazio(cliente):
    resposta = cliente.get("/admin/panorama", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["turmas"] == []
    assert corpo["pendencias"] == []
    assert corpo["totais"]["turmas"] == 0


def test_panorama_com_dados(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)

    resposta = cliente.get("/admin/panorama", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["turmas"][0]["id"] == turma_id
    assert corpo["turmas"][0]["total_alunos"] == 1
    # Turma sem grade e aluno sem reconhecimento facial sao as pendencias
    # esperadas deste cenario minimo.
    tipos = {p["tipo"] for p in corpo["pendencias"]}
    assert "turma_sem_grade" in tipos
    assert "alunos_sem_reconhecimento" in tipos


def test_panorama_nao_expoe_ra_de_aluno(cliente):
    """A rota e' agregada: nenhum aluno identificavel sai por ela.

    Quem carrega RA e nome e' /admin/visao, a rota de CADASTRO — la o dado e'
    o proprio objeto da edicao. Ver o docstring de montar_panorama_coordenacao.
    """
    turma_id = _criar_turma()
    _criar_aluno("303453", "Ana", turma_id)

    resposta = cliente.get("/admin/panorama", headers=HEADERS)

    assert "303453" not in resposta.text
    assert "Ana" not in resposta.text


# --- POST /admin/turmas --------------------------------------------------------

def test_criar_turma_sem_chave_devolve_401(cliente):
    resposta = cliente.post(
        "/admin/turmas",
        json={"nome": "32TB - Biologia", "sala_id": "sala_32A"},
    )
    assert resposta.status_code == 401


def test_criar_turma_ok(cliente):
    resposta = cliente.post(
        "/admin/turmas",
        headers=HEADERS,
        json={"nome": "32TB - Biologia", "sala_id": "sala_32A"},
    )

    assert resposta.status_code == 201
    corpo = resposta.json()
    assert "id" in corpo

    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT * FROM turmas WHERE id = ?", (corpo["id"],)
        ).fetchone()
    assert linha["nome"] == "32TB - Biologia"
    assert linha["sala_id"] == "sala_32A"


def test_criar_turma_campo_vazio_devolve_422(cliente):
    """Turma so' valida nome/sala nao vazios — dia e horario sairam do corpo."""
    resposta = cliente.post(
        "/admin/turmas",
        headers=HEADERS,
        json={"nome": "   ", "sala_id": "sala_32A"},
    )

    assert resposta.status_code == 422


def test_criar_turma_ignora_campos_de_horario_antigos(cliente):
    """Corpo com dia/hora (front desatualizado) e' aceito: os campos extras sao
    ignorados pelo model, e a turma nasce so' com nome + sala."""
    resposta = cliente.post(
        "/admin/turmas",
        headers=HEADERS,
        json={
            "nome": "32TB - Biologia",
            "sala_id": "sala_32A",
            "dia_semana": 1,
            "hora_inicio": "08:00",
            "hora_fim": "09:40",
        },
    )

    assert resposta.status_code == 201


# --- POST /admin/alunos -------------------------------------------------------

FOTO_FAKE = b"conteudo-de-foto-fake"
EMBEDDING_FAKE = b"embedding-fake-de-16-bytes-xx"


def _postar_aluno(cliente, ra="RA1", nome="Ana", turma_id=1, conteudo=FOTO_FAKE,
                   content_type="image/jpeg", filename="foto.jpg"):
    return cliente.post(
        "/admin/alunos",
        headers=HEADERS,
        data={"ra": ra, "nome": nome, "turma_id": str(turma_id)},
        files={"foto": (filename, conteudo, content_type)},
    )


def test_cadastrar_aluno_sem_chave_devolve_401(cliente):
    resposta = cliente.post(
        "/admin/alunos",
        data={"ra": "RA1", "nome": "Ana", "turma_id": "1"},
        files={"foto": ("foto.jpg", FOTO_FAKE, "image/jpeg")},
    )
    assert resposta.status_code == 401


def test_cadastrar_aluno_ok(cliente, monkeypatch):
    turma_id = _criar_turma()
    monkeypatch.setattr(api, "gerar_embedding_de_bytes", lambda dados: EMBEDDING_FAKE)
    monkeypatch.setattr(api, "gerar_thumbnail_de_bytes", lambda dados: b"thumbjpeg")

    resposta = _postar_aluno(cliente, ra="RA1", nome="Ana", turma_id=turma_id)

    assert resposta.status_code == 201
    corpo = resposta.json()
    assert corpo == {"ra": "RA1", "nome": "Ana", "turma_id": turma_id}

    with banco.get_connection() as conn:
        aluno = conn.execute("SELECT * FROM alunos WHERE ra = ?", ("RA1",)).fetchone()
        face = conn.execute(
            "SELECT * FROM faces_cadastradas WHERE aluno_ra = ?", ("RA1",)
        ).fetchone()
    assert aluno["nome"] == "Ana"
    assert aluno["turma_id"] == turma_id
    assert face["embedding"] == EMBEDDING_FAKE


def test_cadastrar_aluno_turma_inexistente_devolve_404(cliente, monkeypatch):
    monkeypatch.setattr(api, "gerar_embedding_de_bytes", lambda dados: EMBEDDING_FAKE)
    monkeypatch.setattr(api, "gerar_thumbnail_de_bytes", lambda dados: b"thumbjpeg")

    resposta = _postar_aluno(cliente, ra="RA1", nome="Ana", turma_id=999)

    assert resposta.status_code == 404


def test_cadastrar_aluno_content_type_invalido_devolve_422(cliente):
    turma_id = _criar_turma()

    resposta = _postar_aluno(cliente, turma_id=turma_id, content_type="text/plain")

    assert resposta.status_code == 422
    assert "jpeg" in resposta.json()["detail"].lower() or "png" in resposta.json()["detail"].lower()


def test_cadastrar_aluno_arquivo_grande_devolve_413(cliente):
    """Foto de 22 MB (acima do limite do CORPO INTEIRO, hoje 21 MB — o teto do
    anexo do Cup AI, 20 MB, e' maior que o teto de foto de aluno, 8 MB, entao e'
    ele quem define LIMITE_CORPO_REQUISICAO_BYTES desde a Task 5) — o
    LimitadorDeCorpo corta ANTES do parser multipart rodar: 413, nao 422. O 422
    (validado dentro da rota, so' nos bytes da foto) e' pra uma foto que passa
    pelo corpo mas estoura o limite de 8 MB especifico da foto sem estourar o
    limite do corpo inteiro — janela estreita demais pra testar aqui sem
    depender do overhead exato do multipart; o teste abaixo (guardiao maior)
    cobre esse caminho com folga.
    """
    turma_id = _criar_turma()
    conteudo_22mb = b"x" * (22 * 1024 * 1024)

    resposta = _postar_aluno(cliente, turma_id=turma_id, conteudo=conteudo_22mb)

    assert resposta.status_code == 413


def test_cadastrar_aluno_embedding_invalido_devolve_422_com_mensagem(cliente, monkeypatch):
    turma_id = _criar_turma()

    def _levanta(dados):
        raise ValueError("nao foi possivel ler a imagem enviada.")

    monkeypatch.setattr(api, "gerar_embedding_de_bytes", _levanta)

    resposta = _postar_aluno(cliente, turma_id=turma_id)

    assert resposta.status_code == 422
    assert resposta.json()["detail"] == "nao foi possivel ler a imagem enviada."


def test_cadastrar_aluno_nunca_grava_arquivo_em_disco(cliente, monkeypatch):
    """Teste guardiao de privacidade: roda a rota inteira e afirma que o
    SpooledTemporaryFile do parser multipart nunca faz rollover pra disco.

    Por que espionar o rollover em vez de so' vasculhar o diretorio depois do
    fato: o FastAPI fecha o UploadFile (e portanto o SpooledTemporaryFile
    subjacente) antes de devolver a resposta ao cliente — ver
    file_stack.push_async_callback(body.close) em
    fastapi/dependencies/utils.py. No Windows, tempfile.TemporaryFile() usa
    delete-on-close, entao o arquivo que o rollover cria some do disco assim
    que o handler termina, ANTES do assert rodar. Um teste que so' faz
    list(diretorio).iterdir() apos cliente.post() retornar passa mesmo com o
    bug presente (confirmado manualmente durante a escrita deste teste) —
    checar o disco depois do fato e' cego ao mesmo jeito que monkeypatch.chdir
    sozinho e' cego ao tempdir. A prova real e' interceptar
    SpooledTemporaryFile.rollover, o unico metodo que materializa bytes da
    foto num arquivo de verdade.

    O payload de ~3 MB fica na faixa critica (1-8 MB): grande o suficiente pra
    estourar o spool padrao do Starlette (1 MB) se o fix de cupcam/web/api.py
    (MultiPartParser.spool_max_size elevado) nao estivesse em vigor, mas
    dentro do limite de 8 MB aceito pela rota.
    """
    turma_id = _criar_turma()
    monkeypatch.setattr(api, "gerar_embedding_de_bytes", lambda dados: EMBEDDING_FAKE)
    monkeypatch.setattr(api, "gerar_thumbnail_de_bytes", lambda dados: b"thumbjpeg")

    rollovers_detectados = []
    rollover_original = tempfile.SpooledTemporaryFile.rollover

    def rollover_espiao(self):
        rollovers_detectados.append(True)
        return rollover_original(self)

    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "rollover", rollover_espiao)

    foto_grande = b"\xff\xd8" + b"x" * (3 * 1024 * 1024)  # ~3 MB, faixa critica do rollover

    resposta = _postar_aluno(cliente, turma_id=turma_id, conteudo=foto_grande)

    assert resposta.status_code == 201
    assert rollovers_detectados == [], (
        "SpooledTemporaryFile fez rollover pra disco durante o upload da foto — "
        "a garantia de 'nunca toca o disco' foi violada."
    )


def test_cadastrar_aluno_payload_gigante_devolve_413_sem_ler_o_corpo(cliente):
    """Content-Length declarado de 30 MB (acima do limite do corpo inteiro, hoje
    21 MB) deve virar 413 pelo LimitadorDeCorpo na Camada 1 (so' olhando o
    header), sem nem precisar ler um byte do corpo.

    Monta um multipart real de ~30 MB (mais simples e mais realista que forjar
    so' o header) — o TestClient calcula e manda o Content-Length sozinho.
    """
    turma_id = _criar_turma()
    conteudo_30mb = b"x" * (30 * 1024 * 1024)

    resposta = _postar_aluno(cliente, turma_id=turma_id, conteudo=conteudo_30mb)

    assert resposta.status_code == 413
    assert "limite" in resposta.json()["detail"].lower()


def test_cadastrar_aluno_payload_gigante_nunca_faz_rollover(cliente, monkeypatch):
    """Guardiao estendido: a prova de que o CRITICAL morreu.

    Antes desta correcao, um upload grande passava pelo Content-Length check
    tardio (dentro da rota, so' depois do parse) e o parser multipart chegava
    a rolar bytes da foto pra disco antes do handler barrar o tamanho. Este
    teste usa o mesmo espiao de SpooledTemporaryFile.rollover do teste guardiao
    acima, mas com um payload BEM acima do limite do corpo inteiro (30 MB vs.
    os 21 MB de LIMITE_CORPO_REQUISICAO_BYTES desde a Task 5) — se o
    LimitadorDeCorpo falhar em cortar a requisicao cedo, o parser vai tentar
    materializar os bytes excedentes no spool e o rollover dispara.

    Duas asserções compõem a prova: resposta 413 (a requisicao foi barrada) E
    rollovers_detectados == [] (nenhum byte da foto tocou o disco durante a
    tentativa) — a segunda e' a que realmente importa pra regra inegociavel do
    projeto.
    """
    turma_id = _criar_turma()

    rollovers_detectados = []
    rollover_original = tempfile.SpooledTemporaryFile.rollover

    def rollover_espiao(self):
        rollovers_detectados.append(True)
        return rollover_original(self)

    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "rollover", rollover_espiao)

    conteudo_30mb = b"\xff\xd8" + b"x" * (30 * 1024 * 1024)  # ~30 MB, bem acima do limite

    resposta = _postar_aluno(cliente, turma_id=turma_id, conteudo=conteudo_30mb)

    assert resposta.status_code == 413
    assert rollovers_detectados == [], (
        "SpooledTemporaryFile fez rollover pra disco durante um upload de 20 MB — "
        "o LimitadorDeCorpo nao cortou a requisicao a tempo do parser rolar bytes "
        "da foto pro disco. A garantia de 'nunca toca o disco' foi violada."
    )


# --- LimitadorDeCorpo, Camada 2 (contagem real de bytes) ----------------------
#
# TestClient sempre manda Content-Length honesto — nunca exercita a Camada 2
# (contagem real dos bytes conforme chegam), a unica defesa contra corpo sem
# Content-Length ou com o header mentiroso (menor que o corpo de verdade).
# Aqui o middleware e' chamado direto como app ASGI puro: montamos um scope
# http minimo e alimentamos `receive()` manualmente com mensagens http.request
# em pedacos (chunks), sem passar pelo TestClient/Starlette.
#
# O "app interno" (o que o LimitadorDeCorpo envolve) e' um espiao que so' fica
# chamando receive() e somando os bytes que recebe — serve pra provar que ele
# NUNCA viu o corpo inteiro antes do middleware cortar com _CorpoGrandeDemais.

LIMITE_TESTE_BYTES = 100


def _scope_http(headers=None):
    """Scope ASGI http minimo — so' os campos que LimitadorDeCorpo le."""
    return {
        "type": "http",
        "method": "POST",
        "path": "/admin/alunos",
        "headers": headers or [],
    }


def _fabrica_receive_em_chunks(chunks):
    """Devolve um receive() que entrega cada chunk como uma mensagem
    http.request separada (more_body=True ate' o ultimo), simulando o corpo
    chegando aos poucos pela rede."""
    restantes = list(chunks)

    async def receive():
        corpo = restantes.pop(0)
        return {
            "type": "http.request",
            "body": corpo,
            "more_body": bool(restantes),
        }

    return receive


class _AppInternoEspiao:
    """App ASGI interno falso: so' consome receive() em loop ate' more_body
    acabar, somando bytes recebidos — nunca gera resposta sozinho (o
    LimitadorDeCorpo e' quem responde 413 quando a excecao estoura)."""

    def __init__(self):
        self.bytes_recebidos = 0
        self.mensagens_recebidas = 0

    async def __call__(self, scope, receive, send):
        while True:
            mensagem = await receive()
            self.mensagens_recebidas += 1
            self.bytes_recebidos += len(mensagem.get("body", b""))
            if not mensagem.get("more_body", False):
                break


async def _rodar_middleware(chunks, headers=None):
    """Roda o LimitadorDeCorpo com um app interno espiao e devolve
    (app_interno, respostas_enviadas)."""
    app_interno = _AppInternoEspiao()
    middleware = LimitadorDeCorpo(app_interno, limite=LIMITE_TESTE_BYTES)

    respostas = []

    async def send(mensagem):
        respostas.append(mensagem)

    receive = _fabrica_receive_em_chunks(chunks)
    await middleware(_scope_http(headers), receive, send)

    return app_interno, respostas


def test_limitador_corpo_camada2_sem_content_length_corta_413():
    """Sem header Content-Length (cai direto na Camada 2): corpo em chunks
    que somados passam do limite deve virar 413 ANTES do app interno receber
    tudo — prova que a contagem real de bytes barra a requisicao no meio do
    caminho, nao so' depois de o corpo inteiro ja ter chegado."""
    chunks = [b"x" * 40, b"x" * 40, b"x" * 40]  # soma 120 bytes > limite de 100

    app_interno, respostas = asyncio.run(_rodar_middleware(chunks, headers=[]))

    assert respostas[0]["type"] == "http.response.start"
    assert respostas[0]["status"] == 413
    # o app interno parou de receber bytes assim que o total estourou o
    # limite (no terceiro chunk, com 80 + 40 = 120) — nunca viu os 120 bytes
    # completos nem o more_body=False final.
    assert app_interno.bytes_recebidos < sum(len(c) for c in chunks)
    assert app_interno.mensagens_recebidas < len(chunks)


def test_limitador_corpo_camada2_content_length_mentiroso_corta_413():
    """Content-Length declarado pequeno (passa a Camada 1) mas corpo real
    grande: a Camada 2 pega pela contagem de bytes de verdade, nao confia no
    header."""
    headers = [(b"content-length", b"10")]  # mentira: declara so' 10 bytes
    chunks = [b"x" * 60, b"x" * 60]  # corpo real: 120 bytes > limite de 100

    app_interno, respostas = asyncio.run(_rodar_middleware(chunks, headers=headers))

    assert respostas[0]["type"] == "http.response.start"
    assert respostas[0]["status"] == 413
    assert app_interno.bytes_recebidos < sum(len(c) for c in chunks)


def test_limitador_corpo_camada2_corpo_dentro_do_limite_passa():
    """Controle: corpo real dentro do limite (sem Content-Length) deve
    passar inteiro pro app interno, sem 413."""
    chunks = [b"x" * 30, b"x" * 30]  # soma 60 bytes <= limite de 100

    app_interno, respostas = asyncio.run(_rodar_middleware(chunks, headers=[]))

    assert respostas == []  # LimitadorDeCorpo nao gerou resposta nenhuma
    assert app_interno.bytes_recebidos == 60
    assert app_interno.mensagens_recebidas == len(chunks)


# --- POST /admin/alunos/{ra}/turma --------------------------------------------

def test_mudar_turma_aluno_sem_chave_devolve_401(cliente):
    resposta = cliente.post("/admin/alunos/RA1/turma", json={"turma_id": 1})
    assert resposta.status_code == 401


def test_mudar_turma_aluno_ok(cliente):
    turma_origem_id = _criar_turma(nome="32TA - Fisica", sala_id="sala_32A")
    turma_destino_id = _criar_turma(nome="32TB - Biologia", sala_id="sala_32B")
    _criar_aluno("RA1", "Ana", turma_origem_id)

    resposta = cliente.post(
        "/admin/alunos/RA1/turma",
        headers=HEADERS,
        json={"turma_id": turma_destino_id},
    )

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo == {
        "ra": "RA1",
        "nome": "Ana",
        "turma_anterior": "32TA - Fisica",
        "turma_id": turma_destino_id,
    }

    with banco.get_connection() as conn:
        aluno = conn.execute("SELECT turma_id FROM alunos WHERE ra = ?", ("RA1",)).fetchone()
    assert aluno["turma_id"] == turma_destino_id


def test_mudar_turma_aluno_ra_inexistente_devolve_404(cliente):
    turma_id = _criar_turma()

    resposta = cliente.post(
        "/admin/alunos/RA_FANTASMA/turma",
        headers=HEADERS,
        json={"turma_id": turma_id},
    )

    assert resposta.status_code == 404


def test_mudar_turma_aluno_turma_inexistente_devolve_404(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)

    resposta = cliente.post(
        "/admin/alunos/RA1/turma",
        headers=HEADERS,
        json={"turma_id": 999},
    )

    assert resposta.status_code == 404


# --- DELETE /admin/alunos/{ra} -------------------------------------------------

def test_deletar_aluno_sem_chave_devolve_401(cliente):
    resposta = cliente.delete("/admin/alunos/RA1")
    assert resposta.status_code == 401


def test_deletar_aluno_sem_historico_ok(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)

    resposta = cliente.delete("/admin/alunos/RA1", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json() == {"ra": "RA1", "nome": "Ana"}

    with banco.get_connection() as conn:
        aluno = conn.execute("SELECT * FROM alunos WHERE ra = ?", ("RA1",)).fetchone()
        face = conn.execute(
            "SELECT * FROM faces_cadastradas WHERE aluno_ra = ?", ("RA1",)
        ).fetchone()
    assert aluno is None
    assert face is None


def test_deletar_aluno_ra_inexistente_devolve_404(cliente):
    resposta = cliente.delete("/admin/alunos/RA_FANTASMA", headers=HEADERS)
    assert resposta.status_code == 404


def test_deletar_aluno_com_historico_sem_confirmacao_devolve_409(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "RA1", presente=1, detectado=1)

    resposta = cliente.delete("/admin/alunos/RA1", headers=HEADERS)

    assert resposta.status_code == 409
    assert resposta.json()["detail"] == {"nome": "Ana", "total_registros": 1}

    with banco.get_connection() as conn:
        aluno = conn.execute("SELECT * FROM alunos WHERE ra = ?", ("RA1",)).fetchone()
    assert aluno is not None


def test_deletar_aluno_com_historico_confirmado_ok(cliente):
    turma_id = _criar_turma()
    _criar_aluno("RA1", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "RA1", presente=1, detectado=1)

    resposta = cliente.delete(
        "/admin/alunos/RA1", headers=HEADERS, params={"confirmar_historico": "true"}
    )

    assert resposta.status_code == 200
    assert resposta.json() == {"ra": "RA1", "nome": "Ana"}

    with banco.get_connection() as conn:
        aluno = conn.execute("SELECT * FROM alunos WHERE ra = ?", ("RA1",)).fetchone()
        chamada = conn.execute(
            "SELECT * FROM chamada WHERE aluno_ra = ?", ("RA1",)
        ).fetchone()
    assert aluno is None
    assert chamada is None


# --- POST /admin/alunos com foto OPCIONAL (C7) --------------------------------

def test_cadastrar_aluno_sem_foto_ok(cliente):
    """Sem o campo foto no multipart: aluno e' criado sem embedding nem thumb —
    existe no banco mas a camera nao o reconhece."""
    turma_id = _criar_turma()

    resposta = cliente.post(
        "/admin/alunos",
        headers=HEADERS,
        data={"ra": "RA1", "nome": "Ana", "turma_id": str(turma_id)},
    )

    assert resposta.status_code == 201
    with banco.get_connection() as conn:
        aluno = conn.execute("SELECT * FROM alunos WHERE ra = ?", ("RA1",)).fetchone()
        face = conn.execute(
            "SELECT * FROM faces_cadastradas WHERE aluno_ra = ?", ("RA1",)
        ).fetchone()
    assert aluno["nome"] == "Ana"
    assert aluno["foto_thumb"] is None
    assert face is None

    visao = cliente.get("/admin/visao", headers=HEADERS).json()
    ana = next(a for a in visao["alunos"] if a["ra"] == "RA1")
    assert ana["tem_reconhecimento"] is False


def test_cadastrar_aluno_com_foto_gera_embedding_e_thumb(cliente, monkeypatch):
    turma_id = _criar_turma()
    monkeypatch.setattr(api, "gerar_embedding_de_bytes", lambda dados: EMBEDDING_FAKE)
    monkeypatch.setattr(api, "gerar_thumbnail_de_bytes", lambda dados: b"thumbjpeg")

    resposta = _postar_aluno(cliente, ra="RA1", nome="Ana", turma_id=turma_id)

    assert resposta.status_code == 201
    with banco.get_connection() as conn:
        aluno = conn.execute("SELECT * FROM alunos WHERE ra = ?", ("RA1",)).fetchone()
        face = conn.execute(
            "SELECT * FROM faces_cadastradas WHERE aluno_ra = ?", ("RA1",)
        ).fetchone()
    assert aluno["foto_thumb"] == b"thumbjpeg"
    assert face["embedding"] == EMBEDDING_FAKE


# --- PUT /admin/alunos/{ra} ----------------------------------------------------

def _criar_aluno_com_foto(ra, nome, turma_id, embedding=EMBEDDING_FAKE, thumb=b"thumb1"):
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO alunos (ra, nome, turma_id, foto_thumb) VALUES (?, ?, ?, ?)",
            (ra, nome, turma_id, thumb),
        )
        conn.execute(
            "INSERT INTO faces_cadastradas (aluno_ra, embedding) VALUES (?, ?)",
            (ra, embedding),
        )


def test_editar_aluno_sem_chave_devolve_401(cliente):
    resposta = cliente.put("/admin/alunos/RA1", data={"nome": "X", "turma_id": "1"})
    assert resposta.status_code == 401


def test_editar_aluno_muda_nome_e_turma_mantendo_foto(cliente):
    t1 = _criar_turma(nome="T1", sala_id="sala_A")
    t2 = _criar_turma(nome="T2", sala_id="sala_B")
    _criar_aluno_com_foto("RA1", "Ana", t1)

    resposta = cliente.put(
        "/admin/alunos/RA1",
        headers=HEADERS,
        data={"nome": "Ana Nova", "turma_id": str(t2)},
    )

    assert resposta.status_code == 200
    visao = cliente.get("/admin/visao", headers=HEADERS).json()
    ana = next(a for a in visao["alunos"] if a["ra"] == "RA1")
    assert ana["nome"] == "Ana Nova"
    assert ana["turma_id"] == t2
    assert ana["tem_reconhecimento"] is True  # foto intacta


def test_editar_aluno_remover_foto(cliente):
    t1 = _criar_turma()
    _criar_aluno_com_foto("RA1", "Ana", t1)

    resposta = cliente.put(
        "/admin/alunos/RA1",
        headers=HEADERS,
        data={"nome": "Ana", "turma_id": str(t1), "remover_foto": "true"},
    )

    assert resposta.status_code == 200
    foto = cliente.get("/admin/alunos/RA1/foto", headers=HEADERS)
    assert foto.status_code == 404
    with banco.get_connection() as conn:
        face = conn.execute(
            "SELECT * FROM faces_cadastradas WHERE aluno_ra = ?", ("RA1",)
        ).fetchone()
    assert face is None


def test_editar_aluno_nova_foto(cliente, monkeypatch):
    t1 = _criar_turma()
    _criar_aluno_com_foto("RA1", "Ana", t1, embedding=b"velho", thumb=b"thumbvelho")
    monkeypatch.setattr(api, "gerar_embedding_de_bytes", lambda dados: b"novo")
    monkeypatch.setattr(api, "gerar_thumbnail_de_bytes", lambda dados: b"thumbnovo")

    resposta = cliente.put(
        "/admin/alunos/RA1",
        headers=HEADERS,
        data={"nome": "Ana", "turma_id": str(t1)},
        files={"foto": ("foto.jpg", FOTO_FAKE, "image/jpeg")},
    )

    assert resposta.status_code == 200
    with banco.get_connection() as conn:
        emb = conn.execute(
            "SELECT embedding FROM faces_cadastradas WHERE aluno_ra = ?", ("RA1",)
        ).fetchone()["embedding"]
        thumb = conn.execute(
            "SELECT foto_thumb FROM alunos WHERE ra = ?", ("RA1",)
        ).fetchone()["foto_thumb"]
    assert emb == b"novo" and thumb == b"thumbnovo"


def test_editar_aluno_inexistente_devolve_404(cliente):
    t1 = _criar_turma()
    resposta = cliente.put(
        "/admin/alunos/RA_FANTASMA",
        headers=HEADERS,
        data={"nome": "X", "turma_id": str(t1)},
    )
    assert resposta.status_code == 404


# --- GET /admin/alunos/{ra}/foto ----------------------------------------------

def test_get_foto_sem_chave_devolve_401(cliente):
    resposta = cliente.get("/admin/alunos/RA1/foto")
    assert resposta.status_code == 401


def test_get_foto_devolve_jpeg(cliente):
    t1 = _criar_turma()
    _criar_aluno_com_foto("RA1", "Ana", t1, thumb=b"osbytesdathumb")

    resposta = cliente.get("/admin/alunos/RA1/foto", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.headers["content-type"].startswith("image/jpeg")
    assert resposta.content == b"osbytesdathumb"


def test_get_foto_aluno_sem_foto_devolve_404(cliente):
    t1 = _criar_turma()
    _criar_aluno("RA1", "Ana", t1)  # sem thumb

    resposta = cliente.get("/admin/alunos/RA1/foto", headers=HEADERS)
    assert resposta.status_code == 404


# --- PUT /admin/turmas/{id} ----------------------------------------------------

def test_editar_turma_sem_chave_devolve_401(cliente):
    resposta = cliente.put("/admin/turmas/1", json={"nome": "X", "sala_id": "s"})
    assert resposta.status_code == 401


def test_editar_turma_ok(cliente):
    tid = _criar_turma()
    resposta = cliente.put(
        f"/admin/turmas/{tid}",
        headers=HEADERS,
        json={"nome": "Nova", "sala_id": "SALA-9"},
    )
    assert resposta.status_code == 200
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT * FROM turmas WHERE id = ?", (tid,)).fetchone()
    assert linha["nome"] == "Nova" and linha["sala_id"] == "SALA-9"


def test_editar_turma_inexistente_devolve_404(cliente):
    resposta = cliente.put(
        "/admin/turmas/999", headers=HEADERS, json={"nome": "X", "sala_id": "s"}
    )
    assert resposta.status_code == 404


def test_editar_turma_campo_vazio_devolve_422(cliente):
    tid = _criar_turma()
    resposta = cliente.put(
        f"/admin/turmas/{tid}", headers=HEADERS, json={"nome": "", "sala_id": "s"}
    )
    assert resposta.status_code == 422


# --- DELETE /admin/turmas/{id} -------------------------------------------------

def test_excluir_turma_sem_chave_devolve_401(cliente):
    resposta = cliente.delete("/admin/turmas/1")
    assert resposta.status_code == 401


def test_excluir_turma_vazia_ok(cliente):
    tid = _criar_turma()
    resposta = cliente.delete(f"/admin/turmas/{tid}", headers=HEADERS)
    assert resposta.status_code == 200
    assert resposta.json() == {"id": tid, "nome": "32TB - Biologia"}
    with banco.get_connection() as conn:
        assert conn.execute("SELECT 1 FROM turmas WHERE id = ?", (tid,)).fetchone() is None


def test_excluir_turma_com_alunos_devolve_409(cliente):
    tid = _criar_turma()
    _criar_aluno("RA1", "Ana", tid)
    resposta = cliente.delete(f"/admin/turmas/{tid}", headers=HEADERS)
    assert resposta.status_code == 409
    assert resposta.json()["detail"]["total_alunos"] == 1


def test_excluir_turma_inexistente_devolve_404(cliente):
    resposta = cliente.delete("/admin/turmas/999", headers=HEADERS)
    assert resposta.status_code == 404


# --- Rotas /admin/materias/* ---------------------------------------------------

def test_listar_materias_sem_chave_devolve_401(cliente):
    resposta = cliente.get("/admin/materias")
    assert resposta.status_code == 401


def test_listar_materias_vazio(cliente):
    resposta = cliente.get("/admin/materias", headers=HEADERS)
    assert resposta.status_code == 200
    assert resposta.json() == []


def test_listar_materias_ordenado_por_nome(cliente):
    _criar_materia("Quimica")
    _criar_materia("Biologia")

    resposta = cliente.get("/admin/materias", headers=HEADERS)

    assert resposta.status_code == 200
    assert [m["nome"] for m in resposta.json()] == ["Biologia", "Quimica"]


def test_criar_materia_ok(cliente):
    resposta = cliente.post("/admin/materias", headers=HEADERS, json={"nome": "Biologia"})

    assert resposta.status_code == 201
    id_materia = resposta.json()["id"]
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT nome FROM materias WHERE id = ?", (id_materia,)).fetchone()
    assert linha["nome"] == "Biologia"


def test_criar_materia_nome_vazio_devolve_422(cliente):
    resposta = cliente.post("/admin/materias", headers=HEADERS, json={"nome": "   "})
    assert resposta.status_code == 422


def test_criar_materia_duplicada_devolve_422(cliente):
    _criar_materia("Biologia")
    resposta = cliente.post("/admin/materias", headers=HEADERS, json={"nome": "biologia"})
    assert resposta.status_code == 422


def test_editar_materia_ok(cliente):
    id_materia = _criar_materia("Biolgia")

    resposta = cliente.put(
        f"/admin/materias/{id_materia}", headers=HEADERS, json={"nome": "Biologia"}
    )

    assert resposta.status_code == 200
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT nome FROM materias WHERE id = ?", (id_materia,)).fetchone()
    assert linha["nome"] == "Biologia"


def test_editar_materia_inexistente_devolve_404(cliente):
    resposta = cliente.put("/admin/materias/999", headers=HEADERS, json={"nome": "X"})
    assert resposta.status_code == 404


def test_editar_materia_nome_vazio_devolve_422(cliente):
    id_materia = _criar_materia("Biologia")
    resposta = cliente.put(f"/admin/materias/{id_materia}", headers=HEADERS, json={"nome": ""})
    assert resposta.status_code == 422


def test_excluir_materia_ok(cliente):
    id_materia = _criar_materia("Biologia")

    resposta = cliente.delete(f"/admin/materias/{id_materia}", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json() == {"id": id_materia, "nome": "Biologia"}
    with banco.get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM materias WHERE id = ?", (id_materia,)
        ).fetchone() is None


def test_excluir_materia_em_uso_devolve_409(cliente):
    """Materia vinculada a uma aula nao pode sumir por baixo dela."""
    tid = _criar_turma()
    id_materia = _criar_materia("Biologia")
    _criar_aula(tid, materia_id=id_materia)

    resposta = cliente.delete(f"/admin/materias/{id_materia}", headers=HEADERS)

    assert resposta.status_code == 409
    assert resposta.json()["detail"] == {"nome": "Biologia", "total_aulas": 1}


def test_excluir_materia_inexistente_devolve_404(cliente):
    resposta = cliente.delete("/admin/materias/999", headers=HEADERS)
    assert resposta.status_code == 404


def test_excluir_materia_sem_chave_devolve_401(cliente):
    resposta = cliente.delete("/admin/materias/1")
    assert resposta.status_code == 401


# --- Rotas /admin/turmas/{id}/aulas e /admin/aulas/{id} ------------------------

def test_listar_aulas_da_turma_sem_chave_devolve_401(cliente):
    resposta = cliente.get("/admin/turmas/1/aulas")
    assert resposta.status_code == 401


def test_listar_aulas_da_turma_vazio(cliente):
    tid = _criar_turma()
    resposta = cliente.get(f"/admin/turmas/{tid}/aulas", headers=HEADERS)
    assert resposta.status_code == 200
    assert resposta.json() == []


def test_listar_aulas_da_turma_traz_materia_e_dia(cliente):
    tid = _criar_turma()
    id_materia = _criar_materia("Biologia")
    aid = _criar_aula(tid, dia_semana=1, materia_id=id_materia)

    resposta = cliente.get(f"/admin/turmas/{tid}/aulas", headers=HEADERS)

    assert resposta.status_code == 200
    aulas = resposta.json()
    assert len(aulas) == 1
    assert aulas[0]["id"] == aid
    assert aulas[0]["materia_nome"] == "Biologia"
    assert aulas[0]["dia_semana_nome"] == "segunda"


def test_listar_aulas_da_turma_inclui_aula_sem_materia(cliente):
    """LEFT JOIN: aula sem materia continua na lista, so' com materia_nome None."""
    tid = _criar_turma()
    _criar_aula(tid)

    resposta = cliente.get(f"/admin/turmas/{tid}/aulas", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json()[0]["materia_nome"] is None


def test_criar_aula_ok(cliente):
    tid = _criar_turma()

    resposta = cliente.post(
        f"/admin/turmas/{tid}/aulas",
        headers=HEADERS,
        json={"dia_semana": 3, "hora_inicio": "09:00", "hora_fim": "09:45"},
    )

    assert resposta.status_code == 201
    aid = resposta.json()["id"]
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT * FROM aulas WHERE id = ?", (aid,)).fetchone()
    assert linha["turma_id"] == tid
    assert linha["hora_inicio"] == "09:00"
    assert linha["materia_id"] is None


def test_criar_aula_com_materia_ok(cliente):
    tid = _criar_turma()
    id_materia = _criar_materia("Biologia")

    resposta = cliente.post(
        f"/admin/turmas/{tid}/aulas",
        headers=HEADERS,
        json={
            "dia_semana": 3,
            "hora_inicio": "09:00",
            "hora_fim": "09:45",
            "materia_id": id_materia,
        },
    )

    assert resposta.status_code == 201
    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT materia_id FROM aulas WHERE id = ?", (resposta.json()["id"],)
        ).fetchone()
    assert linha["materia_id"] == id_materia


def test_criar_aula_normaliza_horario_sem_zero(cliente):
    """A normalizacao mora no gestao/aulas.py — a API so' repassa o que recebeu."""
    tid = _criar_turma()

    resposta = cliente.post(
        f"/admin/turmas/{tid}/aulas",
        headers=HEADERS,
        json={"dia_semana": 3, "hora_inicio": "9:00", "hora_fim": "9:45"},
    )

    assert resposta.status_code == 201
    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT hora_inicio, hora_fim FROM aulas WHERE id = ?", (resposta.json()["id"],)
        ).fetchone()
    assert linha["hora_inicio"] == "09:00" and linha["hora_fim"] == "09:45"


def test_criar_aula_conflito_devolve_409(cliente):
    """Mesma sala + mesmo dia com horario sobreposto (turmas diferentes) -> 409."""
    _criar_turma(nome="A", sala_id="SALA-1")
    tid_b = _criar_turma(nome="B", sala_id="SALA-1")
    with banco.get_connection() as conn:
        tid_a = conn.execute("SELECT id FROM turmas WHERE nome = 'A'").fetchone()["id"]
    _criar_aula(tid_a, dia_semana=1, hora_inicio="08:00", hora_fim="10:00")

    resposta = cliente.post(
        f"/admin/turmas/{tid_b}/aulas",
        headers=HEADERS,
        json={"dia_semana": 1, "hora_inicio": "09:00", "hora_fim": "11:00"},
    )

    assert resposta.status_code == 409
    assert resposta.json()["detail"] == {"nome": "A"}


def test_criar_aula_dia_invalido_devolve_422(cliente):
    tid = _criar_turma()
    resposta = cliente.post(
        f"/admin/turmas/{tid}/aulas",
        headers=HEADERS,
        json={"dia_semana": 9, "hora_inicio": "08:00", "hora_fim": "09:00"},
    )
    assert resposta.status_code == 422


def test_criar_aula_hora_invalida_devolve_422(cliente):
    tid = _criar_turma()
    resposta = cliente.post(
        f"/admin/turmas/{tid}/aulas",
        headers=HEADERS,
        json={"dia_semana": 1, "hora_inicio": "25:00", "hora_fim": "09:00"},
    )
    assert resposta.status_code == 422


def test_criar_aula_fim_antes_do_inicio_devolve_422(cliente):
    tid = _criar_turma()
    resposta = cliente.post(
        f"/admin/turmas/{tid}/aulas",
        headers=HEADERS,
        json={"dia_semana": 1, "hora_inicio": "09:40", "hora_fim": "08:00"},
    )
    assert resposta.status_code == 422


def test_criar_aula_turma_inexistente_devolve_422(cliente):
    resposta = cliente.post(
        "/admin/turmas/999/aulas",
        headers=HEADERS,
        json={"dia_semana": 1, "hora_inicio": "08:00", "hora_fim": "09:00"},
    )
    assert resposta.status_code == 422


def test_criar_aula_materia_inexistente_devolve_422(cliente):
    tid = _criar_turma()
    resposta = cliente.post(
        f"/admin/turmas/{tid}/aulas",
        headers=HEADERS,
        json={"dia_semana": 1, "hora_inicio": "08:00", "hora_fim": "09:00", "materia_id": 999},
    )
    assert resposta.status_code == 422


def test_criar_aula_sem_chave_devolve_401(cliente):
    resposta = cliente.post(
        "/admin/turmas/1/aulas",
        json={"dia_semana": 1, "hora_inicio": "08:00", "hora_fim": "09:00"},
    )
    assert resposta.status_code == 401


def test_editar_aula_ok(cliente):
    tid = _criar_turma()
    aid = _criar_aula(tid, dia_semana=1, hora_inicio="08:00", hora_fim="09:40")

    resposta = cliente.put(
        f"/admin/aulas/{aid}",
        headers=HEADERS,
        json={"dia_semana": 4, "hora_inicio": "13:00", "hora_fim": "14:00"},
    )

    assert resposta.status_code == 200
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT * FROM aulas WHERE id = ?", (aid,)).fetchone()
    assert linha["dia_semana"] == 4
    assert linha["hora_inicio"] == "13:00" and linha["hora_fim"] == "14:00"


def test_editar_aula_sem_materia_id_limpa_a_materia(cliente):
    """PINA o comportamento de PUT como substituicao TOTAL do recurso.

    materia_id omitido no corpo cai no default None do model e LIMPA a materia
    da aula. Isso e' intencional (decisao de 25/07/2026): o front tem que
    reenviar a materia atual junto no PUT. O teste existe pra um refactor
    futuro nao mudar isso por acidente — se ele quebrar, foi mudanca de
    contrato, nao bug do teste.
    """
    tid = _criar_turma()
    id_materia = _criar_materia("Biologia")
    aid = _criar_aula(tid, materia_id=id_materia)

    resposta = cliente.put(
        f"/admin/aulas/{aid}",
        headers=HEADERS,
        json={"dia_semana": 1, "hora_inicio": "08:00", "hora_fim": "09:40"},
    )

    assert resposta.status_code == 200
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT materia_id FROM aulas WHERE id = ?", (aid,)).fetchone()
    assert linha["materia_id"] is None


def test_editar_aula_conflito_devolve_409(cliente):
    tid_a = _criar_turma(nome="A", sala_id="SALA-1")
    tid_b = _criar_turma(nome="B", sala_id="SALA-1")
    _criar_aula(tid_a, dia_semana=1, hora_inicio="08:00", hora_fim="10:00")
    # Aula de B encostada, sem sobrepor — vai ser editada pra dentro do intervalo de A.
    aid_b = _criar_aula(tid_b, dia_semana=1, hora_inicio="10:00", hora_fim="12:00")

    resposta = cliente.put(
        f"/admin/aulas/{aid_b}",
        headers=HEADERS,
        json={"dia_semana": 1, "hora_inicio": "09:00", "hora_fim": "11:00"},
    )

    assert resposta.status_code == 409
    assert resposta.json()["detail"] == {"nome": "A"}


def test_editar_aula_nao_conflita_com_ela_mesma(cliente):
    """A propria aula e' ignorada na checagem de conflito (senao editar travaria)."""
    tid = _criar_turma()
    aid = _criar_aula(tid, dia_semana=1, hora_inicio="08:00", hora_fim="10:00")

    resposta = cliente.put(
        f"/admin/aulas/{aid}",
        headers=HEADERS,
        json={"dia_semana": 1, "hora_inicio": "08:30", "hora_fim": "10:30"},
    )

    assert resposta.status_code == 200


def test_editar_aula_inexistente_devolve_404(cliente):
    resposta = cliente.put(
        "/admin/aulas/999",
        headers=HEADERS,
        json={"dia_semana": 1, "hora_inicio": "08:00", "hora_fim": "09:00"},
    )
    assert resposta.status_code == 404


def test_editar_aula_dia_invalido_devolve_422(cliente):
    tid = _criar_turma()
    aid = _criar_aula(tid)
    resposta = cliente.put(
        f"/admin/aulas/{aid}",
        headers=HEADERS,
        json={"dia_semana": 9, "hora_inicio": "08:00", "hora_fim": "09:00"},
    )
    assert resposta.status_code == 422


def test_editar_aula_materia_inexistente_devolve_422(cliente):
    tid = _criar_turma()
    aid = _criar_aula(tid)
    resposta = cliente.put(
        f"/admin/aulas/{aid}",
        headers=HEADERS,
        json={"dia_semana": 1, "hora_inicio": "08:00", "hora_fim": "09:00", "materia_id": 999},
    )
    assert resposta.status_code == 422


def test_editar_aula_sem_chave_devolve_401(cliente):
    resposta = cliente.put(
        "/admin/aulas/1",
        json={"dia_semana": 1, "hora_inicio": "08:00", "hora_fim": "09:00"},
    )
    assert resposta.status_code == 401


def test_excluir_aula_ok(cliente):
    tid = _criar_turma()
    aid = _criar_aula(tid)

    resposta = cliente.delete(f"/admin/aulas/{aid}", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json() == {"id": aid}
    with banco.get_connection() as conn:
        assert conn.execute("SELECT 1 FROM aulas WHERE id = ?", (aid,)).fetchone() is None


def test_excluir_aula_solta_sessao_sem_apagar(cliente):
    """Sessao que rodou na aula fica com aula_id NULL — o dado real da aula
    (chamada/engajamento) nunca e' apagado junto com a grade."""
    tid = _criar_turma()
    aid = _criar_aula(tid)
    sessao_id = _criar_sessao(tid)
    with banco.get_connection() as conn:
        conn.execute("UPDATE sessoes SET aula_id = ? WHERE id = ?", (aid, sessao_id))

    resposta = cliente.delete(f"/admin/aulas/{aid}", headers=HEADERS)

    assert resposta.status_code == 200
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT aula_id FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()
    assert linha["aula_id"] is None


def test_excluir_aula_inexistente_devolve_404(cliente):
    resposta = cliente.delete("/admin/aulas/999", headers=HEADERS)
    assert resposta.status_code == 404


def test_excluir_aula_sem_chave_devolve_401(cliente):
    resposta = cliente.delete("/admin/aulas/1")
    assert resposta.status_code == 401


# --- Rotas /camera/* (ciclo de vida da captura) --------------------------------
#
# camera_control (Task 5) e' sempre mockado aqui: estes testes verificam so' a
# casca da API (status code, corpo repassado, 409 em CameraJaRodando) — nunca
# devem disparar processo real nem tocar a camera de verdade.

def test_camera_estado_parada(cliente, monkeypatch):
    monkeypatch.setattr(api.camera_control, "ler_estado", lambda: {"rodando": False})

    resposta = cliente.get("/camera/estado", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json()["rodando"] is False


def test_camera_ligar_ja_rodando_devolve_409(cliente, monkeypatch):
    from cupcam.web.camera_control import CameraJaRodando

    def _levanta(turma_id=None, modo=None, audio=None, professor_id=None):
        raise CameraJaRodando("uma camera ja esta em execucao")

    monkeypatch.setattr(api.camera_control, "ligar", _levanta)

    resposta = cliente.post("/camera/ligar", headers=HEADERS)

    assert resposta.status_code == 409


def test_camera_ligar_ok(cliente, monkeypatch):
    monkeypatch.setattr(
        api.camera_control, "ligar", lambda turma_id=None, modo=None, audio=None, professor_id=None: {"iniciando": True}
    )

    resposta = cliente.post("/camera/ligar", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json()["iniciando"] is True


def test_camera_ligar_sem_corpo_usa_turma_automatica(cliente, monkeypatch):
    """POST sem corpo (comportamento atual do front) chama ligar com turma_id None."""
    recebido = {}
    monkeypatch.setattr(
        api.camera_control,
        "ligar",
        lambda turma_id=None, modo=None, audio=None, professor_id=None: recebido.update(turma_id=turma_id, modo=modo)
        or {"iniciando": True},
    )

    resposta = cliente.post("/camera/ligar", headers=HEADERS)

    assert resposta.status_code == 200
    assert recebido["turma_id"] is None


def test_camera_ligar_com_turma_id_repassa_a_escolha(cliente, monkeypatch):
    """POST {"turma_id": 7} repassa a turma escolhida ao camera_control."""
    recebido = {}
    monkeypatch.setattr(
        api.camera_control,
        "ligar",
        lambda turma_id=None, modo=None, audio=None, professor_id=None: recebido.update(turma_id=turma_id, modo=modo)
        or {"iniciando": True},
    )

    resposta = cliente.post("/camera/ligar", headers=HEADERS, json={"turma_id": 7})

    assert resposta.status_code == 200
    assert recebido["turma_id"] == 7


# --- modos da camera ---------------------------------------------------------


def test_camera_modos_lista_todos_os_modos(cliente):
    """A tela monta os cartoes a partir daqui, pra texto e comportamento nao divergirem."""
    resposta = cliente.get("/camera/modos", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["padrao"] == modos.AULA
    assert [m["id"] for m in corpo["modos"]] == list(modos.MODOS)
    for item in corpo["modos"]:
        assert item["rotulo"] and item["resumo"]

    # So' Aula mede atencao — o app usa isso pra explicar o cartao. Comparado
    # contra modos.py em vez de uma lista literal de True/False: a lista fixa
    # quebrava a cada modo novo sem que nada de errado tivesse acontecido, e
    # dizia "sao tres" em vez de dizer a regra.
    assert {m["id"] for m in corpo["modos"] if m["mede_atencao"]} == {modos.AULA}


def test_camera_ligar_com_modo_repassa_a_escolha(cliente, monkeypatch):
    """O modo inicial escolhido antes de ligar chega ao camera_control."""
    recebido = {}
    monkeypatch.setattr(
        api.camera_control,
        "ligar",
        lambda turma_id=None, modo=None, audio=None, professor_id=None: recebido.update(turma_id=turma_id, modo=modo)
        or {"iniciando": True},
    )

    resposta = cliente.post(
        "/camera/ligar", headers=HEADERS, json={"turma_id": 7, "modo": modos.DESCANSO}
    )

    assert resposta.status_code == 200
    assert recebido["modo"] == modos.DESCANSO


def test_camera_ligar_com_modo_invalido_devolve_422(cliente, monkeypatch):
    """Modo desconhecido nao pode subir a captura em silencio no padrao."""
    chamou = []
    monkeypatch.setattr(
        api.camera_control,
        "ligar",
        lambda turma_id=None, modo=None, audio=None, professor_id=None: chamou.append(True) or {"iniciando": True},
    )

    resposta = cliente.post("/camera/ligar", headers=HEADERS, json={"modo": "ferias"})

    assert resposta.status_code == 422
    assert chamou == []  # nem chegou a disparar o processo


def test_camera_trocar_modo_escreve_comando(cliente, monkeypatch):
    recebido = {}
    monkeypatch.setattr(
        api.comando_modo,
        "escrever_modo",
        lambda modo: recebido.update(modo=modo) or modo,
    )

    resposta = cliente.post("/camera/modo", headers=HEADERS, json={"modo": modos.PROVA})

    assert resposta.status_code == 200
    assert recebido["modo"] == modos.PROVA
    corpo = resposta.json()
    assert corpo["modo"] == modos.PROVA
    # "aplicando": a troca so' vale no proximo ciclo do main, nao neste instante.
    assert corpo["aplicando"] is True


def test_camera_trocar_modo_invalido_devolve_422(cliente):
    resposta = cliente.post("/camera/modo", headers=HEADERS, json={"modo": "ferias"})

    assert resposta.status_code == 422


def test_camera_trocar_modo_exige_chave(cliente):
    """Trocar o modo muda o que vai pro banco — nao pode ficar aberto sem a chave."""
    resposta = cliente.post("/camera/modo", json={"modo": modos.AULA})

    assert resposta.status_code == 401


def test_camera_desligar_ok(cliente, monkeypatch):
    monkeypatch.setattr(api.camera_control, "desligar", lambda: {"parado": False})

    resposta = cliente.post("/camera/desligar", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json()["parado"] is False


def test_camera_estado_sem_chave_devolve_401(cliente):
    resposta = cliente.get("/camera/estado")
    assert resposta.status_code == 401


def test_ligar_e_desligar_o_microfone(cliente, tmp_path, monkeypatch):
    monkeypatch.setattr("cupcam.web.api.COMANDO_AUDIO_PATH", str(tmp_path / "cmd.json"))

    resposta = cliente.post("/camera/audio", json={"ativo": True}, headers=HEADERS)
    assert resposta.status_code == 200
    assert resposta.json()["ativo"] is True

    assert cliente.get("/camera/audio", headers=HEADERS).json()["ativo"] is True

    cliente.post("/camera/audio", json={"ativo": False}, headers=HEADERS)
    assert cliente.get("/camera/audio", headers=HEADERS).json()["ativo"] is False


def test_estado_do_audio_sem_comando_e_desligado(cliente, tmp_path, monkeypatch):
    """Sem comando nenhum o microfone esta desligado — o app nao pode mostrar
    "gravando" por causa de um arquivo ausente."""
    monkeypatch.setattr("cupcam.web.api.COMANDO_AUDIO_PATH", str(tmp_path / "nada.json"))

    assert cliente.get("/camera/audio", headers=HEADERS).json()["ativo"] is False


def test_corpo_sem_ativo_e_rejeitado(cliente):
    assert cliente.post("/camera/audio", json={}, headers=HEADERS).status_code == 422


def test_transcricao_inexistente_devolve_404(cliente):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.get(f"/sessoes/{sessao_id}/transcricao", headers=HEADERS)

    assert resposta.status_code == 404


def test_transcricao_existente_e_devolvida(cliente):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    banco.gravar_transcricao(
        sessao_id, texto="Hoje vimos mitose.", modelo="parakeet", duracao_seg=60,
        trechos=[{"segundo_inicio": 0, "segundo_fim": 4, "texto": "Hoje vimos mitose."}],
    )

    resposta = cliente.get(f"/sessoes/{sessao_id}/transcricao", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["texto"] == "Hoje vimos mitose."
    # expira_em vai pro app poder dizer ao professor ate' quando aquilo existe.
    assert corpo["expira_em"]


def test_chat_sem_transcricao_devolve_404(cliente):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chat", json={"pergunta": "resume"}, headers=HEADERS
    )

    assert resposta.status_code == 404


def test_chat_sem_chave_devolve_503(cliente, monkeypatch):
    """503 e nao 500: nao e' bug do servidor, e' capacidade nao configurada."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    banco.gravar_transcricao(
        sessao_id, texto="aula", modelo="parakeet", duracao_seg=1, trechos=[]
    )

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chat", json={"pergunta": "resume"}, headers=HEADERS
    )

    assert resposta.status_code == 503


def test_chat_responde_com_a_transcricao(cliente, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    banco.gravar_transcricao(
        sessao_id, texto="Hoje vimos mitose.", modelo="parakeet", duracao_seg=1,
        trechos=[],
    )
    monkeypatch.setattr(
        "cupcam.web.api.chat_ia.responder",
        lambda **kwargs: {"resposta": "Você falou de mitose.", "modelo": "falso"},
    )

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chat", json={"pergunta": "do que falei?"}, headers=HEADERS
    )

    assert resposta.status_code == 200
    assert resposta.json()["resposta"] == "Você falou de mitose."


def test_pergunta_vazia_e_rejeitada(cliente):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/chat", json={"pergunta": "   "}, headers=HEADERS
    )

    assert resposta.status_code == 422


def test_reprocessar_dispara_a_transcricao(cliente, monkeypatch, tmp_path):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    banco.iniciar_transcricao(sessao_id)
    banco.falhar_transcricao(1, "modelo nao carregou")
    wav = tmp_path / f"sessao-{sessao_id}.wav"
    wav.write_bytes(b"audio")
    monkeypatch.setattr("cupcam.web.api.AUDIO_DIR", str(tmp_path))
    disparos = []
    # Patch no MODULO DE ORIGEM, nao no api: o import de disparar_pos_sessao e'
    # tardio (dentro da funcao), pra evitar o ciclo main <-> web.
    monkeypatch.setattr(
        "cupcam.main.disparar_pos_sessao",
        lambda s, c: disparos.append((s, c)),
    )

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/transcricao/reprocessar", headers=HEADERS
    )

    assert resposta.status_code == 200
    assert resposta.json()["reprocessando"] is True
    assert disparos == [(sessao_id, str(wav))]


def test_reprocessar_sem_wav_devolve_404(cliente, monkeypatch, tmp_path):
    """Sem audio nao ha o que reprocessar. A tela nem mostra o botao nesse caso,
    mas a rota nao pode confiar nisso."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    monkeypatch.setattr("cupcam.web.api.AUDIO_DIR", str(tmp_path))

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/transcricao/reprocessar", headers=HEADERS
    )

    assert resposta.status_code == 404


def test_reprocessar_enquanto_roda_devolve_409(cliente, monkeypatch, tmp_path):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    banco.iniciar_transcricao(sessao_id)  # fica em 'transcrevendo', dentro do prazo
    wav = tmp_path / f"sessao-{sessao_id}.wav"
    wav.write_bytes(b"audio")
    monkeypatch.setattr("cupcam.web.api.AUDIO_DIR", str(tmp_path))

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/transcricao/reprocessar", headers=HEADERS
    )

    assert resposta.status_code == 409


def test_audio_da_sessao_e_servido(cliente, monkeypatch, tmp_path):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    wav = tmp_path / f"sessao-{sessao_id}.wav"
    wav.write_bytes(b"RIFF....WAVEfmt ")
    monkeypatch.setattr("cupcam.web.api.AUDIO_DIR", str(tmp_path))

    resposta = cliente.get(f"/sessoes/{sessao_id}/audio", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.headers["content-type"] == "audio/wav"
    assert resposta.content == b"RIFF....WAVEfmt "


def test_audio_inexistente_devolve_404(cliente, monkeypatch, tmp_path):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    monkeypatch.setattr("cupcam.web.api.AUDIO_DIR", str(tmp_path))

    assert cliente.get(f"/sessoes/{sessao_id}/audio", headers=HEADERS).status_code == 404


def test_audio_com_sessao_nao_numerica_e_rejeitado(cliente):
    """O caminho do WAV e' montado a partir do sessao_id. O FastAPI ja o valida
    como int, entao nao ha string do cliente entrando no caminho — este teste
    trava essa garantia contra uma mudanca futura de assinatura."""
    resposta = cliente.get("/sessoes/abc/audio", headers=HEADERS)

    assert resposta.status_code == 422


def test_audio_com_path_traversal_e_rejeitado(cliente):
    """Barra codificada (%2F) nem chega a validacao de tipo do FastAPI: o
    roteador do Starlette ja nao casa a rota com esse payload e devolve 404
    antes disso. A defesa acontece numa camada anterior a que o handler
    exerce, mas o resultado pratico e' o mesmo: nao ha como pedir outro
    arquivo, seja qual for a camada que recuse o pedido."""
    resposta = cliente.get("/sessoes/..%2F..%2Fcupcam.db/audio", headers=HEADERS)

    assert resposta.status_code == 404


def test_audio_serve_o_ultimo_trecho_da_sessao(cliente, monkeypatch, tmp_path):
    """Com o microfone religado no meio da aula existem varios WAVs da mesma
    sessao. A rota serve o ULTIMO, que e' o trecho correspondente a transcricao
    que a tela mostra (buscar_transcricao_da_sessao pega a mais recente)."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    (tmp_path / f"sessao-{sessao_id}-1.wav").write_bytes(b"primeiro trecho")
    (tmp_path / f"sessao-{sessao_id}-2.wav").write_bytes(b"segundo trecho")
    monkeypatch.setattr("cupcam.web.api.AUDIO_DIR", str(tmp_path))

    resposta = cliente.get(f"/sessoes/{sessao_id}/audio", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.content == b"segundo trecho"


def test_reprocessar_usa_o_wav_numerado(cliente, monkeypatch, tmp_path):
    """A rota de reprocessar tambem tem que achar o WAV no formato novo — o
    nome do arquivo mudou de sessao-{id}.wav para sessao-{id}-{n}.wav."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    transcricao_id = banco.iniciar_transcricao(sessao_id)
    banco.falhar_transcricao(transcricao_id, "modelo nao carregou")
    wav = tmp_path / f"sessao-{sessao_id}-1.wav"
    wav.write_bytes(b"audio")
    monkeypatch.setattr("cupcam.web.api.AUDIO_DIR", str(tmp_path))
    disparos = []
    monkeypatch.setattr(
        "cupcam.main.disparar_pos_sessao", lambda s, c: disparos.append((s, c))
    )

    resposta = cliente.post(
        f"/sessoes/{sessao_id}/transcricao/reprocessar", headers=HEADERS
    )

    assert resposta.status_code == 200
    assert disparos == [(sessao_id, str(wav))]

def test_excluir_audio_apaga_todos_os_trechos(cliente, monkeypatch, tmp_path):
    """O professor pede pra excluir "o audio da aula", nao "o ultimo trecho".

    Com o microfone religado no meio da aula ha varios WAVs da mesma sessao.
    Apagar so' o ultimo deixaria audio da sala no disco depois de o professor ter
    mandado apagar — exatamente o contrario do que ele pediu.
    """
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    primeiro = tmp_path / f"sessao-{sessao_id}-1.wav"
    segundo = tmp_path / f"sessao-{sessao_id}-2.wav"
    primeiro.write_bytes(b"primeiro trecho")
    segundo.write_bytes(b"segundo trecho")
    monkeypatch.setattr("cupcam.web.api.AUDIO_DIR", str(tmp_path))

    resposta = cliente.delete(f"/sessoes/{sessao_id}/audio", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json() == {"apagados": 2}
    assert not primeiro.exists()
    assert not segundo.exists()


def test_excluir_audio_preserva_a_transcricao(cliente, monkeypatch, tmp_path):
    """Excluir o AUDIO nunca apaga o TEXTO.

    Sao coisas diferentes pro professor: o audio e' insumo de conferencia, a
    transcricao e' o registro da aula dele. A rota mexe so' em disco, nunca na
    tabela transcricoes.
    """
    from cupcam.persistencia import banco

    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    banco.gravar_transcricao(sessao_id, "aula sobre mitose", "parakeet", 42, [])
    (tmp_path / f"sessao-{sessao_id}-1.wav").write_bytes(b"audio")
    monkeypatch.setattr("cupcam.web.api.AUDIO_DIR", str(tmp_path))

    cliente.delete(f"/sessoes/{sessao_id}/audio", headers=HEADERS)

    resposta = cliente.get(f"/sessoes/{sessao_id}/transcricao", headers=HEADERS)
    assert resposta.status_code == 200
    assert resposta.json()["texto"] == "aula sobre mitose"


def test_excluir_audio_inexistente_devolve_404(cliente, monkeypatch, tmp_path):
    """Sem audio nao ha o que excluir. 404 em vez de 200 pra tela nao dizer
    "excluido" sobre algo que nunca esteve la'."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    monkeypatch.setattr("cupcam.web.api.AUDIO_DIR", str(tmp_path))

    resposta = cliente.delete(f"/sessoes/{sessao_id}/audio", headers=HEADERS)

    assert resposta.status_code == 404


def test_excluir_audio_sem_chave_e_recusado(cliente, monkeypatch, tmp_path):
    """Rota destrutiva: sem a chave nao passa. A dependency global do app cobre,
    e este teste trava a garantia contra uma mudanca futura nela."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    wav = tmp_path / f"sessao-{sessao_id}-1.wav"
    wav.write_bytes(b"audio")
    monkeypatch.setattr("cupcam.web.api.AUDIO_DIR", str(tmp_path))

    resposta = cliente.delete(f"/sessoes/{sessao_id}/audio")

    assert resposta.status_code == 401
    assert wav.exists(), "o audio nao pode sumir numa requisicao recusada"


# --- Cup AI ------------------------------------------------------------------


def test_listar_conversas_comeca_vazio(cliente):
    resposta = cliente.get("/ia/conversas", headers=HEADERS)
    assert resposta.status_code == 200
    assert resposta.json() == []


def test_criar_conversa_devolve_id_e_titulo(cliente):
    resposta = cliente.post(
        "/ia/conversas",
        json={"primeira_pergunta": "resuma a aula de hoje"},
        headers=HEADERS,
    )
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["id"] > 0
    assert corpo["titulo"] == "resuma a aula de hoje"


def test_buscar_conversa_inexistente_da_404(cliente):
    resposta = cliente.get("/ia/conversas/9999", headers=HEADERS)
    assert resposta.status_code == 404


def test_apagar_conversa(cliente):
    criada = cliente.post(
        "/ia/conversas", json={"primeira_pergunta": "oi"}, headers=HEADERS
    ).json()
    assert (
        cliente.delete(f"/ia/conversas/{criada['id']}", headers=HEADERS).status_code
        == 200
    )
    assert (
        cliente.get(f"/ia/conversas/{criada['id']}", headers=HEADERS).status_code
        == 404
    )


def test_perguntar_sem_chave_da_503(cliente, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    criada = cliente.post(
        "/ia/conversas", json={"primeira_pergunta": "oi"}, headers=HEADERS
    ).json()

    resposta = cliente.post(
        f"/ia/conversas/{criada['id']}/perguntar",
        data={"pergunta": "e aí?"},
        headers=HEADERS,
    )
    assert resposta.status_code == 503


def test_perguntar_grava_pergunta_e_resposta(cliente, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    monkeypatch.setattr(
        "cupcam.web.api.chat_ia.responder_na_conversa",
        lambda **kwargs: {"resposta": "claro que sim", "modelo": "gemini-3.5-flash-lite"},
    )
    criada = cliente.post(
        "/ia/conversas", json={"primeira_pergunta": "oi"}, headers=HEADERS
    ).json()

    resposta = cliente.post(
        f"/ia/conversas/{criada['id']}/perguntar",
        data={"pergunta": "tudo bem?"},
        headers=HEADERS,
    )
    assert resposta.status_code == 200
    assert resposta.json()["resposta"] == "claro que sim"

    conversa = cliente.get(
        f"/ia/conversas/{criada['id']}", headers=HEADERS
    ).json()
    assert [m["papel"] for m in conversa["mensagens"]] == ["professor", "assistente"]
    assert conversa["mensagens"][0]["texto"] == "tudo bem?"


def test_perguntar_em_conversa_inexistente_da_404(cliente, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    resposta = cliente.post(
        "/ia/conversas/9999/perguntar",
        data={"pergunta": "oi"},
        headers=HEADERS,
    )
    assert resposta.status_code == 404


# --- anexos que sobrevivem ate' a confirmacao --------------------------------


def _preparar_chat(monkeypatch, recebidos, acoes=None):
    """Duble que registra os arquivos que chegaram em cada chamada."""
    from cupcam.ia import anexos_pendentes

    anexos_pendentes.esquecer_tudo()
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    monkeypatch.setattr(
        "cupcam.web.api.chat_ia.responder_na_conversa",
        lambda **kwargs: (
            recebidos.append(kwargs.get("arquivos") or []),
            {"resposta": "ok", "modelo": "m", "acoes": acoes or []},
        )[1],
    )


def test_anexo_da_mensagem_anterior_chega_na_confirmacao(cliente, monkeypatch):
    """O bug de 04/08/2026, de ponta a ponta.

    O professor anexa a foto pedindo o cadastro, o assistente pede confirmacao,
    ele responde "ok" SEM anexar de novo — e a ferramenta precisa continuar
    enxergando a foto. Antes disso, ela recusava dizendo que os arquivos "nao
    estao anexados nesta mensagem".
    """
    recebidos = []
    _preparar_chat(monkeypatch, recebidos)
    criada = cliente.post(
        "/ia/conversas", json={"primeira_pergunta": "oi"}, headers=HEADERS
    ).json()

    cliente.post(
        f"/ia/conversas/{criada['id']}/perguntar",
        data={"pergunta": "cadastre a Maria"},
        files=[("anexos", ("maria.jpg", b"bytes-da-foto", "image/jpeg"))],
        headers=HEADERS,
    )
    cliente.post(
        f"/ia/conversas/{criada['id']}/perguntar",
        data={"pergunta": "ok"},
        headers=HEADERS,
    )

    assert [a["nome"] for a in recebidos[0]] == ["maria.jpg"]
    assert [a["nome"] for a in recebidos[1]] == ["maria.jpg"], (
        "a foto anexada na proposta nao chegou na confirmacao"
    )


def test_anexo_sai_da_memoria_depois_de_gravar(cliente, monkeypatch):
    """Depois que a ferramenta grava, a foto e' descartada.

    Sem isso, um "cadastre o Joao" logo depois reaproveitaria a foto da Maria —
    gravando a imagem de um aluno no cadastro de outro.
    """
    recebidos = []
    _preparar_chat(
        monkeypatch,
        recebidos,
        acoes=[{"ferramenta": "cadastrar_alunos", "resultado": {"ok": True}}],
    )
    criada = cliente.post(
        "/ia/conversas", json={"primeira_pergunta": "oi"}, headers=HEADERS
    ).json()

    cliente.post(
        f"/ia/conversas/{criada['id']}/perguntar",
        data={"pergunta": "cadastre a Maria"},
        files=[("anexos", ("maria.jpg", b"bytes", "image/jpeg"))],
        headers=HEADERS,
    )
    cliente.post(
        f"/ia/conversas/{criada['id']}/perguntar",
        data={"pergunta": "agora cadastre o Joao"},
        headers=HEADERS,
    )

    assert recebidos[1] == [], "a foto da Maria vazou para o cadastro seguinte"


def test_leitura_bem_sucedida_nao_descarta_o_anexo(cliente, monkeypatch):
    """Consultar o banco no meio do caminho nao pode custar a foto.

    Bug encontrado testando contra a API real em 04/08/2026, DEPOIS do primeiro
    fix: antes de propor o cadastro, o modelo chama buscar_aluno pra checar RA
    duplicado. Aquele ok=true disparava a limpeza dos pendentes, e a foto sumia
    antes de o professor confirmar — com o sintoma identico ao bug original.

    So' escrita descarta. Leitura, nunca.
    """
    recebidos = []
    _preparar_chat(
        monkeypatch,
        recebidos,
        acoes=[{"ferramenta": "buscar_aluno", "resultado": {"ok": True}}],
    )
    criada = cliente.post(
        "/ia/conversas", json={"primeira_pergunta": "oi"}, headers=HEADERS
    ).json()

    cliente.post(
        f"/ia/conversas/{criada['id']}/perguntar",
        data={"pergunta": "cadastre a Maria"},
        files=[("anexos", ("maria.jpg", b"bytes", "image/jpeg"))],
        headers=HEADERS,
    )
    cliente.post(
        f"/ia/conversas/{criada['id']}/perguntar",
        data={"pergunta": "ok"},
        headers=HEADERS,
    )

    assert [a["nome"] for a in recebidos[1]] == ["maria.jpg"], (
        "uma leitura bem-sucedida descartou a foto antes da confirmacao"
    )


def test_anexo_novo_substitui_o_pendente(cliente, monkeypatch):
    """Mandar outra foto troca a que estava guardada."""
    recebidos = []
    _preparar_chat(monkeypatch, recebidos)
    criada = cliente.post(
        "/ia/conversas", json={"primeira_pergunta": "oi"}, headers=HEADERS
    ).json()

    cliente.post(
        f"/ia/conversas/{criada['id']}/perguntar",
        data={"pergunta": "cadastre a Maria"},
        files=[("anexos", ("maria.jpg", b"a", "image/jpeg"))],
        headers=HEADERS,
    )
    cliente.post(
        f"/ia/conversas/{criada['id']}/perguntar",
        data={"pergunta": "na verdade cadastre o Joao"},
        files=[("anexos", ("joao.jpg", b"b", "image/jpeg"))],
        headers=HEADERS,
    )

    assert [a["nome"] for a in recebidos[1]] == ["joao.jpg"]


def test_config_traz_modelo_ativo_e_lista(cliente):
    resposta = cliente.get("/ia/config", headers=HEADERS)
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["modelo"] == "gemini-3.5-flash-lite"
    assert any(m["id"] == "gemini-3.5-flash" for m in corpo["modelos"])
    assert "chave_configurada" in corpo


def test_trocar_modelo(cliente, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "cupcam.ia.preferencias.CAMINHO", str(tmp_path / "ia_config.json")
    )
    resposta = cliente.put(
        "/ia/config", json={"modelo": "gemini-3.5-flash"}, headers=HEADERS
    )
    assert resposta.status_code == 200
    assert cliente.get("/ia/config", headers=HEADERS).json()["modelo"] == (
        "gemini-3.5-flash"
    )


def test_modelo_desconhecido_da_400(cliente):
    resposta = cliente.put(
        "/ia/config", json={"modelo": "modelo-inventado"}, headers=HEADERS
    )
    assert resposta.status_code == 400


def test_rotas_de_ia_exigem_chave(cliente):
    """Sem o header de API key, as rotas do assistente nao respondem."""
    assert cliente.get("/ia/conversas").status_code in (401, 403)


# --- modo Lousa ---------------------------------------------------------------


def _camera_no_modo(monkeypatch, modo, rodando=True):
    """Simula o estado ao vivo da captura, que e' de onde a rota le o modo."""
    estado = {"rodando": rodando}
    if rodando:
        estado["modo"] = modo
    monkeypatch.setattr(api.camera_control, "ler_estado", lambda: estado)


def test_capturar_lousa_no_modo_lousa_registra_o_pedido(cliente, monkeypatch):
    """202 e nao 200: a foto ainda nao existe quando a rota responde."""
    _camera_no_modo(monkeypatch, modos.LOUSA)
    pedidos = []
    monkeypatch.setattr(
        api.comando_lousa, "pedir_captura", lambda: pedidos.append(1) or "pedido-1"
    )

    resposta = cliente.post("/camera/lousa/capturar", headers=HEADERS)

    assert resposta.status_code == 202
    assert resposta.json()["pedido"] == "pedido-1"
    assert len(pedidos) == 1


def test_capturar_lousa_fora_do_modo_da_409(cliente, monkeypatch):
    """Guardar frame e' excecao autorizada SO' no modo Lousa (ver CLAUDE.md).

    Recusa explicita em vez de aceitar em silencio: um pedido aceito que nunca
    vira foto deixaria o professor esperando por uma imagem que nao vem.
    """
    _camera_no_modo(monkeypatch, modos.AULA)
    monkeypatch.setattr(
        api.comando_lousa,
        "pedir_captura",
        lambda: pytest.fail("nao podia ter pedido captura fora do modo Lousa"),
    )

    resposta = cliente.post("/camera/lousa/capturar", headers=HEADERS)

    assert resposta.status_code == 409
    assert "lousa" in resposta.json()["detail"].lower()


def test_capturar_lousa_com_camera_parada_da_409(cliente, monkeypatch):
    """Sem camera nao ha quem atenda: o pedido ficaria pendurado ate' o proximo
    Ligar, e ai' viraria uma foto que ninguem esperava mais."""
    _camera_no_modo(monkeypatch, modos.LOUSA, rodando=False)
    monkeypatch.setattr(
        api.comando_lousa,
        "pedir_captura",
        lambda: pytest.fail("nao podia ter pedido captura com a camera parada"),
    )

    resposta = cliente.post("/camera/lousa/capturar", headers=HEADERS)

    assert resposta.status_code == 409


def test_lousas_da_sessao_responde_antes_de_o_gemini_terminar(cliente, monkeypatch):
    """O corpo da resposta e' montado ANTES da leitura, nao depois dela.

    Bug visto no uso real em 04/08/2026: a leitura rodava dentro do GET, e com
    quatro quadros pendentes a requisicao segurava por dezenas de segundos — o
    botao "Capturar" ficava preso, as fotos nao apareciam no painel, e o Cup AI
    ficava lento disputando as mesmas threads da API.

    A prova: a tarefa de fundo marca a lousa como pronta, e mesmo assim a
    RESPOSTA diz 'lendo'. Se a leitura acontecesse dentro da rota, o corpo ja
    teria vindo com o texto.

    (O TestClient roda as background tasks antes de devolver o controle ao
    teste, entao nao da' pra provar isso pela ordem de execucao — mas o
    conteudo do corpo distingue os dois desenhos.)
    """
    from cupcam.persistencia import banco as banco_real

    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    lousa_id = banco_real.registrar_lousa(sessao_id, b"jpeg")
    monkeypatch.setattr(
        api.lousa_ia,
        "ler_lousas_pendentes",
        lambda sessao: banco_real.concluir_lousa(lousa_id, "texto lido", "modelo-x"),
    )

    resposta = cliente.get(f"/sessoes/{sessao_id}/lousas", headers=HEADERS)

    assert resposta.status_code == 200
    # O corpo foi montado antes da leitura: ainda diz "lendo", sem texto.
    assert resposta.json()["lousas"][0]["estado"] == banco_real.ESTADO_LOUSA_LENDO
    assert resposta.json()["lousas"][0]["texto"] is None
    # E a leitura aconteceu de verdade, depois — o proximo GET traz o texto.
    assert banco_real.buscar_lousa(lousa_id)["texto"] == "texto lido"


def test_lousas_da_sessao_agenda_a_leitura_do_que_falta(cliente, monkeypatch):
    """A leitura acontece, so' que depois da resposta."""
    from cupcam.persistencia import banco as banco_real

    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    banco_real.registrar_lousa(sessao_id, b"jpeg")
    agendadas = []
    monkeypatch.setattr(
        api.lousa_ia, "ler_lousas_pendentes", lambda sessao: agendadas.append(sessao)
    )

    cliente.get(f"/sessoes/{sessao_id}/lousas", headers=HEADERS)

    assert agendadas == [sessao_id]


def test_lousas_ja_lidas_nao_agendam_nada(cliente, monkeypatch):
    """Sem pendencia nao ha por que acordar o Gemini: abrir o relatorio de uma
    aula antiga nao pode custar chamada de modelo."""
    from cupcam.persistencia import banco as banco_real

    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    lousa_id = banco_real.registrar_lousa(sessao_id, b"jpeg")
    banco_real.concluir_lousa(lousa_id, "ja lida", "modelo-x")
    monkeypatch.setattr(
        api.lousa_ia,
        "ler_lousas_pendentes",
        lambda sessao: pytest.fail("agendou leitura sem lousa pendente"),
    )

    resposta = cliente.get(f"/sessoes/{sessao_id}/lousas", headers=HEADERS)

    assert resposta.status_code == 200


def test_lousas_da_sessao_sem_nenhuma_devolve_lista_vazia(cliente):
    """Nunca 404: "esta aula nao teve quadro guardado" e' uma resposta valida."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.get(f"/sessoes/{sessao_id}/lousas", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json() == {"lousas": []}


def test_lousas_da_sessao_nao_devolve_a_imagem(cliente, monkeypatch):
    """Cada JPEG vem pela rota propria: uma aula com varias capturas devolveria
    megabytes de base64 num JSON que a tela nem usaria assim."""
    from cupcam.persistencia import banco as banco_real

    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    lousa_id = banco_real.registrar_lousa(sessao_id, b"jpeg")
    banco_real.concluir_lousa(lousa_id, "texto do quadro", "modelo-x")

    resposta = cliente.get(f"/sessoes/{sessao_id}/lousas", headers=HEADERS)

    lousas = resposta.json()["lousas"]
    assert len(lousas) == 1
    assert "imagem" not in lousas[0]
    assert lousas[0]["texto"] == "texto do quadro"


def test_imagem_da_lousa_devolve_o_jpeg(cliente):
    from cupcam.persistencia import banco as banco_real

    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    lousa_id = banco_real.registrar_lousa(sessao_id, b"\xff\xd8jpeg-do-quadro")

    resposta = cliente.get(
        f"/sessoes/{sessao_id}/lousas/{lousa_id}/imagem", headers=HEADERS
    )

    assert resposta.status_code == 200
    assert resposta.headers["content-type"] == "image/jpeg"
    assert resposta.content == b"\xff\xd8jpeg-do-quadro"


def test_imagem_de_lousa_de_outra_sessao_da_404(cliente):
    """A conferencia da sessao nao e' redundante: sem ela, a rota viraria um
    jeito de varrer TODAS as imagens do banco por id sequencial, sem passar
    pela aula."""
    from cupcam.persistencia import banco as banco_real

    turma_id = _criar_turma()
    minha = _criar_sessao(turma_id)
    outra = _criar_sessao(turma_id)
    lousa_da_outra = banco_real.registrar_lousa(outra, b"jpeg")

    resposta = cliente.get(
        f"/sessoes/{minha}/lousas/{lousa_da_outra}/imagem", headers=HEADERS
    )

    assert resposta.status_code == 404


def test_imagem_de_lousa_inexistente_da_404(cliente):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.get(
        f"/sessoes/{sessao_id}/lousas/9999/imagem", headers=HEADERS
    )

    assert resposta.status_code == 404


def test_rotas_da_lousa_exigem_a_chave(cliente):
    """A imagem do quadro e' conteudo do professor: nao pode ficar aberta na
    internet publica pelo tunel."""
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    assert cliente.post("/camera/lousa/capturar").status_code == 401
    assert cliente.get(f"/sessoes/{sessao_id}/lousas").status_code == 401
    assert cliente.get(f"/sessoes/{sessao_id}/lousas/1/imagem").status_code == 401


# --- conteudo da aula (feature C) --------------------------------------------


def _sessao_com_conteudo(topicos=None, resumo="resumo da aula", ate_onde="anafase"):
    turma_id = _criar_turma()
    with banco.get_connection() as conn:
        sessao_id = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em) "
            "VALUES (?, datetime('now', 'localtime'))",
            (turma_id,),
        ).lastrowid
    banco.registrar_conteudo(
        sessao_id,
        topicos if topicos is not None else ["mitose"],
        resumo,
        ate_onde,
        banco.FONTE_TRANSCRICAO,
        "gemini-2.5-flash",
    )
    return sessao_id


def test_get_conteudo_devolve_o_registro(cliente):
    sessao_id = _sessao_com_conteudo()

    resposta = cliente.get(f"/sessoes/{sessao_id}/conteudo", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["topicos"] == ["mitose"]
    assert corpo["resumo"] == "resumo da aula"
    assert corpo["ate_onde"] == "anafase"
    assert corpo["fonte"] == "transcricao"
    assert corpo["editado_em"] is None


def test_get_conteudo_404_sem_registro(cliente):
    turma_id = _criar_turma()
    with banco.get_connection() as conn:
        sessao_id = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em) "
            "VALUES (?, datetime('now', 'localtime'))",
            (turma_id,),
        ).lastrowid

    resposta = cliente.get(f"/sessoes/{sessao_id}/conteudo", headers=HEADERS)

    assert resposta.status_code == 404


def test_put_conteudo_grava_a_correcao(cliente):
    sessao_id = _sessao_com_conteudo()

    resposta = cliente.put(
        f"/sessoes/{sessao_id}/conteudo",
        headers=HEADERS,
        json={
            "topicos": ["mitose", "meiose"],
            "resumo": "corrigido pelo professor",
            "ate_onde": "telofase",
        },
    )

    assert resposta.status_code == 200
    guardado = banco.buscar_conteudo_da_sessao(sessao_id)
    assert guardado["resumo"] == "corrigido pelo professor"
    assert guardado["topicos"] == ["mitose", "meiose"]
    assert guardado["editado_em"] is not None


def test_put_conteudo_404_sem_registro(cliente):
    resposta = cliente.put(
        "/sessoes/9999/conteudo",
        headers=HEADERS,
        json={"topicos": [], "resumo": "x", "ate_onde": ""},
    )

    assert resposta.status_code == 404


def test_put_conteudo_rejeita_topicos_que_nao_sao_lista(cliente):
    sessao_id = _sessao_com_conteudo()

    resposta = cliente.put(
        f"/sessoes/{sessao_id}/conteudo",
        headers=HEADERS,
        json={"topicos": "mitose", "resumo": "x", "ate_onde": ""},
    )

    assert resposta.status_code == 422


def test_put_conteudo_rejeita_texto_absurdamente_longo(cliente):
    sessao_id = _sessao_com_conteudo()

    resposta = cliente.put(
        f"/sessoes/{sessao_id}/conteudo",
        headers=HEADERS,
        json={"topicos": [], "resumo": "a" * 50_000, "ate_onde": ""},
    )

    assert resposta.status_code == 422


def test_put_conteudo_rejeita_lista_de_topicos_gigante(cliente):
    sessao_id = _sessao_com_conteudo()

    resposta = cliente.put(
        f"/sessoes/{sessao_id}/conteudo",
        headers=HEADERS,
        json={"topicos": [f"t{n}" for n in range(200)], "resumo": "x", "ate_onde": ""},
    )

    assert resposta.status_code == 422


def test_conteudo_exige_chave_de_api(cliente):
    sessao_id = _sessao_com_conteudo()

    assert cliente.get(f"/sessoes/{sessao_id}/conteudo").status_code == 401


# --- POST /sessoes/{id}/conteudo/gerar: botao "Gerar resumo" (29/09/2026) ----


def _sessao_sem_conteudo():
    turma_id = _criar_turma()
    with banco.get_connection() as conn:
        return conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em) "
            "VALUES (?, datetime('now', 'localtime'))",
            (turma_id,),
        ).lastrowid


def _gerar_que_devolve(monkeypatch, gerar):
    """Troca o gerador real (Gemini) e finge que a aula tem transcricao."""
    import cupcam.ia.registro_aula as registro_aula

    monkeypatch.setattr(registro_aula, "gerar_conteudo", gerar)
    monkeypatch.setattr(registro_aula, "_transcricao_pronta", lambda s: "falei de mitose")


def test_gerar_conteudo_preenche_o_registro_vazio(cliente, monkeypatch):
    sessao_id = _sessao_sem_conteudo()
    banco.registrar_conteudo(sessao_id, [], "", "", banco.FONTE_NENHUMA)
    _gerar_que_devolve(
        monkeypatch,
        lambda **k: {"topicos": ["mitose"], "resumo": "r", "ate_onde": "a", "modelo": "m"},
    )

    resposta = cliente.post(f"/sessoes/{sessao_id}/conteudo/gerar", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json()["topicos"] == ["mitose"]
    assert resposta.json()["fonte"] == banco.FONTE_TRANSCRICAO


def test_gerar_conteudo_503_quando_a_ia_segue_fora(cliente, monkeypatch):
    from cupcam.ia.conteudo import ErroDeConteudo

    sessao_id = _sessao_sem_conteudo()

    def gerar_que_falha(**k):
        raise ErroDeConteudo("Nao foi possivel registrar o conteudo da aula agora.")

    _gerar_que_devolve(monkeypatch, gerar_que_falha)

    resposta = cliente.post(f"/sessoes/{sessao_id}/conteudo/gerar", headers=HEADERS)

    assert resposta.status_code == 503


def test_gerar_conteudo_409_sem_transcricao_nem_quadro(cliente):
    sessao_id = _sessao_sem_conteudo()

    resposta = cliente.post(f"/sessoes/{sessao_id}/conteudo/gerar", headers=HEADERS)

    assert resposta.status_code == 409


def test_gerar_conteudo_nunca_sobrescreve_a_edicao_do_professor(cliente, monkeypatch):
    sessao_id = _sessao_com_conteudo()
    banco.editar_conteudo(sessao_id, ["minha versao"], "do professor", "")
    _gerar_que_devolve(
        monkeypatch,
        lambda **k: {"topicos": ["IA"], "resumo": "IA", "ate_onde": "", "modelo": "m"},
    )

    resposta = cliente.post(f"/sessoes/{sessao_id}/conteudo/gerar", headers=HEADERS)

    assert resposta.status_code == 409
    assert banco.buscar_conteudo_da_sessao(sessao_id)["topicos"] == ["minha versao"]


def test_gerar_conteudo_404_sessao_inexistente(cliente):
    assert cliente.post("/sessoes/9999/conteudo/gerar", headers=HEADERS).status_code == 404


def test_gerar_conteudo_exige_chave_de_api(cliente):
    sessao_id = _sessao_sem_conteudo()

    assert cliente.post(f"/sessoes/{sessao_id}/conteudo/gerar").status_code == 401


# --- GET /turmas/{id}/continuidade (feature D) -------------------------------
#
# A garantia que estes testes protegem: FALHA DE IA NUNCA VIRA ERRO DA ROTA. Os
# registros crus sao o dado real da tela; o paragrafo e' conveniencia. Se o
# Gemini cair, o professor ainda ve onde parou.

def _conteudo_da_sessao(sessao_id, ate_onde="Parou na anáfase.", fonte="transcricao"):
    return banco.registrar_conteudo(
        sessao_id,
        topicos=["mitose"],
        resumo="Explicou as fases.",
        ate_onde=ate_onde,
        fonte=fonte,
        modelo="gemini-teste",
    )


@pytest.fixture
def ia_falsa(monkeypatch):
    """Substitui a costura da IA por um duble controlavel."""
    def instalar(paragrafo=None, erro=None):
        def gerar(conteudos, turma=None, materia=None, enviar=None):
            if erro is not None:
                raise api.ia_continuidade.ErroDeContinuidade(erro)
            return {"paragrafo": paragrafo, "modelo": "gemini-teste",
                    "aulas_consideradas": len(conteudos)}
        monkeypatch.setattr(api.ia_continuidade, "gerar_continuidade", gerar)
    return instalar


def test_continuidade_de_turma_inexistente_da_404(cliente):
    resposta = cliente.get("/turmas/9999/continuidade", headers=HEADERS)

    assert resposta.status_code == 404


def test_continuidade_junta_o_paragrafo_da_ia(cliente, ia_falsa):
    ia_falsa(paragrafo="Você parou na anáfase.")
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _conteudo_da_sessao(sessao_id)

    resposta = cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["paragrafo"] == "Você parou na anáfase."
    assert corpo["modelo"] == "gemini-teste"
    assert corpo["erro_ia"] is None
    assert corpo["ultima_aula"]["ate_onde"] == "Parou na anáfase."


def test_continuidade_com_ia_falhando_ainda_devolve_200_e_os_dados(cliente, ia_falsa):
    """O caso que importa: Gemini fora do ar nao pode esconder o historico."""
    ia_falsa(erro="falha ao resumir onde a turma parou: sem rede")
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _conteudo_da_sessao(sessao_id, ate_onde="ponto real gravado no banco")

    resposta = cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["paragrafo"] is None
    assert "sem rede" in corpo["erro_ia"]
    assert corpo["ultima_aula"]["ate_onde"] == "ponto real gravado no banco"
    assert corpo["total"] == 1


def test_continuidade_de_turma_sem_historico_devolve_200_com_erro_ia(cliente, ia_falsa):
    """Turma nova e' caso ESPERADO, nao erro: a trava da IA dispara e a tela
    mostra "nenhuma aula registrada"."""
    ia_falsa(erro="esta turma ainda não tem aula com conteúdo registrado")
    turma_id = _criar_turma()

    resposta = cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["aulas"] == []
    assert corpo["ultima_aula"] is None
    assert corpo["paragrafo"] is None
    assert corpo["erro_ia"]


def test_continuidade_exige_chave_de_api(cliente):
    turma_id = _criar_turma()

    resposta = cliente.get(f"/turmas/{turma_id}/continuidade")

    assert resposta.status_code == 401


# --- Cache do paragrafo de continuidade --------------------------------------
#
# A rota foi MEDIDA em 1625 ms, dos quais 9,4 ms sao banco: o Gemini era 99,4%
# do tempo, pago a cada abertura da tela. Estes testes contam CHAMADAS ao
# modelo, e nao tempo. Cronometro em teste da flaky; a pergunta real e' "o
# modelo foi chamado de novo?", e a contagem responde isso sem ambiguidade.


@pytest.fixture
def ia_contada(monkeypatch):
    """Duble que conta quantas vezes o modelo foi chamado de verdade."""
    chamadas = {"n": 0}

    def instalar(paragrafo="Você parou na anáfase.", modelo="gemini-teste"):
        def gerar(conteudos, turma=None, materia=None, enviar=None):
            chamadas["n"] += 1
            return {"paragrafo": paragrafo, "modelo": modelo,
                    "aulas_consideradas": len(conteudos)}
        monkeypatch.setattr(api.ia_continuidade, "gerar_continuidade", gerar)
        return chamadas

    return instalar


def test_continuidade_so_chama_o_modelo_uma_vez_para_o_mesmo_material(
    cliente, ia_contada
):
    """O ganho da otimizacao: a segunda visita nao paga a chamada de 1,6 s."""
    chamadas = ia_contada()
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)
    _conteudo_da_sessao(sessao_id)

    primeira = cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)
    segunda = cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)
    terceira = cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)

    assert chamadas["n"] == 1, "o modelo foi chamado de novo com o mesmo material"
    # O cache serve o MESMO texto, e nao um vazio: servir None rapido seria
    # pior que servir o paragrafo devagar.
    for resposta in (primeira, segunda, terceira):
        assert resposta.status_code == 200
        assert resposta.json()["paragrafo"] == "Você parou na anáfase."
        assert resposta.json()["modelo"] == "gemini-teste"


def test_continuidade_regera_quando_entra_aula_nova(cliente, ia_contada):
    """A invalidacao por conteudo: material novo tem que render texto novo.

    E' o teste que separa este cache de um cache por tempo — com TTL, a aula
    nova ficaria invisivel ate' o relogio virar.
    """
    chamadas = ia_contada()
    turma_id = _criar_turma()
    primeira_sessao = _criar_sessao(turma_id)
    _conteudo_da_sessao(primeira_sessao)

    cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)
    assert chamadas["n"] == 1

    segunda_sessao = _criar_sessao(turma_id)
    _conteudo_da_sessao(segunda_sessao, ate_onde="Agora parou na telófase.")

    resposta = cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)

    assert chamadas["n"] == 2, "aula nova nao invalidou o cache"
    assert resposta.status_code == 200
    assert resposta.json()["ultima_aula"]["ate_onde"] == "Agora parou na telófase."


def test_continuidade_nao_guarda_o_cache_de_uma_turma_para_outra(
    cliente, ia_contada
):
    """Cache por turma. Vazar o paragrafo de uma turma pra outra mostraria ao
    professor o conteudo da turma errada — pior que a lentidao que o cache
    resolve."""
    chamadas = ia_contada()
    turma_a = _criar_turma(nome="8A")
    turma_b = _criar_turma(nome="9B")
    _conteudo_da_sessao(_criar_sessao(turma_a))
    _conteudo_da_sessao(_criar_sessao(turma_b))

    cliente.get(f"/turmas/{turma_a}/continuidade", headers=HEADERS)
    cliente.get(f"/turmas/{turma_b}/continuidade", headers=HEADERS)

    assert chamadas["n"] == 2, "a turma B reusou o cache da turma A"


def test_continuidade_nao_guarda_cache_quando_a_ia_falha(cliente, ia_falsa):
    """Erro nao vira cache: uma queda de rede de um minuto nao pode congelar a
    tela em 'sem paragrafo' ate' o professor registrar uma aula nova."""
    ia_falsa(erro="falha ao resumir onde a turma parou: sem rede")
    turma_id = _criar_turma()
    _conteudo_da_sessao(_criar_sessao(turma_id))

    primeira = cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)
    assert primeira.json()["paragrafo"] is None

    # A rede volta.
    ia_falsa(paragrafo="Você parou na anáfase.")
    segunda = cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)

    assert segunda.json()["paragrafo"] == "Você parou na anáfase."
    assert segunda.json()["erro_ia"] is None


def test_continuidade_regera_quando_o_professor_troca_de_modelo(
    cliente, ia_contada, monkeypatch
):
    """Modelo diferente le o mesmo material e escreve outro paragrafo — e a tela
    mostra qual modelo escreveu. Servir o texto do modelo antigo mentiria."""
    chamadas = ia_contada()
    turma_id = _criar_turma()
    _conteudo_da_sessao(_criar_sessao(turma_id))

    monkeypatch.setattr(api.ia_preferencias, "ler_modelo", lambda: "modelo-antigo")
    cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)
    assert chamadas["n"] == 1

    monkeypatch.setattr(api.ia_preferencias, "ler_modelo", lambda: "modelo-novo")
    cliente.get(f"/turmas/{turma_id}/continuidade", headers=HEADERS)

    assert chamadas["n"] == 2, "trocar de modelo nao invalidou o cache"


# --- GET /sessoes/{id}/diario (feature I) ------------------------------------

def test_diario_de_sessao_inexistente_da_404(cliente):
    resposta = cliente.get("/sessoes/9999/diario", headers=HEADERS)

    assert resposta.status_code == 404


def test_diario_traz_texto_pronto_e_dados(cliente):
    turma_id = _criar_turma()
    _criar_aluno("202601", "Ana", turma_id)
    _criar_aluno("202602", "Bruno", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "202601", presente=1)
    _marcar_chamada(sessao_id, "202602", presente=0)
    _conteudo_da_sessao(sessao_id)

    resposta = cliente.get(f"/sessoes/{sessao_id}/diario", headers=HEADERS)

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["chamada"]["presentes"] == 1
    assert [a["nome"] for a in corpo["chamada"]["nomes_ausentes"]] == ["Bruno"]
    assert "Ausentes: Bruno." in corpo["texto"]


def test_diario_de_aula_sem_conteudo_da_200(cliente):
    """Aula sem registro NAO e' 404: a presenca sozinha ja vale o diario."""
    turma_id = _criar_turma()
    _criar_aluno("202601", "Ana", turma_id)
    sessao_id = _criar_sessao(turma_id)
    _marcar_chamada(sessao_id, "202601", presente=1)

    resposta = cliente.get(f"/sessoes/{sessao_id}/diario", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json()["conteudo"] is None


def test_diario_exige_chave_de_api(cliente):
    turma_id = _criar_turma()
    sessao_id = _criar_sessao(turma_id)

    resposta = cliente.get(f"/sessoes/{sessao_id}/diario")

    assert resposta.status_code == 401


# ---------------------------------------------------------------- exportacao

MATERIAL_DE_EXEMPLO = "# Revisão\n- fotossíntese\n- composição química"


def test_exportar_exige_chave(cliente):
    resposta = cliente.post(
        "/ia/exportar",
        json={"texto": MATERIAL_DE_EXEMPLO, "formato": "pdf"},
        headers={"X-API-Key": "chave-errada"},
    )
    assert resposta.status_code == 401


def test_exportar_pdf_devolve_arquivo(cliente):
    resposta = cliente.post(
        "/ia/exportar",
        json={"texto": MATERIAL_DE_EXEMPLO, "formato": "pdf", "titulo": "Biologia"},
        headers=HEADERS,
    )
    assert resposta.status_code == 200
    assert resposta.content.startswith(b"%PDF")
    assert resposta.headers["content-type"] == "application/pdf"
    assert "attachment" in resposta.headers["content-disposition"]


def test_exportar_pptx_devolve_arquivo(cliente):
    resposta = cliente.post(
        "/ia/exportar",
        json={"texto": MATERIAL_DE_EXEMPLO, "formato": "pptx", "titulo": "Biologia"},
        headers=HEADERS,
    )
    assert resposta.status_code == 200
    # .pptx e' um zip: assinatura PK
    assert resposta.content.startswith(b"PK")


def test_exportar_recusa_texto_vazio(cliente):
    resposta = cliente.post(
        "/ia/exportar",
        json={"texto": "   ", "formato": "pdf"},
        headers=HEADERS,
    )
    assert resposta.status_code == 400


def test_exportar_recusa_formato_desconhecido(cliente):
    """Nunca deduzir o formato por heuristica."""
    resposta = cliente.post(
        "/ia/exportar",
        json={"texto": MATERIAL_DE_EXEMPLO, "formato": "docx"},
        headers=HEADERS,
    )
    assert resposta.status_code == 400


def test_exportar_recusa_material_grande_demais(cliente):
    resposta = cliente.post(
        "/ia/exportar",
        json={"texto": "a" * 200_000, "formato": "pdf"},
        headers=HEADERS,
    )
    assert resposta.status_code == 413


def test_exportar_sanitiza_o_nome_do_arquivo(cliente):
    """Titulo vem do cliente e vai pro header — aspas e \\r\\n quebrariam ele.

    Header injection e' bug de seguranca real, nao teorico.
    """
    resposta = cliente.post(
        "/ia/exportar",
        json={
            "texto": MATERIAL_DE_EXEMPLO,
            "formato": "pdf",
            "titulo": 'aula "x"\r\nX-Injetado: sim',
        },
        headers=HEADERS,
    )
    assert resposta.status_code == 200
    disposicao = resposta.headers["content-disposition"]
    assert "\r" not in disposicao and "\n" not in disposicao
    assert "X-Injetado" not in resposta.headers


def test_exportar_sem_titulo_ainda_funciona(cliente):
    resposta = cliente.post(
        "/ia/exportar",
        json={"texto": MATERIAL_DE_EXEMPLO, "formato": "pdf"},
        headers=HEADERS,
    )
    assert resposta.status_code == 200


def test_exportar_pdf_sem_fonte_devolve_erro_de_servidor(cliente, monkeypatch):
    """FonteIndisponivelError e' falha de infraestrutura, nao entrada invalida.

    A rota captura so' `except ValueError` de proposito: se um dia alguem
    "simplificar" pra `except (ValueError, RuntimeError)` (FonteIndisponivelError
    e' subclasse de RuntimeError), uma maquina sem fonte Unicode passaria a
    devolver 400 — o professor leria "material invalido" quando o defeito e' a
    maquina, nao o que ele escreveu. Este teste trava o 500 como comportamento
    correto e quebra se essa captura for alargada.

    O TestClient por padrao RE-LEVANTA excecoes nao tratadas em vez de devolver
    a resposta 500 (confirmado empiricamente) — por isso usa
    raise_server_exceptions=False aqui, so' pra este teste.
    """

    def _levanta_sem_fonte(texto, titulo):
        raise FonteIndisponivelError("nenhuma fonte Unicode encontrada")

    # A rota olha o dict _FORMATOS_DE_EXPORTACAO, nao o nome `gerar_pdf` do
    # modulo (foi capturado por valor na hora que o dict foi montado) — por
    # isso o patch e' na entrada do dict, nao em api.gerar_pdf.
    original = api._FORMATOS_DE_EXPORTACAO["pdf"]
    monkeypatch.setitem(
        api._FORMATOS_DE_EXPORTACAO, "pdf", (_levanta_sem_fonte, original[1], original[2])
    )

    cliente_sem_relevantar = TestClient(api.app, raise_server_exceptions=False, headers=headers_de_admin())
    resposta = cliente_sem_relevantar.post(
        "/ia/exportar",
        json={"texto": MATERIAL_DE_EXEMPLO, "formato": "pdf"},
        headers=HEADERS,
    )
    assert resposta.status_code == 500


# --- Lembretes ---------------------------------------------------------------
#
# A gestao (cupcam/gestao/lembretes.py) ja tem os seus testes em
# tests/test_lembretes.py; aqui o que se prova e' a CAMADA WEB — status code,
# traducao de excecao e, principalmente, a semantica de PATCH parcial.

def _criar_lembrete(texto="Levar as provas impressas", data=None):
    """Cria pela gestao, nao por SQL cru: `criado_em` e' preenchido por ela."""
    return gestao_lembretes.criar(texto, data)


def test_listar_lembretes_vazio(cliente):
    resposta = cliente.get("/lembretes", headers=HEADERS)

    assert resposta.status_code == 200
    assert resposta.json() == []


def test_listar_lembretes_abertos_primeiro(cliente):
    feito_id = _criar_lembrete("Ja fiz este")
    gestao_lembretes.atualizar(feito_id, feito=True)
    aberto_id = _criar_lembrete("Ainda falta este")

    resposta = cliente.get("/lembretes", headers=HEADERS)

    assert resposta.status_code == 200
    lembretes = resposta.json()
    assert [linha["id"] for linha in lembretes] == [aberto_id, feito_id]
    # `feito` sai como bool de verdade, nao como o 0/1 que o SQLite guarda.
    assert lembretes[0]["feito"] is False
    assert lembretes[1]["feito"] is True


def test_criar_lembrete(cliente):
    resposta = cliente.post(
        "/lembretes", json={"texto": "Cobrar o trabalho da 12A"}, headers=HEADERS
    )

    assert resposta.status_code == 201
    lembrete_id = resposta.json()["id"]

    lembretes = cliente.get("/lembretes", headers=HEADERS).json()
    assert len(lembretes) == 1
    assert lembretes[0]["id"] == lembrete_id
    assert lembretes[0]["texto"] == "Cobrar o trabalho da 12A"
    assert lembretes[0]["data"] is None
    assert lembretes[0]["feito"] is False


def test_criar_lembrete_com_data(cliente):
    resposta = cliente.post(
        "/lembretes",
        json={"texto": "Entregar as notas", "data": "2026-08-20"},
        headers=HEADERS,
    )

    assert resposta.status_code == 201
    assert cliente.get("/lembretes", headers=HEADERS).json()[0]["data"] == "2026-08-20"


def test_criar_lembrete_com_texto_vazio_devolve_422(cliente):
    resposta = cliente.post("/lembretes", json={"texto": ""}, headers=HEADERS)
    assert resposta.status_code == 422


def test_criar_lembrete_com_texto_so_de_espaco_devolve_422(cliente):
    """min_length=1 sozinho deixaria "   " passar — o field_validator e' que barra."""
    resposta = cliente.post("/lembretes", json={"texto": "     "}, headers=HEADERS)
    assert resposta.status_code == 422


def test_criar_lembrete_com_data_malformada_devolve_422(cliente):
    """20/08/2026 e' o formato que um humano digita, e nao e' o que o banco
    guarda. Aceitar significaria comparar "20/08/2026" com "2026-08-20" na tela.
    """
    resposta = cliente.post(
        "/lembretes", json={"texto": "Prova", "data": "20/08/2026"}, headers=HEADERS
    )
    assert resposta.status_code == 422


def test_criar_lembrete_com_data_de_um_digito_devolve_422(cliente):
    """O strptime aceita 2026-8-3 calado; o regex e' que pega. Gravado assim, o
    lembrete nunca casaria com o "2026-08-03" de hoje na comparacao por texto.
    """
    resposta = cliente.post(
        "/lembretes", json={"texto": "Prova", "data": "2026-8-3"}, headers=HEADERS
    )
    assert resposta.status_code == 422


def test_criar_lembrete_com_data_inexistente_no_calendario_devolve_422(cliente):
    """Passa pelo regex (4-2-2 digitos) mas 30 de fevereiro nao existe."""
    resposta = cliente.post(
        "/lembretes", json={"texto": "Prova", "data": "2026-02-30"}, headers=HEADERS
    )
    assert resposta.status_code == 422


def test_criar_lembrete_com_data_vazia_vira_sem_prazo(cliente):
    """Campo de data em branco chega como string vazia — e' "sem prazo", nao erro."""
    resposta = cliente.post(
        "/lembretes", json={"texto": "Sem prazo", "data": ""}, headers=HEADERS
    )

    assert resposta.status_code == 201
    assert cliente.get("/lembretes", headers=HEADERS).json()[0]["data"] is None


def test_marcar_lembrete_como_feito(cliente):
    lembrete_id = _criar_lembrete()

    resposta = cliente.patch(
        f"/lembretes/{lembrete_id}", json={"feito": True}, headers=HEADERS
    )

    assert resposta.status_code == 200
    assert cliente.get("/lembretes", headers=HEADERS).json()[0]["feito"] is True


def test_marcar_como_feito_nao_apaga_a_data(cliente):
    """O teste que justifica a sentinela NAO_INFORMADO.

    O corpo do PATCH nao traz `data`, e o Pydantic entrega None por ausencia —
    indistinguivel de um None mandado de proposito. Sem consultar
    `model_fields_set`, a rota passaria data=None pra gestao e APAGARIA o prazo
    do lembrete so' porque o professor marcou a caixinha.
    """
    lembrete_id = _criar_lembrete("Entregar as notas", data="2026-08-20")

    cliente.patch(f"/lembretes/{lembrete_id}", json={"feito": True}, headers=HEADERS)

    lembrete = cliente.get("/lembretes", headers=HEADERS).json()[0]
    assert lembrete["feito"] is True
    assert lembrete["data"] == "2026-08-20"


def test_mandar_data_null_de_proposito_apaga_a_data(cliente):
    """O outro lado da sentinela: quem manda data null quer limpar o prazo.

    Junto com o teste acima, este trava os DOIS comportamentos — sem os dois,
    uma "simplificacao" que ignore model_fields_set passaria em metade da suite.
    """
    lembrete_id = _criar_lembrete("Entregar as notas", data="2026-08-20")

    cliente.patch(f"/lembretes/{lembrete_id}", json={"data": None}, headers=HEADERS)

    assert cliente.get("/lembretes", headers=HEADERS).json()[0]["data"] is None


def test_editar_texto_do_lembrete(cliente):
    lembrete_id = _criar_lembrete("Texto velho")

    resposta = cliente.patch(
        f"/lembretes/{lembrete_id}", json={"texto": "Texto novo"}, headers=HEADERS
    )

    assert resposta.status_code == 200
    assert cliente.get("/lembretes", headers=HEADERS).json()[0]["texto"] == "Texto novo"


def test_editar_lembrete_com_texto_em_branco_devolve_422(cliente):
    lembrete_id = _criar_lembrete()

    resposta = cliente.patch(
        f"/lembretes/{lembrete_id}", json={"texto": "   "}, headers=HEADERS
    )

    assert resposta.status_code == 422


def test_editar_lembrete_inexistente_devolve_404(cliente):
    """404 e nao 422: LembreteInexistenteError e' subclasse de ValueError, entao
    um except ValueError generico antes do especifico quebraria este teste.
    """
    resposta = cliente.patch("/lembretes/999", json={"feito": True}, headers=HEADERS)
    assert resposta.status_code == 404


def test_patch_sem_campo_nenhum_e_no_op(cliente):
    """Corpo vazio nao altera nada e nao e' erro — a gestao trata como no-op."""
    lembrete_id = _criar_lembrete("Intacto", data="2026-08-20")

    resposta = cliente.patch(f"/lembretes/{lembrete_id}", json={}, headers=HEADERS)

    assert resposta.status_code == 200
    lembrete = cliente.get("/lembretes", headers=HEADERS).json()[0]
    assert lembrete["texto"] == "Intacto"
    assert lembrete["data"] == "2026-08-20"
    assert lembrete["feito"] is False


def test_excluir_lembrete(cliente):
    lembrete_id = _criar_lembrete()

    resposta = cliente.delete(f"/lembretes/{lembrete_id}", headers=HEADERS)

    assert resposta.status_code == 200
    assert cliente.get("/lembretes", headers=HEADERS).json() == []


def test_excluir_lembrete_inexistente_devolve_404(cliente):
    resposta = cliente.delete("/lembretes/999", headers=HEADERS)
    assert resposta.status_code == 404


def test_lembretes_exigem_chave_de_api(cliente):
    """A trava global vale pras rotas novas tambem — lembrete e' dado do professor."""
    assert cliente.get("/lembretes").status_code == 401
    assert cliente.post("/lembretes", json={"texto": "x"}).status_code == 401
    assert cliente.patch("/lembretes/1", json={"feito": True}).status_code == 401
    assert cliente.delete("/lembretes/1").status_code == 401


# --- Plano da aula -----------------------------------------------------------

def test_definir_plano_da_aula(cliente):
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)

    resposta = cliente.put(
        f"/admin/aulas/{aula_id}/plano",
        json={"texto": "Comecar pelo experimento"},
        headers=HEADERS,
    )

    assert resposta.status_code == 200
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT plano FROM aulas WHERE id = ?", (aula_id,)).fetchone()
    assert linha["plano"] == "Comecar pelo experimento"


def test_plano_vazio_limpa_o_plano(cliente):
    """Nao ha DELETE de plano: mandar texto vazio e' como a tela apaga."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    cliente.put(f"/admin/aulas/{aula_id}/plano", json={"texto": "Algo"}, headers=HEADERS)

    resposta = cliente.put(
        f"/admin/aulas/{aula_id}/plano", json={"texto": ""}, headers=HEADERS
    )

    assert resposta.status_code == 200
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT plano FROM aulas WHERE id = ?", (aula_id,)).fetchone()
    # String vazia, nunca NULL — ver o comentario da coluna em banco.py.
    assert linha["plano"] == ""


def test_definir_plano_de_aula_inexistente_devolve_404(cliente):
    resposta = cliente.put("/admin/aulas/999/plano", json={"texto": "x"}, headers=HEADERS)
    assert resposta.status_code == 404


def test_plano_grande_demais_devolve_422(cliente):
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)

    resposta = cliente.put(
        f"/admin/aulas/{aula_id}/plano", json={"texto": "x" * 201}, headers=HEADERS
    )

    assert resposta.status_code == 422


# --- Anexo da aula -----------------------------------------------------------

def test_salvar_e_baixar_anexo(cliente):
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)

    resposta = cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("ciclo-agua.pdf", b"conteudo do pdf", "application/pdf")},
        headers=HEADERS,
    )

    assert resposta.status_code == 200
    assert resposta.json()["nome"] == "ciclo-agua.pdf"
    assert resposta.json()["tamanho"] == len(b"conteudo do pdf")

    baixado = cliente.get(f"/admin/aulas/{aula_id}/anexo", headers=HEADERS)
    assert baixado.status_code == 200
    assert baixado.content == b"conteudo do pdf"
    assert baixado.headers["content-type"] == "application/pdf"


def test_anexo_baixa_como_attachment_nunca_inline(cliente):
    """Renderizar HTML/SVG vindo de upload no dominio da API seria XSS de graca."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("pagina.html", b"<script>alert(1)</script>", "text/html")},
        headers=HEADERS,
    )

    baixado = cliente.get(f"/admin/aulas/{aula_id}/anexo", headers=HEADERS)

    assert baixado.headers["content-disposition"].startswith("attachment;")


def test_html_ignora_inline_e_continua_attachment(cliente):
    """?inline=1 num tipo que executa codigo (HTML, SVG) NAO abre inline —
    a lista de tipos que abrem e' fechada, e esses ficam de fora de proposito."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("mapa.svg", b"<svg><script>alert(1)</script></svg>", "image/svg+xml")},
        headers=HEADERS,
    )

    baixado = cliente.get(f"/admin/aulas/{aula_id}/anexo?inline=1", headers=HEADERS)

    assert baixado.headers["content-disposition"].startswith("attachment;")


def test_pdf_com_inline_abre_na_aba(cliente):
    """?inline=1 num PDF manda o navegador ABRIR, nao baixar — o professor
    quer VER o material sem salvar arquivo."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("prova.pdf", b"%PDF-1.4 fake", "application/pdf")},
        headers=HEADERS,
    )

    baixado = cliente.get(f"/admin/aulas/{aula_id}/anexo?inline=1", headers=HEADERS)

    assert baixado.status_code == 200
    assert baixado.headers["content-disposition"].startswith("inline;")
    assert baixado.headers["x-content-type-options"] == "nosniff"


def test_pdf_sem_inline_continua_baixando(cliente):
    """Sem ?inline=1 o comportamento e' o de sempre: attachment, mesmo pra PDF."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("prova.pdf", b"%PDF-1.4 fake", "application/pdf")},
        headers=HEADERS,
    )

    baixado = cliente.get(f"/admin/aulas/{aula_id}/anexo", headers=HEADERS)

    assert baixado.headers["content-disposition"].startswith("attachment;")


def test_imagem_png_com_inline_abre_na_aba(cliente):
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("foto.png", b"\x89PNG\r\n\x1a\n fake", "image/png")},
        headers=HEADERS,
    )

    baixado = cliente.get(f"/admin/aulas/{aula_id}/anexo?inline=1", headers=HEADERS)

    assert baixado.headers["content-disposition"].startswith("inline;")


def test_nome_de_anexo_com_quebra_de_linha_nao_injeta_header(cliente):
    """CR/LF no nome do arquivo quebraria o header — header injection e' bug real.

    O TestClient recusaria o upload com \\r\\n no filename, entao o nome sujo e'
    gravado direto pela gestao; o que se testa aqui e' a SAIDA da rota.
    """
    from cupcam.gestao import planos

    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    planos.salvar_anexo(
        aula_id, 'a"b\r\nX-Injetado: sim.pdf', "application/pdf", b"dados"
    )

    baixado = cliente.get(f"/admin/aulas/{aula_id}/anexo", headers=HEADERS)

    assert baixado.status_code == 200
    assert "x-injetado" not in {k.lower() for k in baixado.headers}
    disposicao = baixado.headers["content-disposition"]
    assert "\r" not in disposicao and "\n" not in disposicao and '"b' not in disposicao


def test_nome_de_anexo_com_travessia_de_caminho_e_neutralizado(cliente):
    """O nome vira o arquivo salvo na maquina de quem baixa — "../.." nao pode
    sobreviver ate' la'."""
    from cupcam.gestao import planos

    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    planos.salvar_anexo(aula_id, "../../etc/passwd", "application/pdf", b"dados")

    baixado = cliente.get(f"/admin/aulas/{aula_id}/anexo", headers=HEADERS)

    disposicao = baixado.headers["content-disposition"]
    assert ".." not in disposicao
    assert "/" not in disposicao.split("filename=")[1]


def test_anexo_substitui_o_anterior(cliente):
    """Indice unico em aula_id: um anexo por aula. PUT e nao POST por isso."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("velho.pdf", b"velho", "application/pdf")},
        headers=HEADERS,
    )

    cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("novo.pdf", b"novo", "application/pdf")},
        headers=HEADERS,
    )

    baixado = cliente.get(f"/admin/aulas/{aula_id}/anexo", headers=HEADERS)
    assert baixado.content == b"novo"
    with banco.get_connection() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM aula_anexos WHERE aula_id = ?", (aula_id,)
        ).fetchone()["n"]
    assert total == 1


def test_salvar_anexo_em_aula_inexistente_devolve_404(cliente):
    resposta = cliente.put(
        "/admin/aulas/999/anexo",
        files={"arquivo": ("x.pdf", b"dados", "application/pdf")},
        headers=HEADERS,
    )
    assert resposta.status_code == 404


def test_anexo_vazio_devolve_422(cliente):
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)

    resposta = cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("vazio.pdf", b"", "application/pdf")},
        headers=HEADERS,
    )

    assert resposta.status_code == 422


def test_anexo_grande_demais_devolve_422(cliente):
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    grande = b"x" * (api.TAMANHO_MAXIMO_ANEXO_AULA_BYTES + 1)

    resposta = cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("grande.pdf", grande, "application/pdf")},
        headers=HEADERS,
    )

    assert resposta.status_code == 422


def test_baixar_anexo_de_aula_sem_anexo_devolve_404(cliente):
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)

    resposta = cliente.get(f"/admin/aulas/{aula_id}/anexo", headers=HEADERS)

    assert resposta.status_code == 404


def test_remover_anexo(cliente):
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("x.pdf", b"dados", "application/pdf")},
        headers=HEADERS,
    )

    resposta = cliente.delete(f"/admin/aulas/{aula_id}/anexo", headers=HEADERS)

    assert resposta.status_code == 200
    assert cliente.get(f"/admin/aulas/{aula_id}/anexo", headers=HEADERS).status_code == 404


def test_remover_anexo_inexistente_devolve_404(cliente):
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)

    resposta = cliente.delete(f"/admin/aulas/{aula_id}/anexo", headers=HEADERS)

    assert resposta.status_code == 404


def test_apagar_a_aula_leva_o_anexo_junto(cliente):
    """ON DELETE CASCADE na FK: anexo orfao ficaria invisivel e ocupando banco."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    cliente.put(
        f"/admin/aulas/{aula_id}/anexo",
        files={"arquivo": ("x.pdf", b"dados", "application/pdf")},
        headers=HEADERS,
    )

    cliente.delete(f"/admin/aulas/{aula_id}", headers=HEADERS)

    with banco.get_connection() as conn:
        total = conn.execute("SELECT COUNT(*) AS n FROM aula_anexos").fetchone()["n"]
    assert total == 0


def test_plano_e_anexo_exigem_chave_de_api(cliente):
    assert cliente.put("/admin/aulas/1/plano", json={"texto": "x"}).status_code == 401
    assert cliente.get("/admin/aulas/1/anexo").status_code == 401
    assert cliente.delete("/admin/aulas/1/anexo").status_code == 401


# --- Visao geral e semana do professor ---------------------------------------

def test_grade_traz_plano_e_anexo(cliente):
    """listar_aulas_da_turma ganhou plano/anexo em 13/08 — a tela Coordenacao,
    que ja consumia esta rota, continua funcionando ignorando os campos novos."""
    from cupcam.gestao import planos

    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    planos.definir_plano(aula_id, "Comecar pelo experimento")
    planos.salvar_anexo(aula_id, "ciclo-agua.pdf", "application/pdf", b"dados")

    resposta = cliente.get(f"/admin/turmas/{turma_id}/aulas", headers=HEADERS)

    assert resposta.status_code == 200
    aula = resposta.json()[0]
    assert aula["plano"] == "Comecar pelo experimento"
    assert aula["anexo_nome"] == "ciclo-agua.pdf"
    assert aula["anexo_tamanho"] == len(b"dados")
    assert aula["tem_anexo"] is True
    # Campos antigos intactos: a Coordenacao depende deles.
    assert aula["id"] == aula_id
    assert aula["dia_semana_nome"] == "segunda"


def test_grade_nunca_devolve_o_blob_do_anexo(cliente):
    """A agenda so' precisa do NOME. Trazer o binario carregaria cada anexo da
    turma em memoria pra desenhar uma legenda."""
    from cupcam.gestao import planos

    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    planos.salvar_anexo(aula_id, "x.pdf", "application/pdf", b"BINARIO SECRETO")

    resposta = cliente.get(f"/admin/turmas/{turma_id}/aulas", headers=HEADERS)

    assert "conteudo" not in resposta.json()[0]
    # No corpo cru, nao so' no campo: o BLOB nao pode vazar por nome nenhum.
    assert "BINARIO SECRETO" not in resposta.text


def test_aula_sem_plano_nem_anexo_continua_na_grade(cliente):
    """LEFT JOIN, nao INNER: aula sem anexo nao pode sumir da agenda."""
    turma_id = _criar_turma()
    _criar_aula(turma_id)

    aula = cliente.get(f"/admin/turmas/{turma_id}/aulas", headers=HEADERS).json()[0]

    assert aula["plano"] == ""
    assert aula["anexo_nome"] is None
    assert aula["tem_anexo"] is False


def test_semana_devolve_sempre_os_sete_dias(cliente):
    """Dia sem aula vem com lista vazia em vez de sumir: um dia ausente faria a
    grade encolher e as colunas desalinharem entre semanas."""
    turma_id = _criar_turma()
    _criar_aula(turma_id, dia_semana=1)

    resposta = cliente.get(f"/turmas/{turma_id}/semana", headers=HEADERS)

    assert resposta.status_code == 200
    semana = resposta.json()
    assert len(semana) == 7
    assert [dia["dia_semana"] for dia in semana] == [0, 1, 2, 3, 4, 5, 6]
    assert len(semana[1]["aulas"]) == 1
    assert semana[0]["aulas"] == []
    assert semana[1]["dia_semana_nome"] == "segunda"


def test_semana_de_turma_sem_grade_nao_e_404(cliente):
    turma_id = _criar_turma()

    resposta = cliente.get(f"/turmas/{turma_id}/semana", headers=HEADERS)

    assert resposta.status_code == 200
    assert all(dia["aulas"] == [] for dia in resposta.json())


def test_semana_da_turma_nao_traz_aula_de_outra(cliente):
    turma_a = _criar_turma("12A", "sala_A")
    turma_b = _criar_turma("8B", "sala_B")
    _criar_aula(turma_a, dia_semana=1)
    _criar_aula(turma_b, dia_semana=1)

    semana = cliente.get(f"/turmas/{turma_a}/semana", headers=HEADERS).json()

    assert len(semana[1]["aulas"]) == 1
    assert semana[1]["aulas"][0]["turma_nome"] == "12A"


def test_visao_geral_junta_todas_as_turmas(cliente):
    turma_a = _criar_turma("12A", "sala_A")
    turma_b = _criar_turma("8B", "sala_B")
    _criar_aula(turma_a, dia_semana=1)
    _criar_aula(turma_b, dia_semana=1, hora_inicio="10:00", hora_fim="11:00")

    resposta = cliente.get("/visao-geral", headers=HEADERS)

    assert resposta.status_code == 200
    dados = resposta.json()
    assert dados["total_turmas"] == 2
    assert len(dados["semana"][1]["aulas"]) == 2


def test_horas_em_sala_ignora_sessao_orfa(cliente):
    """A armadilha numero 1: sessao com encerrada_em NULL (o processo morreu) nao
    pode virar "ate' agora" — uma sessao esquecida de tres dias atras somaria 72h.
    """
    turma_id = _criar_turma()
    _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 10:00:00")  # 2h
    _criar_sessao(turma_id, "2026-07-01 08:00:00", None)  # orfa

    dados = cliente.get("/visao-geral", headers=HEADERS).json()

    assert dados["horas_em_sala"] == 2.0
    # A tela precisa poder dizer que o numero exclui algo, em vez de mentir por omissao.
    assert dados["sessoes_em_aberto"] == 1
    # A orfa continua contando como AULA — ela aconteceu.
    assert dados["total_aulas"] == 2


def test_donut_conta_sessao_sem_materia_em_vez_de_descartar(cliente):
    """A armadilha numero 2: sessao sem aula vinculada (camera na mao) e' o caso
    DOMINANTE no banco real. Descartar faria as fatias somarem menos que o total
    de aulas exibido logo acima, no mesmo cartao."""
    turma_id = _criar_turma()
    materia_id = _criar_materia("Biologia")
    aula_id = _criar_aula(turma_id, materia_id=materia_id)
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO sessoes (turma_id, aula_id, iniciada_em, encerrada_em) "
            "VALUES (?, ?, '2026-07-10 08:00:00', '2026-07-10 09:00:00')",
            (turma_id, aula_id),
        )
    _criar_sessao(turma_id)  # sem aula_id: camera ligada na mao

    dados = cliente.get("/visao-geral", headers=HEADERS).json()

    por_materia = {linha["materia"]: linha["total"] for linha in dados["aulas_por_materia"]}
    assert por_materia == {"Biologia": 1, "sem materia": 1}
    # O que o cartao promete: as fatias somam o total exibido.
    assert sum(por_materia.values()) == dados["total_aulas"]
    # "sem materia" nao e' materia: nao infla a contagem de materias.
    assert dados["total_materias"] == 1


def test_visao_geral_inclui_os_lembretes(cliente):
    """Rota gorda: a tela pinta tres blocos e faz UMA requisicao."""
    _criar_lembrete("Levar as provas")

    dados = cliente.get("/visao-geral", headers=HEADERS).json()

    assert len(dados["lembretes"]) == 1
    assert dados["lembretes"][0]["texto"] == "Levar as provas"


def test_visao_geral_com_banco_vazio(cliente):
    """Escola recem-instalada: zero de tudo, sem explodir."""
    dados = cliente.get("/visao-geral", headers=HEADERS).json()

    assert dados["total_aulas"] == 0
    assert dados["total_alunos"] == 0
    assert dados["horas_em_sala"] == 0
    assert dados["aulas_por_materia"] == []
    assert len(dados["semana"]) == 7


def test_visao_geral_e_semana_exigem_chave_de_api(cliente):
    assert cliente.get("/visao-geral").status_code == 401
    assert cliente.get("/turmas/1/semana").status_code == 401


# --- Conteudo por ENCONTRO, pelas rotas (01/09/2026) --------------------------
#
# A gestao ja' e' coberta em test_planos.py. Aqui o alvo e' o contrato HTTP: o
# `?data=` chega, o `?semana=` filtra, e o cliente que NAO manda nenhum dos dois
# continua funcionando (front antigo com backend novo).


def test_rota_grava_plano_no_encontro_pedido(cliente):
    """`?data=` prende o plano ao dia — e as outras semanas ficam limpas."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)

    resposta = cliente.put(
        f"/admin/aulas/{aula_id}/plano?data=2026-09-07",
        json={"texto": "Ciclo da água"},
        headers=HEADERS,
    )
    assert resposta.status_code == 200

    na_semana = cliente.get(
        f"/admin/turmas/{turma_id}/aulas?semana=2026-09-07", headers=HEADERS
    ).json()[0]
    assert na_semana["plano"] == "Ciclo da água"

    na_seguinte = cliente.get(
        f"/admin/turmas/{turma_id}/aulas?semana=2026-09-14", headers=HEADERS
    ).json()[0]
    assert na_seguinte["plano"] == ""
    # A aula CONTINUA na grade: e' o horario que se repete, nao o material.
    assert na_seguinte["id"] == aula_id


def test_rota_de_anexo_separa_os_encontros(cliente):
    """Anexar em duas datas nao faz uma apagar a outra (era o defeito ate' 01/09)."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)

    for data, nome, corpo in (
        ("2026-09-07", "aula1.pdf", b"um"),
        ("2026-09-14", "aula2.pdf", b"dois"),
    ):
        resposta = cliente.put(
            f"/admin/aulas/{aula_id}/anexo?data={data}",
            files={"arquivo": (nome, corpo, "application/pdf")},
            headers=HEADERS,
        )
        assert resposta.status_code == 200, resposta.text

    primeiro = cliente.get(
        f"/admin/aulas/{aula_id}/anexo?data=2026-09-07", headers=HEADERS
    )
    segundo = cliente.get(
        f"/admin/aulas/{aula_id}/anexo?data=2026-09-14", headers=HEADERS
    )
    assert primeiro.content == b"um"
    assert segundo.content == b"dois"


def test_rota_recusa_data_torta(cliente):
    """Data invalida vira 422 — gravar no dia errado e' silencioso e nao tem volta."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)

    resposta = cliente.put(
        f"/admin/aulas/{aula_id}/plano?data=07-09-2026",
        json={"texto": "x"},
        headers=HEADERS,
    )
    assert resposta.status_code == 422


def test_rota_sem_data_continua_funcionando(cliente):
    """Compatibilidade: cliente antigo (sem `?data=`) grava e le' o mesmo dia.

    E' o que permite subir backend e front em momentos diferentes.
    """
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)

    assert (
        cliente.put(
            f"/admin/aulas/{aula_id}/plano",
            json={"texto": "sem data"},
            headers=HEADERS,
        ).status_code
        == 200
    )

    # Leitura tambem sem parametro: as duas pontas caem na semana corrente.
    aula = cliente.get(f"/admin/turmas/{turma_id}/aulas", headers=HEADERS).json()[0]
    assert aula["plano"] == "sem data"


def test_delete_de_um_encontro_preserva_o_outro(cliente):
    """DELETE e' cirurgico: apagar a semana errada custaria o semestre inteiro."""
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)

    for data in ("2026-09-07", "2026-09-14"):
        cliente.put(
            f"/admin/aulas/{aula_id}/anexo?data={data}",
            files={"arquivo": ("x.pdf", b"x", "application/pdf")},
            headers=HEADERS,
        )

    assert (
        cliente.delete(
            f"/admin/aulas/{aula_id}/anexo?data=2026-09-07", headers=HEADERS
        ).status_code
        == 200
    )

    assert (
        cliente.get(
            f"/admin/aulas/{aula_id}/anexo?data=2026-09-07", headers=HEADERS
        ).status_code
        == 404
    )
    assert (
        cliente.get(
            f"/admin/aulas/{aula_id}/anexo?data=2026-09-14", headers=HEADERS
        ).status_code
        == 200
    )


def test_semana_do_professor_respeita_o_encontro(cliente):
    """A rota /visao-geral (a agenda consolidada) tambem filtra por semana.

    Era o caminho que escapou no fix de 31/08 — a tela de turma funcionava e a
    consolidada nao. Ver [[validar-contra-api-real]].
    """
    turma_id = _criar_turma()
    aula_id = _criar_aula(turma_id)
    cliente.put(
        f"/admin/aulas/{aula_id}/plano?data=2026-09-07",
        json={"texto": "Ciclo da água"},
        headers=HEADERS,
    )

    def plano_da_semana(semana):
        dias = cliente.get(f"/visao-geral?semana={semana}", headers=HEADERS).json()[
            "semana"
        ]
        aulas = [aula for dia in dias for aula in dia["aulas"]]
        return aulas[0]["plano"] if aulas else None

    assert plano_da_semana("2026-09-07") == "Ciclo da água"
    assert plano_da_semana("2026-09-14") == ""


# ---------------------------------------------------------------------------
# /visao-geral/numeros — a metade que NAO muda com a semana.
#
# POR QUE EXISTE (medido em 05/09/2026 contra o Turso real): /visao-geral faz 4
# consultas e custa 3,9s, mas 3,0s deles sao numeros HISTORICOS que nao olham
# semana nenhuma. Trocar de semana nas setas repagava esses 3,0s pra receber
# exatamente o mesmo numero. Separadas, a grade sozinha custa 1,6s e os numeros
# ficam cacheados no front.
# ---------------------------------------------------------------------------


def test_numeros_gerais_traz_os_totais_sem_a_semana(cliente):
    """A rota nova devolve os numeros do topo — e NAO a grade.

    A grade fora daqui e' o ponto da separacao: ela e' o unico pedaco que muda
    quando o professor clica nas setas, e o unico que precisa vir sem cache.
    """
    turma_a = _criar_turma("12A", "sala_A")
    _criar_turma("8B", "sala_B")
    _criar_aula(turma_a, dia_semana=1)

    resposta = cliente.get("/visao-geral/numeros", headers=HEADERS)

    assert resposta.status_code == 200
    dados = resposta.json()
    assert dados["total_turmas"] == 2
    assert "semana" not in dados, "a grade nao pode vir junto: ela e' o que muda"


def test_numeros_gerais_bate_com_a_visao_geral_inteira(cliente):
    """Os mesmos numeros nas duas rotas.

    A tela pinta um numero so'; se as duas rotas divergirem, ele muda sozinho
    conforme o cache de uma expira antes da outra.
    """
    turma_id = _criar_turma()
    _criar_aula(turma_id, dia_semana=1)
    _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 10:00:00")

    inteira = cliente.get("/visao-geral", headers=HEADERS).json()
    numeros = cliente.get("/visao-geral/numeros", headers=HEADERS).json()

    for campo in (
        "total_aulas",
        "total_alunos",
        "total_turmas",
        "total_materias",
        "aulas_por_materia",
        "horas_em_sala",
        "sessoes_em_aberto",
        "lembretes",
    ):
        assert numeros[campo] == inteira[campo], "divergiu em {}".format(campo)


def test_numeros_gerais_ignora_a_semana_pedida(cliente):
    """Nenhum numero do topo muda com a semana — e' o que justifica o cache.

    Se algum mudasse, cachear a rota mostraria numero de outra semana.
    """
    turma_id = _criar_turma()
    _criar_aula(turma_id, dia_semana=1)
    _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 10:00:00")

    desta = cliente.get("/visao-geral/numeros", headers=HEADERS).json()
    de_outra = cliente.get(
        "/visao-geral/numeros?semana=2020-01-06", headers=HEADERS
    ).json()

    assert desta == de_outra


def test_numeros_gerais_com_banco_vazio(cliente):
    """Banco sem nada devolve zeros, nunca 404 — a tela existe antes do dado."""
    dados = cliente.get("/visao-geral/numeros", headers=HEADERS).json()

    assert dados["total_turmas"] == 0
    assert dados["total_alunos"] == 0
    assert dados["horas_em_sala"] == 0
    assert dados["lembretes"] == []


def test_numeros_gerais_exige_chave_de_api(cliente):
    """Total de alunos e' dado de escola: sem chave, nao sai."""
    assert cliente.get("/visao-geral/numeros").status_code == 401


def test_semana_consolidada_traz_a_grade_de_todas_as_turmas(cliente):
    """A grade sem os numeros do topo — o unico pedaco que muda com as setas.

    Ate' 05/09/2026 so' havia /turmas/{id}/semana (uma turma) e /visao-geral
    (grade + numeros). A tela "Todas as turmas" precisava da grade consolidada e
    so' podia obte-la pagando os numeros junto.
    """
    turma_a = _criar_turma("12A", "sala_A")
    turma_b = _criar_turma("8B", "sala_B")
    _criar_aula(turma_a, dia_semana=1)
    _criar_aula(turma_b, dia_semana=1, hora_inicio="10:00", hora_fim="11:00")

    resposta = cliente.get("/visao-geral/semana", headers=HEADERS)

    assert resposta.status_code == 200
    dias = resposta.json()
    assert len(dias) == 7, "os 7 dias vem sempre, mesmo vazios"
    assert len(dias[1]["aulas"]) == 2, "as duas turmas na mesma grade"


def test_semana_consolidada_bate_com_a_da_visao_geral(cliente):
    """A mesma grade nas duas rotas.

    A tela desenha uma grade so'; se divergirem, ela muda conforme o dado venha
    de uma ou de outra.
    """
    turma_id = _criar_turma()
    _criar_aula(turma_id, dia_semana=1)

    da_rota = cliente.get("/visao-geral/semana?semana=2026-09-02", headers=HEADERS).json()
    da_visao = cliente.get(
        "/visao-geral?semana=2026-09-02", headers=HEADERS
    ).json()["semana"]

    assert da_rota == da_visao


def test_semana_consolidada_com_banco_vazio(cliente):
    """Sem turma nenhuma, os 7 dias vem vazios — nunca 404 nem lista curta.

    Dia ausente faria a grade encolher e as colunas desalinharem entre semanas.
    """
    dias = cliente.get("/visao-geral/semana", headers=HEADERS).json()

    assert len(dias) == 7
    assert all(dia["aulas"] == [] for dia in dias)


def test_semana_consolidada_exige_chave_de_api(cliente):
    """A grade traz nome de turma: sem chave, nao sai."""
    assert cliente.get("/visao-geral/semana").status_code == 401


def test_as_duas_rotas_juntas_cobrem_a_visao_geral_inteira(cliente):
    """Numeros + semana reconstroem exatamente /visao-geral, sem faltar campo.

    E' a promessa que a separacao faz: a tela larga uma requisicao e passa a
    fazer duas, entao o que ela recebia antes tem que continuar chegando —
    inteiro e igual. Um campo novo acrescentado so' na rota gorda quebraria a
    tela em silencio, mostrando "undefined" onde havia numero.
    """
    turma_id = _criar_turma()
    _criar_aula(turma_id, dia_semana=1)
    _criar_sessao(turma_id, "2026-07-10 08:00:00", "2026-07-10 10:00:00")
    gestao_lembretes.criar("Levar as provas")

    inteira = cliente.get("/visao-geral?semana=2026-09-02", headers=HEADERS).json()
    numeros = cliente.get("/visao-geral/numeros", headers=HEADERS).json()
    semana = cliente.get(
        "/visao-geral/semana?semana=2026-09-02", headers=HEADERS
    ).json()

    remontada = {**numeros, "semana": semana}
    assert remontada == inteira


def test_ligar_camera_repassa_professor_ao_processo(cliente, monkeypatch):
    """A ponte da Vercel manda o id de quem esta logado; a API so' repassa."""
    monkeypatch.setattr(api.config, "CAMERA_API_KEY", CHAVE_CAMERA)
    capturado = {}

    def ligar_falso(**kwargs):
        capturado.update(kwargs)
        return {"rodando": True}

    monkeypatch.setattr(api.camera_control, "ligar", ligar_falso)
    resposta = cliente.post(
        "/camera/ligar", json={"professor_id": 5}, headers={"X-API-Key": CHAVE_CAMERA}
    )
    assert resposta.status_code == 200
    assert capturado["professor_id"] == 5


def test_so_admin_troca_o_modelo_da_ia(mundo):
    m = mundo
    assert m["c"].put("/ia/config", headers=m["h_a"], json={"modelo": "x"}).status_code == 403
    assert m["c"].put("/ia/config", headers=m["h_coord"], json={"modelo": "x"}).status_code == 403
    assert m["c"].get("/ia/config", headers=m["h_coord"]).status_code == 200
