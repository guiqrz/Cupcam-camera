import numpy as np
import pytest

import cupcam.persistencia.banco as banco
from cupcam.reconhecimento.reconhecedor import Reconhecedor, _similaridade_cosseno


def test_similaridade_cosseno():
    vetor_a = np.array([1.0, 0.0, 0.0], dtype="float32")
    vetor_b = np.array([1.0, 0.0, 0.0], dtype="float32")
    vetor_ortogonal = np.array([0.0, 1.0, 0.0], dtype="float32")
    vetor_oposto = np.array([-1.0, 0.0, 0.0], dtype="float32")

    assert _similaridade_cosseno(vetor_a, vetor_b) == pytest.approx(1.0, abs=1e-6)
    assert _similaridade_cosseno(vetor_a, vetor_ortogonal) == pytest.approx(0.0, abs=1e-6)
    assert _similaridade_cosseno(vetor_a, vetor_oposto) == pytest.approx(-1.0, abs=1e-6)


def test_carregar_roster_filtra_por_turma(banco_temporario):
    embedding_ana = np.array([1.0, 0.0, 0.0], dtype="float32")
    embedding_outro = np.array([0.0, 1.0, 0.0], dtype="float32")

    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("32TB - Biologia", "sala_32A"),
        )
        conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("Outra Turma", "sala_99Z"),
        )
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", ("32TB-01", "Ana", 1))
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", ("99ZZ-01", "Outro", 2))
        conn.execute(
            "INSERT INTO faces_cadastradas (aluno_ra, embedding) VALUES (?, ?)",
            ("32TB-01", embedding_ana.tobytes()),
        )
        conn.execute(
            "INSERT INTO faces_cadastradas (aluno_ra, embedding) VALUES (?, ?)",
            ("99ZZ-01", embedding_outro.tobytes()),
        )

    reconhecedor = Reconhecedor.__new__(Reconhecedor)
    roster = reconhecedor._carregar_roster(1)

    assert len(roster) == 1
    assert roster[0][0] == "32TB-01"
    assert np.array_equal(roster[0][1], embedding_ana)


def test_atualizar_roster_pega_aluno_cadastrado_apos_a_criacao(banco_temporario):
    """Fase 6: aluno cadastrado/movido pra turma no meio da aula deve ser pego
    sem precisar recriar o Reconhecedor (que reinicia o cupcam.main inteiro)."""
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("32TB - Biologia", "sala_32A"),
        )
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", ("32TB-01", "Ana", 1))
        conn.execute(
            "INSERT INTO faces_cadastradas (aluno_ra, embedding) VALUES (?, ?)",
            ("32TB-01", np.array([1.0, 0.0, 0.0], dtype="float32").tobytes()),
        )

    reconhecedor = Reconhecedor.__new__(Reconhecedor)
    reconhecedor.turma_id = 1
    reconhecedor.roster = reconhecedor._carregar_roster(1)
    assert len(reconhecedor.roster) == 1  # so a Ana, cadastrada antes

    # Um segundo aluno "chega" na turma depois que o Reconhecedor ja foi criado
    with banco.get_connection() as conn:
        conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES (?, ?, ?)", ("32TB-02", "Bruno", 1))
        conn.execute(
            "INSERT INTO faces_cadastradas (aluno_ra, embedding) VALUES (?, ?)",
            ("32TB-02", np.array([0.0, 1.0, 0.0], dtype="float32").tobytes()),
        )

    reconhecedor.atualizar_roster()

    ras = {ra for ra, _ in reconhecedor.roster}
    assert ras == {"32TB-01", "32TB-02"}


class _ModeloFalso:
    def __init__(self, arquivo):
        self.model_file = arquivo
        self.session = "sessao-original"


def test_limitar_threads_recria_a_sessao_de_cada_modelo():
    """Detecao e reconhecimento: os dois modelos que o CUPCAM carrega."""
    from types import SimpleNamespace

    from cupcam.reconhecimento.reconhecedor import _limitar_threads

    app = SimpleNamespace(
        models={"detection": _ModeloFalso("det.onnx"), "recognition": _ModeloFalso("rec.onnx")}
    )
    pedidos = []

    _limitar_threads(app, 2, criar_sessao=lambda arquivo, threads: pedidos.append((arquivo, threads)) or f"nova:{arquivo}")

    assert sorted(pedidos) == [("det.onnx", 2), ("rec.onnx", 2)]
    assert app.models["detection"].session == "nova:det.onnx"
    assert app.models["recognition"].session == "nova:rec.onnx"


def test_limitar_threads_com_falha_mantem_a_sessao_original():
    """Chamada mais lenta e' melhor que chamada nenhuma."""
    from types import SimpleNamespace

    from cupcam.reconhecimento.reconhecedor import _limitar_threads

    app = SimpleNamespace(models={"recognition": _ModeloFalso("rec.onnx")})

    def quebrar(arquivo, threads):
        raise RuntimeError("onnxruntime recusou (simulado)")

    _limitar_threads(app, 2, criar_sessao=quebrar)

    assert app.models["recognition"].session == "sessao-original"


class _RostoFalso:
    def __init__(self, embedding, bbox):
        self.embedding = embedding
        self.bbox = bbox


class _AppFalso:
    def __init__(self, respostas):
        self._respostas = list(respostas)

    def get(self, recorte):
        return self._respostas.pop(0)


def _reconhecedor_com_roster_falso(roster, respostas_app):
    reconhecedor = Reconhecedor.__new__(Reconhecedor)
    reconhecedor.roster = roster
    reconhecedor.app = _AppFalso(respostas_app)
    return reconhecedor


def test_reconhecer_lote_encontra_correspondencia():
    embedding_ana = np.array([1.0, 0.0, 0.0], dtype="float32")
    reconhecedor = _reconhecedor_com_roster_falso(
        roster=[("32TB-01", embedding_ana)],
        respostas_app=[[_RostoFalso(embedding_ana, (0, 0, 10, 10))]],
    )

    frame = np.zeros((100, 100, 3), dtype="uint8")
    resultado = reconhecedor.reconhecer_lote(frame, [(0, 0, 10, 10)])

    assert resultado == ["32TB-01"]


def test_reconhecer_lote_sem_rosto_no_recorte():
    reconhecedor = _reconhecedor_com_roster_falso(roster=[], respostas_app=[[]])

    frame = np.zeros((100, 100, 3), dtype="uint8")
    resultado = reconhecedor.reconhecer_lote(frame, [(0, 0, 10, 10)])

    assert resultado == [None]


def test_reconhecer_lote_similaridade_abaixo_do_limiar_devolve_none():
    embedding_ana = np.array([1.0, 0.0, 0.0], dtype="float32")
    embedding_desconhecido = np.array([0.0, 0.0, 1.0], dtype="float32")  # ortogonal, similaridade 0
    reconhecedor = _reconhecedor_com_roster_falso(
        roster=[("32TB-01", embedding_ana)],
        respostas_app=[[_RostoFalso(embedding_desconhecido, (0, 0, 10, 10))]],
    )

    frame = np.zeros((100, 100, 3), dtype="uint8")
    resultado = reconhecedor.reconhecer_lote(frame, [(0, 0, 10, 10)])

    assert resultado == [None]


def test_reconhecer_lote_escolhe_o_maior_rosto_no_recorte():
    embedding_ana = np.array([1.0, 0.0, 0.0], dtype="float32")
    embedding_desconhecido = np.array([0.0, 0.0, 1.0], dtype="float32")
    reconhecedor = _reconhecedor_com_roster_falso(
        roster=[("32TB-01", embedding_ana)],
        respostas_app=[[
            _RostoFalso(embedding_desconhecido, (0, 0, 5, 5)),   # rosto pequeno, nao bate
            _RostoFalso(embedding_ana, (0, 0, 50, 50)),          # rosto maior, bate com a Ana
        ]],
    )

    frame = np.zeros((100, 100, 3), dtype="uint8")
    resultado = reconhecedor.reconhecer_lote(frame, [(0, 0, 10, 10)])

    assert resultado == ["32TB-01"]


def test_reconhecer_lote_caixa_com_recorte_vazio_e_ignorada():
    reconhecedor = _reconhecedor_com_roster_falso(roster=[], respostas_app=[])

    frame = np.zeros((100, 100, 3), dtype="uint8")
    resultado = reconhecedor.reconhecer_lote(frame, [(10, 10, 10, 10)])  # largura/altura zero

    assert resultado == [None]


def test_reconhecer_lote_detalhado_similaridade_acima_do_limiar_preenche_ra():
    embedding_ana = np.array([1.0, 0.0, 0.0], dtype="float32")
    reconhecedor = _reconhecedor_com_roster_falso(
        roster=[("32TB-01", embedding_ana)],
        respostas_app=[[_RostoFalso(embedding_ana, (0, 0, 10, 10))]],
    )

    frame = np.zeros((100, 100, 3), dtype="uint8")
    resultado = reconhecedor.reconhecer_lote_detalhado(frame, [(0, 0, 10, 10)])

    assert len(resultado) == 1
    assert resultado[0]["ra"] == "32TB-01"
    assert resultado[0]["ra_candidato"] == "32TB-01"
    assert resultado[0]["similaridade"] == pytest.approx(1.0, abs=1e-6)


def test_reconhecer_lote_detalhado_abaixo_do_limiar_preenche_so_candidato():
    embedding_ana = np.array([1.0, 0.0, 0.0], dtype="float32")
    embedding_desconhecido = np.array([0.0, 0.0, 1.0], dtype="float32")  # ortogonal, similaridade 0
    reconhecedor = _reconhecedor_com_roster_falso(
        roster=[("32TB-01", embedding_ana)],
        respostas_app=[[_RostoFalso(embedding_desconhecido, (0, 0, 10, 10))]],
    )

    frame = np.zeros((100, 100, 3), dtype="uint8")
    resultado = reconhecedor.reconhecer_lote_detalhado(frame, [(0, 0, 10, 10)])

    # abaixo do limiar: ra None (nao confirma presenca), mas o candidato e a nota
    # aparecem — e' o que a calibracao usa pra decidir o limiar.
    assert resultado[0]["ra"] is None
    assert resultado[0]["ra_candidato"] == "32TB-01"
    assert resultado[0]["similaridade"] == pytest.approx(0.0, abs=1e-6)


def test_reconhecer_lote_detalhado_roster_vazio_sem_candidato():
    embedding_qualquer = np.array([1.0, 0.0, 0.0], dtype="float32")
    reconhecedor = _reconhecedor_com_roster_falso(
        roster=[],
        respostas_app=[[_RostoFalso(embedding_qualquer, (0, 0, 10, 10))]],
    )

    frame = np.zeros((100, 100, 3), dtype="uint8")
    resultado = reconhecedor.reconhecer_lote_detalhado(frame, [(0, 0, 10, 10)])

    # rosto detectado, mas sem ninguem no roster: nao ha com quem comparar.
    assert resultado[0] == {"ra": None, "similaridade": None, "ra_candidato": None}


def test_reconhecer_lote_detalhado_sem_rosto():
    reconhecedor = _reconhecedor_com_roster_falso(
        roster=[("32TB-01", np.array([1.0, 0.0, 0.0], dtype="float32"))],
        respostas_app=[[]],  # nenhum rosto no recorte
    )

    frame = np.zeros((100, 100, 3), dtype="uint8")
    resultado = reconhecedor.reconhecer_lote_detalhado(frame, [(0, 0, 10, 10)])

    assert resultado[0] == {"ra": None, "similaridade": None, "ra_candidato": None}


def test_reconhecer_lote_delega_para_detalhado():
    """O wrapper reconhecer_lote deve devolver so' os RAs da versao detalhada,
    mantendo o contrato antigo intacto."""
    embedding_ana = np.array([1.0, 0.0, 0.0], dtype="float32")
    embedding_desconhecido = np.array([0.0, 0.0, 1.0], dtype="float32")
    reconhecedor = _reconhecedor_com_roster_falso(
        roster=[("32TB-01", embedding_ana)],
        respostas_app=[
            [_RostoFalso(embedding_ana, (0, 0, 10, 10))],          # reconhece
            [_RostoFalso(embedding_desconhecido, (0, 0, 10, 10))],  # abaixo do limiar
        ],
    )

    frame = np.zeros((100, 100, 3), dtype="uint8")
    resultado = reconhecedor.reconhecer_lote(frame, [(0, 0, 10, 10), (0, 0, 10, 10)])

    assert resultado == ["32TB-01", None]
