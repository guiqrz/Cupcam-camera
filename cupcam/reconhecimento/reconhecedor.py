import logging
import warnings

import numpy as np
import onnxruntime
from insightface.app import FaceAnalysis
from insightface.model_zoo.model_zoo import PickableInferenceSession

from cupcam.config import LIMIAR_SIMILARIDADE_ROSTO
from cupcam.persistencia.banco import get_connection

# insightface usa uma API do scikit-image (SimilarityTransform.estimate) marcada
# como deprecated desde a 0.26 — aviso interno da biblioteca, nao do nosso codigo.
warnings.filterwarnings("ignore", category=FutureWarning, module=r"insightface\..*")

logger = logging.getLogger("cupcam")

# Threads do onnxruntime pro reconhecimento facial (medido em 28/09/2026).
#
# Desde que o rosto roda em segundo plano, ele divide a CPU com o loop do video.
# No padrao o onnxruntime usa um thread por nucleo e fica "girando" (spinning)
# esperando trabalho — e rouba justamente a CPU que o YOLO e o desenho precisam.
# Com 4 pessoas na cena, mesmo teste, mesma foto:
#
#   padrao do onnxruntime          24,8 fps no video
#   2 threads, sem spinning        28,3 fps  (o teto so' com YOLO e' 27,9)
#
# E o rosto continuou dando conta de ~1 ciclo por segundo, que e' o ritmo em que
# o main pede. Subir isto so' faz sentido se a chamada ficar lenta numa sala cheia.
THREADS_RECONHECIMENTO_FACIAL = 2


def _criar_sessao_limitada(caminho_modelo, threads):
    opcoes = onnxruntime.SessionOptions()
    opcoes.intra_op_num_threads = threads
    opcoes.inter_op_num_threads = 1
    opcoes.add_session_config_entry("session.intra_op.allow_spinning", "0")
    # PickableInferenceSession e' a mesma classe que o insightface usa por
    # dentro; trocar por uma InferenceSession pura quebraria o pickle dele.
    return PickableInferenceSession(caminho_modelo, sess_options=opcoes, providers=["CPUExecutionProvider"])


def _limitar_threads(app, threads, criar_sessao=_criar_sessao_limitada):
    """Recria as sessoes dos modelos do insightface com `threads` threads.

    O FaceAnalysis nao repassa SessionOptions pro onnxruntime (so' providers),
    entao a unica forma e' trocar `modelo.session` depois do prepare. O mesmo
    arquivo .onnx gera os mesmos nomes de entrada/saida que o modelo leu no
    construtor, entao o resto do objeto continua valido.

    Falha em um modelo mantem a sessao original dele e so' vira aviso: chamada
    mais lenta e' melhor que chamada nenhuma.
    """
    for nome, modelo in getattr(app, "models", {}).items():
        try:
            modelo.session = criar_sessao(modelo.model_file, threads)
        except Exception as erro:
            logger.warning(f"[chamada] nao limitei as threads do modelo '{nome}': {erro!r}")


def _similaridade_cosseno(a, b):
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


def _area_bbox(bbox):
    x1, y1, x2, y2 = bbox
    return (x2 - x1) * (y2 - y1)


class Reconhecedor:
    def __init__(self, turma_id):
        # So detection+recognition: os outros modulos do buffalo_l (landmarks 3D/2D,
        # genero/idade) nunca sao lidos pelo CUPCAM e custavam ~1.2s por rosto na CPU
        # (medido em 11/07/2026 — FPS caia pra ~1 no ciclo de reconhecimento).
        self.app = FaceAnalysis(
            providers=["CPUExecutionProvider"],
            allowed_modules=["detection", "recognition"],
        )
        # det_size 320: deteccao ~4x mais leve que 640 e mesma similaridade nos testes,
        # porque o insightface recebe o recorte da pessoa (rosto proporcionalmente
        # grande), nao o frame inteiro. Revisitar com a C920S na sala real: aluno
        # distante vira recorte pequeno e pode exigir voltar pra (640, 640).
        self.app.prepare(ctx_id=0, det_size=(320, 320))
        _limitar_threads(self.app, THREADS_RECONHECIMENTO_FACIAL)
        self.turma_id = turma_id
        self.roster = self._carregar_roster(turma_id)

    def atualizar_roster(self):
        """Recarrega o roster do banco — pega aluno cadastrado/movido pra turma
        depois que a sessao ja comecou, sem precisar reiniciar o cupcam.main."""
        self.roster = self._carregar_roster(self.turma_id)

    def _carregar_roster(self, turma_id):
        with get_connection() as conn:
            linhas = conn.execute(
                """
                SELECT faces_cadastradas.aluno_ra, faces_cadastradas.embedding
                FROM faces_cadastradas
                JOIN alunos ON alunos.ra = faces_cadastradas.aluno_ra
                WHERE alunos.turma_id = ?
                """,
                (turma_id,),
            ).fetchall()
        return [
            (linha["aluno_ra"], np.frombuffer(linha["embedding"], dtype="float32"))
            for linha in linhas
        ]

    def reconhecer_lote(self, frame, boxes_pessoas):
        """Devolve so o RA (ou None) por pessoa — o contrato antigo, que o resto do
        sistema (marcacao de presenca) usa. E' um atalho pra reconhecer_lote_detalhado:
        quem so quer saber "quem e'" nao precisa carregar similaridade/candidato."""
        return [d["ra"] for d in self.reconhecer_lote_detalhado(frame, boxes_pessoas)]

    def reconhecer_lote_detalhado(self, frame, boxes_pessoas):
        """Versao rica pro painel: alem do RA final, devolve a similaridade do melhor
        rosto e o candidato (o RA mais parecido mesmo abaixo do limiar). E' isso que
        deixa o modo calibracao mostrar numeros reais pra escolher LIMIAR_SIMILARIDADE_ROSTO.

        Cada item (alinhado a boxes_pessoas) e' um dict:
          - sem rosto no recorte (ou recorte vazio): tudo None
          - com rosto: ra_candidato = RA mais parecido, similaridade = essa similaridade,
            ra = ra_candidato so se passou do limiar (senao None). Roster vazio: candidato
            e similaridade tambem None (nao ha com quem comparar).
        """
        detalhes = [
            {"ra": None, "similaridade": None, "ra_candidato": None}
            for _ in boxes_pessoas
        ]

        for i, (x1, y1, x2, y2) in enumerate(boxes_pessoas):
            recorte = frame[y1:y2, x1:x2]
            if recorte.size == 0:
                continue

            rostos = self.app.get(recorte)
            if not rostos:
                continue

            rosto_principal = max(rostos, key=lambda r: _area_bbox(r.bbox))
            embedding = rosto_principal.embedding.astype("float32")
            ra_candidato, similaridade = self._melhor_correspondencia_detalhada(embedding)

            # ra so e' preenchido quando cruza o limiar — comportamento identico ao
            # codigo antigo (> estrito), so que agora tambem expomos o candidato/nota.
            ra = ra_candidato if (similaridade is not None and similaridade > LIMIAR_SIMILARIDADE_ROSTO) else None
            detalhes[i] = {"ra": ra, "similaridade": similaridade, "ra_candidato": ra_candidato}

        return detalhes

    def _melhor_correspondencia_detalhada(self, embedding):
        """Devolve (ra_candidato, similaridade) do rosto mais parecido do roster,
        independente do limiar. Roster vazio -> (None, None): nao ha comparacao possivel.
        A decisao de limiar fica com quem chama, pra este metodo servir tanto o
        reconhecimento normal quanto a exibicao de calibracao."""
        melhor_ra = None
        melhor_similaridade = None

        for ra, embedding_cadastrado in self.roster:
            similaridade = _similaridade_cosseno(embedding, embedding_cadastrado)
            if melhor_similaridade is None or similaridade > melhor_similaridade:
                melhor_similaridade = similaridade
                melhor_ra = ra

        return melhor_ra, melhor_similaridade
