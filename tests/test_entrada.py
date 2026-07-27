import json
import logging

import cv2
import numpy as np
import pytest

import cupcam.gestao.alunos as alunos_mod
import cupcam.gestao.entrada as entrada_mod
import cupcam.persistencia.banco as banco
from cupcam.gestao.alunos import cadastrar_aluno
from cupcam.gestao.entrada import processar_entrada


@pytest.fixture
def pasta_entrada(tmp_path, monkeypatch):
    monkeypatch.setattr(entrada_mod, "PASTA_ENTRADA", str(tmp_path))
    return tmp_path


class _RostoFalso:
    def __init__(self, embedding, bbox, det_score=0.99):
        self.embedding = embedding
        self.bbox = np.array(bbox, dtype="float32")
        self.det_score = det_score


class _AppFalso:
    def __init__(self, respostas):
        self._respostas = list(respostas)

    def prepare(self, ctx_id, det_size):
        pass

    def get(self, imagem):
        return self._respostas.pop(0)


def _criar_turma(nome="32TB - Biologia", sala_id="sala_32A"):
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            (nome, sala_id),
        )
        return cursor.lastrowid


def _foto_valida(pasta, nome_base):
    caminho = pasta / f"{nome_base}.jpg"
    cv2.imwrite(str(caminho), np.zeros((50, 50, 3), dtype="uint8"))
    return caminho


def test_processar_entrada_cria_estrutura_de_pastas(pasta_entrada):
    processar_entrada()

    for subpasta in ("cadastrar_turma", "cadastrar_aluno", "mudar_turma", "deletar_aluno", "processados", "erros"):
        assert (pasta_entrada / subpasta).is_dir()


def test_cadastrar_turma_via_entrada_sucesso(pasta_entrada, banco_temporario):
    processar_entrada()

    dados = {
        "nome": "32TB - Biologia", "sala_id": "sala_32A",
        "dia_semana": 1, "hora_inicio": "08:00", "hora_fim": "09:40",
    }
    arquivo = pasta_entrada / "cadastrar_turma" / "turma1.json"
    arquivo.write_text(json.dumps(dados), encoding="utf-8")

    processar_entrada()

    with banco.get_connection() as conn:
        turma = conn.execute("SELECT * FROM turmas WHERE nome = ?", (dados["nome"],)).fetchone()
    assert turma is not None
    assert not arquivo.exists()
    assert (pasta_entrada / "processados" / "cadastrar_turma__turma1.json").exists()


def test_cadastrar_turma_via_entrada_ignora_campos_de_horario_antigos(pasta_entrada, banco_temporario):
    """`.json` no formato antigo (com dia/hora) ainda cadastra a turma.

    Dia e horario viraram AULA nesta feature; os campos extras sao ignorados em
    vez de virar erro, pra nao quebrar arquivo ja pronto na fila de quem usa a
    pasta entrada/.
    """
    processar_entrada()

    dados = {
        "nome": "Turma Antiga", "sala_id": "sala_32A",
        "dia_semana": 1, "hora_inicio": "08:00", "hora_fim": "09:40",
    }
    arquivo = pasta_entrada / "cadastrar_turma" / "turma_antiga.json"
    arquivo.write_text(json.dumps(dados), encoding="utf-8")

    processar_entrada()

    with banco.get_connection() as conn:
        turma = conn.execute("SELECT * FROM turmas WHERE nome = ?", ("Turma Antiga",)).fetchone()
    assert turma is not None
    assert turma["sala_id"] == "sala_32A"


def test_cadastrar_turma_via_entrada_avisa_no_log_ao_ignorar_horario(pasta_entrada, banco_temporario, caplog):
    """Ignorar o horario e' silencioso demais sem aviso — este teste pina o rastro.

    Sem ele, um .json antigo criaria turma SEM aula nenhuma e o log so' diria
    "turma cadastrada": ninguem descobre ate a camera nao achar turma. O aviso
    nao pode virar erro (a turma tem que cadastrar mesmo assim).
    """
    processar_entrada()

    dados = {
        "nome": "Turma Com Horario", "sala_id": "sala_32A",
        "dia_semana": 1, "hora_inicio": "08:00", "hora_fim": "09:40",
    }
    arquivo = pasta_entrada / "cadastrar_turma" / "turma_horario.json"
    arquivo.write_text(json.dumps(dados), encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="cupcam"):
        processar_entrada()

    avisos = [registro.getMessage() for registro in caplog.records if registro.levelno == logging.WARNING]
    assert any("turma_horario.json" in mensagem for mensagem in avisos)
    # Os tres campos antigos precisam ser NOMEADOS, senao o aviso nao diz o que
    # foi descartado e quem le o log nao sabe o que refazer.
    aviso = next(mensagem for mensagem in avisos if "turma_horario.json" in mensagem)
    for campo in ("dia_semana", "hora_inicio", "hora_fim"):
        assert campo in aviso

    # Avisar nao pode ter custado o cadastro: a turma existe e o arquivo foi
    # pra processados/, nao pra erros/.
    with banco.get_connection() as conn:
        assert conn.execute("SELECT * FROM turmas WHERE nome = ?", ("Turma Com Horario",)).fetchone() is not None
    assert (pasta_entrada / "processados" / "cadastrar_turma__turma_horario.json").exists()
    assert not (pasta_entrada / "erros" / "cadastrar_turma__turma_horario.json").exists()


def test_cadastrar_turma_via_entrada_nao_avisa_sem_campo_antigo(pasta_entrada, banco_temporario, caplog):
    """`.json` no formato novo (so nome+sala) nao pode gerar aviso nenhum.

    Prova que o aviso e' condicional de verdade — um warning em todo cadastro
    treinaria quem le o log a ignorar a mensagem.
    """
    processar_entrada()

    dados = {"nome": "Turma Nova", "sala_id": "sala_32A"}
    arquivo = pasta_entrada / "cadastrar_turma" / "turma_nova.json"
    arquivo.write_text(json.dumps(dados), encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="cupcam"):
        processar_entrada()

    assert [registro.getMessage() for registro in caplog.records if registro.levelno == logging.WARNING] == []
    with banco.get_connection() as conn:
        assert conn.execute("SELECT * FROM turmas WHERE nome = ?", ("Turma Nova",)).fetchone() is not None


def test_cadastrar_turma_via_entrada_erro_vai_pra_pasta_de_erros(pasta_entrada, banco_temporario):
    processar_entrada()

    # Sala vazia: a turma so' valida nome/sala agora (dia/hora viraram aula, e
    # um dia_semana invalido no .json nem chega mais na validacao — e' ignorado).
    dados = {"nome": "Turma invalida", "sala_id": "   "}
    arquivo = pasta_entrada / "cadastrar_turma" / "turma_ruim.json"
    arquivo.write_text(json.dumps(dados), encoding="utf-8")

    processar_entrada()

    assert not arquivo.exists()
    assert (pasta_entrada / "erros" / "cadastrar_turma__turma_ruim.json").exists()
    assert (pasta_entrada / "erros" / "cadastrar_turma__turma_ruim.erro.txt").exists()
    with banco.get_connection() as conn:
        assert conn.execute("SELECT * FROM turmas WHERE nome = ?", (dados["nome"],)).fetchone() is None


def test_cadastrar_aluno_via_entrada_sucesso_deleta_foto(pasta_entrada, banco_temporario, monkeypatch):
    processar_entrada()
    _criar_turma()

    embedding_falso = np.array([1.0, 0.0, 0.0], dtype="float32")
    app_falso = _AppFalso(respostas=[[_RostoFalso(embedding_falso, (0, 0, 10, 10))]])
    monkeypatch.setattr(alunos_mod, "FaceAnalysis", lambda providers: app_falso)

    pasta_aluno = pasta_entrada / "cadastrar_aluno"
    foto = _foto_valida(pasta_aluno, "aluno_02")
    dados_json = pasta_aluno / "aluno_02.json"
    dados_json.write_text(json.dumps({"ra": "02", "nome": "Guilherme", "turma": "32TB - Biologia"}), encoding="utf-8")

    processar_entrada()

    with banco.get_connection() as conn:
        aluno = conn.execute("SELECT * FROM alunos WHERE ra = ?", ("02",)).fetchone()
    assert aluno is not None
    assert aluno["nome"] == "Guilherme"
    assert not foto.exists()  # foto nunca e' arquivada
    assert not dados_json.exists()
    assert (pasta_entrada / "processados" / "cadastrar_aluno__aluno_02.json").exists()


def test_cadastrar_aluno_via_entrada_sem_foto_ainda_nao_processa(pasta_entrada, banco_temporario):
    processar_entrada()
    _criar_turma()

    pasta_aluno = pasta_entrada / "cadastrar_aluno"
    dados_json = pasta_aluno / "aluno_03.json"
    dados_json.write_text(json.dumps({"ra": "03", "nome": "Bia", "turma": "32TB - Biologia"}), encoding="utf-8")

    processar_entrada()

    assert dados_json.exists()  # continua esperando a foto chegar
    with banco.get_connection() as conn:
        assert conn.execute("SELECT * FROM alunos WHERE ra = ?", ("03",)).fetchone() is None


def test_cadastrar_aluno_via_entrada_erro_ainda_assim_deleta_foto(pasta_entrada, banco_temporario, monkeypatch):
    processar_entrada()
    # turma NAO cadastrada de proposito, pra forcar erro depois do embedding

    app_falso = _AppFalso(respostas=[[_RostoFalso(np.zeros(3, dtype="float32"), (0, 0, 10, 10))]])
    monkeypatch.setattr(alunos_mod, "FaceAnalysis", lambda providers: app_falso)

    pasta_aluno = pasta_entrada / "cadastrar_aluno"
    foto = _foto_valida(pasta_aluno, "aluno_04")
    dados_json = pasta_aluno / "aluno_04.json"
    dados_json.write_text(json.dumps({"ra": "04", "nome": "Carlos", "turma": "Turma Fantasma"}), encoding="utf-8")

    processar_entrada()

    assert not foto.exists()
    assert (pasta_entrada / "erros" / "cadastrar_aluno__aluno_04.json").exists()
    assert (pasta_entrada / "erros" / "cadastrar_aluno__aluno_04.erro.txt").exists()


def test_mudar_turma_via_entrada_sucesso(pasta_entrada, banco_temporario):
    processar_entrada()
    _criar_turma("Turma A")
    _criar_turma("Turma B")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")

    arquivo = pasta_entrada / "mudar_turma" / "mudanca1.json"
    arquivo.write_text(json.dumps({"ra": "32TB-01", "turma_nova": "Turma B"}), encoding="utf-8")

    processar_entrada()

    with banco.get_connection() as conn:
        aluno = conn.execute(
            "SELECT turmas.nome AS turma FROM alunos JOIN turmas ON turmas.id = alunos.turma_id WHERE ra = ?",
            ("32TB-01",),
        ).fetchone()
    assert aluno["turma"] == "Turma B"
    assert (pasta_entrada / "processados" / "mudar_turma__mudanca1.json").exists()


def test_deletar_aluno_via_entrada_sem_historico(pasta_entrada, banco_temporario):
    processar_entrada()
    _criar_turma("Turma A")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")

    arquivo = pasta_entrada / "deletar_aluno" / "del1.json"
    arquivo.write_text(json.dumps({"ra": "32TB-01"}), encoding="utf-8")

    processar_entrada()

    with banco.get_connection() as conn:
        assert conn.execute("SELECT * FROM alunos WHERE ra = ?", ("32TB-01",)).fetchone() is None
    assert (pasta_entrada / "processados" / "deletar_aluno__del1.json").exists()


def test_deletar_aluno_via_entrada_com_historico_sem_confirmar_vai_pra_erro(pasta_entrada, banco_temporario):
    processar_entrada()
    turma_id = _criar_turma("Turma A")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")
    sessao_id = banco.iniciar_sessao(turma_id)
    banco.marcar_presenca(sessao_id, "32TB-01")

    arquivo = pasta_entrada / "deletar_aluno" / "del2.json"
    arquivo.write_text(json.dumps({"ra": "32TB-01"}), encoding="utf-8")  # sem confirmar_historico

    processar_entrada()

    with banco.get_connection() as conn:
        assert conn.execute("SELECT * FROM alunos WHERE ra = ?", ("32TB-01",)).fetchone() is not None
    assert (pasta_entrada / "erros" / "deletar_aluno__del2.json").exists()


def test_deletar_aluno_via_entrada_com_historico_confirmado(pasta_entrada, banco_temporario):
    processar_entrada()
    turma_id = _criar_turma("Turma A")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")
    sessao_id = banco.iniciar_sessao(turma_id)
    banco.marcar_presenca(sessao_id, "32TB-01")

    arquivo = pasta_entrada / "deletar_aluno" / "del3.json"
    arquivo.write_text(json.dumps({"ra": "32TB-01", "confirmar_historico": True}), encoding="utf-8")

    processar_entrada()

    with banco.get_connection() as conn:
        assert conn.execute("SELECT * FROM alunos WHERE ra = ?", ("32TB-01",)).fetchone() is None
    assert (pasta_entrada / "processados" / "deletar_aluno__del3.json").exists()


def test_arquivo_malformado_nao_trava_as_outras_pastas(pasta_entrada, banco_temporario):
    """Bug real (06/07/2026): um JSON valido mas com estrutura errada (lista em vez
    de objeto) levantava TypeError, nao capturado pelo except antigo — o arquivo
    ficava preso pra sempre e o processar_entrada() abortava antes de chegar nas
    outras pastas. Corrigido com except Exception generico por arquivo."""
    processar_entrada()
    _criar_turma("Turma A")
    _criar_turma("Turma B")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")

    malformado = pasta_entrada / "cadastrar_turma" / "malformado.json"
    malformado.write_text(json.dumps(["isso", "nao", "e", "um", "objeto"]), encoding="utf-8")

    valido = pasta_entrada / "mudar_turma" / "valido.json"
    valido.write_text(json.dumps({"ra": "32TB-01", "turma_nova": "Turma B"}), encoding="utf-8")

    processar_entrada()  # nao deve lancar excecao nenhuma

    # o malformado foi rejeitado corretamente, nao ficou preso
    assert not malformado.exists()
    assert (pasta_entrada / "erros" / "cadastrar_turma__malformado.json").exists()

    # e o pedido valido em outra pasta foi processado normalmente no mesmo ciclo
    assert (pasta_entrada / "processados" / "mudar_turma__valido.json").exists()
    with banco.get_connection() as conn:
        aluno = conn.execute(
            "SELECT turmas.nome AS turma FROM alunos JOIN turmas ON turmas.id = alunos.turma_id WHERE ra = ?",
            ("32TB-01",),
        ).fetchone()
    assert aluno["turma"] == "Turma B"


def test_confirmar_historico_string_nao_e_aceito_como_true(pasta_entrada, banco_temporario):
    """Bug real (06/07/2026): bool("false") e' True em Python — confirmar_historico
    escrito como string por engano deletava o historico sem confirmacao de verdade.
    Corrigido exigindo um booleano JSON de verdade (true/false, nao "true"/"false")."""
    processar_entrada()
    turma_id = _criar_turma("Turma A")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")
    sessao_id = banco.iniciar_sessao(turma_id)
    banco.marcar_presenca(sessao_id, "32TB-01")

    arquivo = pasta_entrada / "deletar_aluno" / "del_string.json"
    arquivo.write_text(json.dumps({"ra": "32TB-01", "confirmar_historico": "false"}), encoding="utf-8")

    processar_entrada()

    with banco.get_connection() as conn:
        assert conn.execute("SELECT * FROM alunos WHERE ra = ?", ("32TB-01",)).fetchone() is not None
    assert (pasta_entrada / "erros" / "deletar_aluno__del_string.json").exists()


def test_arquivos_mesmo_nome_em_pastas_diferentes_nao_se_sobrescrevem(pasta_entrada, banco_temporario):
    """Bug menor (06/07/2026): dois arquivos de operacoes diferentes com o mesmo
    nome sobrescreviam um ao outro em processados/. Corrigido prefixando com a
    pasta de origem."""
    processar_entrada()
    _criar_turma("Turma A")
    cadastrar_aluno("32TB-01", "Ana", "Turma A", b"embedding-falso")

    (pasta_entrada / "cadastrar_turma" / "pedido.json").write_text(
        json.dumps({
            "nome": "Turma B", "sala_id": "sala_32A",
            "dia_semana": 2, "hora_inicio": "10:00", "hora_fim": "11:40",
        }),
        encoding="utf-8",
    )
    (pasta_entrada / "mudar_turma" / "pedido.json").write_text(
        json.dumps({"ra": "32TB-01", "turma_nova": "Turma B"}), encoding="utf-8"
    )

    processar_entrada()

    # os dois "pedido.json" continuam existindo, com nomes distintos
    assert (pasta_entrada / "processados" / "cadastrar_turma__pedido.json").exists()
    assert (pasta_entrada / "processados" / "mudar_turma__pedido.json").exists()
