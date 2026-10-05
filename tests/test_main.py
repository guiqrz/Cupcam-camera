import threading
from pathlib import Path

import numpy as np
import pytest

import cupcam.main as m
from cupcam import modos
from cupcam.ia_visao.veredito import Veredito


@pytest.fixture(autouse=True)
def banco_da_sessao_simulado(monkeypatch):
    """Os dois acessos a banco que main() faz logo depois de iniciar_sessao.

    Sem isto, todo teste com turma ativa LIA o cupcam.db real do notebook
    (ler_inicio_da_sessao) e o registro de modo tentava gravar nele -- achado
    em 27/09/2026 pela trava nunca_o_banco_real_do_notebook do conftest.
    autouse, e nao uma linha em cada helper: os testes deste arquivo montam os
    dubles do banco por pelo menos tres caminhos diferentes (_mockar_banco,
    _preparar_ciclo_com_modo e mocks soltos), e um helper esquecido voltaria a
    tocar o banco real. Teste que confere o registro de modo troca
    registrar_modo de novo, e o monkeypatch dele vence este.
    """
    monkeypatch.setattr(m, "ler_inicio_da_sessao", lambda sessao_id: "2026-09-27 10:00:00")
    monkeypatch.setattr(m, "registrar_modo", lambda sessao_id, modo: None)


@pytest.fixture(autouse=True)
def processamento_em_fila(monkeypatch):
    """Pose, rosto e leitura da camera rodam no proprio loop, sem thread.

    Os testes deste arquivo contam O QUE aconteceu em CADA frame (pose no frame
    1, 4, 7; RA no 2o frame...). Com threads o resultado chegaria "alguns frames
    depois", conforme o agendador do SO. O caminho em thread tem os testes
    proprios em test_concorrencia.py, test_leitor_continuo.py e no teste de
    integracao `test_em_segundo_plano_*` no fim deste arquivo, que liga isto.
    """
    monkeypatch.setattr(m, "PROCESSAMENTO_EM_SEGUNDO_PLANO", False)


def test_formatar_resultado_sem_pessoas():
    resultado = {
        "total_amostras": 0,
        "frames_processados": 5,
        "media_pessoas_por_frame": 0.0,
        "percentuais": {},
    }
    assert m._formatar_resultado(resultado) == "Turma: nenhuma pessoa detectada nos ultimos 5s"


def test_formatar_resultado_inclui_desatencao_total():
    resultado = {
        "total_amostras": 10,
        "frames_processados": 5,
        "media_pessoas_por_frame": 2.0,
        "percentuais": {"atento": 0.6, "desatento": 0.3, "usando_celular": 0.1},
    }
    texto = m._formatar_resultado(resultado)
    assert "atento 60%" in texto
    assert "Desatencao total: 40%" in texto  # desatento + usando_celular


def test_turma_escolhida_sem_env_devolve_none(monkeypatch):
    monkeypatch.delenv("CUPCAM_TURMA_ID", raising=False)
    assert m._turma_escolhida() is None


def test_turma_escolhida_env_invalido_devolve_none(monkeypatch):
    monkeypatch.setenv("CUPCAM_TURMA_ID", "abc")
    assert m._turma_escolhida() is None


def test_turma_escolhida_env_vazio_devolve_none(monkeypatch):
    monkeypatch.setenv("CUPCAM_TURMA_ID", "   ")
    assert m._turma_escolhida() is None


def test_turma_escolhida_id_existente_devolve_a_turma(banco_temporario, monkeypatch):
    from cupcam.persistencia import banco

    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)",
            ("3B - Historia", "sala_32A"),
        )
        turma_id = cursor.lastrowid

    monkeypatch.setenv("CUPCAM_TURMA_ID", str(turma_id))
    turma = m._turma_escolhida()
    assert turma is not None
    assert turma["nome"] == "3B - Historia"


def test_turma_escolhida_id_inexistente_devolve_none(banco_temporario, monkeypatch):
    monkeypatch.setenv("CUPCAM_TURMA_ID", "9999")
    assert m._turma_escolhida() is None


class CameraFalsa:
    def __init__(self, frames=None):
        self._frames = list(frames) if frames is not None else []
        self.liberada = False

    def ler_frame(self):
        if self._frames:
            return self._frames.pop(0)
        return None

    def liberar(self):
        self.liberada = True


class ExtratorFalso:
    def __init__(self):
        self.liberado = False

    def extrair(self, frame, boxes):
        return []

    def liberar(self):
        self.liberado = True


class DetectorFalso:
    def detectar_pessoas_e_celulares(self, frame):
        return [], []


class ClassificadorFalso:
    def classificar_lote(self, landmarks):
        return []


class AgregadorFalso:
    def adicionar(self, rotulos):
        pass

    def calcular_se_pronto(self):
        return None

    def reiniciar(self):
        """O main zera a janela na troca de modo (ver cupcam/modos.py)."""


class MQTTFalso:
    """Substitui CupcamMQTT nos testes — nunca deve tocar rede de verdade."""

    def __init__(self, conectado=True):
        self._conectado_ao_chamar_conectar = conectado
        self.conectou = False
        self.publicacoes = []  # lista de (tipo, dados, retain)
        self.desconectou = False

    def conectar(self):
        self.conectou = True
        return self._conectado_ao_chamar_conectar

    def publicar(self, tipo, dados, retain=False):
        self.publicacoes.append((tipo, dados, retain))

    def desconectar(self):
        self.desconectou = True


class PainelFalso:
    """Substitui o Painel nos testes — registra as chamadas de desenhar (guardando
    os dicts `dados`) sem abrir janela de verdade. Cada instancia lembra os args do
    construtor, pra os testes checarem o contexto (turma/sessao) passado."""

    instancias = []  # todas as instancias criadas na sessao de teste corrente

    def __init__(self, sala_id, nome_turma=None, sessao_id=None):
        self.sala_id = sala_id
        self.nome_turma = nome_turma
        self.sessao_id = sessao_id
        self.chamadas_desenhar = []  # lista dos dicts `dados` recebidos
        self.fechou = False
        self.pedir_saida = False  # se True, desenhar() devolve True (simula tecla 'q')
        self.pedidos_ia = []  # um bool por desenhar(): True simula a tecla i naquele frame
        PainelFalso.instancias.append(self)

    def consumir_pedido_ia(self):
        return self.pedidos_ia.pop(0) if self.pedidos_ia else False

    def desenhar(self, frame, dados):
        self.chamadas_desenhar.append(dados)
        return self.pedir_saida

    def fechar(self):
        self.fechou = True


def _mockar_painel(monkeypatch, pedir_saida=False, pedidos_ia=None):
    """Faz m.Painel construir PainelFalsos e devolve a lista de instancias criadas.

    pedir_saida controla se o painel vai pedir pra sair no primeiro desenhar()
    (simula a tecla 'q')."""
    PainelFalso.instancias = []

    def construir(sala_id, nome_turma=None, sessao_id=None):
        painel = PainelFalso(sala_id, nome_turma=nome_turma, sessao_id=sessao_id)
        painel.pedir_saida = pedir_saida
        painel.pedidos_ia = list(pedidos_ia or [])
        return painel

    monkeypatch.setattr(m, "Painel", construir)
    return PainelFalso.instancias


def _mockar_banco(monkeypatch, turma=None, sessao_id=1, aula_id=99):
    """Por padrao simula 'nenhuma aula em curso' — testes que nao mexem com
    chamada nao precisam se preocupar com Reconhecedor nem com o banco real.

    `turma` aqui representa a turma da AULA encontrada (nao selecao manual):
    o main busca a aula em curso via buscar_aula_atual, entao simulamos essa
    funcao devolvendo uma Row-like com as colunas que ela realmente tem
    (aula_id/turma_id/turma_nome/sala_id) montada a partir do dict de turma
    passado pelo teste. `aula_id` deixa o teste conferir que ele chega em
    iniciar_sessao sem precisar repetir o valor toda vez.
    """
    monkeypatch.setattr(m, "inicializar_banco", lambda: None)
    aula = (
        {
            "aula_id": aula_id,
            "turma_id": turma["id"],
            "turma_nome": turma["nome"],
            "sala_id": turma.get("sala_id"),
        }
        if turma is not None
        else None
    )
    monkeypatch.setattr(m, "buscar_aula_atual", lambda sala_id: aula)
    monkeypatch.setattr(m, "buscar_turma_por_id", lambda turma_id: turma)
    monkeypatch.setattr(
        m, "iniciar_sessao", lambda turma_id, aula_id=None, professor_id=None: sessao_id
    )
    monkeypatch.setattr(m, "encerrar_sessao", lambda sessao_id: None)
    monkeypatch.setattr(m, "marcar_presenca", lambda sessao_id, ra: None)
    monkeypatch.setattr(m, "registrar_engajamento", lambda sala_id, media, percentuais: None)
    # Fase 8: sem isso, os testes com turma ativa tentariam gerar insight de
    # verdade num banco inexistente ao encerrar a sessao. Por padrao devolve
    # uma lista de tipos vazia — quem quiser inspecionar a chamada troca depois.
    monkeypatch.setattr(m, "gerar_insights_da_sessao", lambda sessao_id: [])
    # Modo Lousa: a limpeza dos 60 dias roda no inicio de toda sessao, e
    # registrar_lousa e' o que grava a foto do quadro. Nenhum dos dois pode
    # tocar banco de verdade num teste que so' queria simular a captura.
    monkeypatch.setattr(m, "apagar_lousas_expiradas", lambda: 0)
    monkeypatch.setattr(m, "registrar_lousa", lambda sessao_id, imagem: 1)


def _mockar_mqtt(monkeypatch, conectado=True):
    """Substitui CupcamMQTT por um fake e devolve a instancia pra inspecionar publicacoes."""
    mqtt_falso = MQTTFalso(conectado=conectado)
    monkeypatch.setattr(m, "CupcamMQTT", lambda: mqtt_falso)
    return mqtt_falso


def test_camera_e_liberada_mesmo_se_detector_falhar_na_inicializacao(monkeypatch):
    camera = CameraFalsa()
    monkeypatch.setattr(m, "Camera", lambda: camera)

    def detector_quebrado():
        raise RuntimeError("modelo YOLO corrompido (simulado)")

    monkeypatch.setattr(m, "Detector", detector_quebrado)

    with pytest.raises(RuntimeError, match="modelo YOLO corrompido"):
        m.main()

    assert camera.liberada is True


def test_encerramento_normal_libera_camera_e_extrator(monkeypatch):
    camera = CameraFalsa(frames=[])  # ler_frame() ja devolve None na primeira chamada
    extrator = ExtratorFalso()

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    mqtt_falso = _mockar_mqtt(monkeypatch)

    m.main()

    assert camera.liberada is True
    assert extrator.liberado is True
    assert mqtt_falso.conectou is True
    assert mqtt_falso.desconectou is True


def test_ctrl_c_e_tratado_de_forma_limpa(monkeypatch, capsys):
    camera = CameraFalsa(frames=["frame_falso"])  # 1 frame valido, depois simula Ctrl+C
    extrator = ExtratorFalso()

    def ler_frame_com_interrupcao():
        if camera._frames:
            return camera._frames.pop(0)
        raise KeyboardInterrupt

    camera.ler_frame = ler_frame_com_interrupcao

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    _mockar_mqtt(monkeypatch)

    m.main()  # nao deve propagar o KeyboardInterrupt

    assert camera.liberada is True
    assert extrator.liberado is True
    assert "Encerrando" in capsys.readouterr().out


def test_sem_turma_agendada_nao_ativa_chamada(monkeypatch, capsys):
    camera = CameraFalsa(frames=[])
    extrator = ExtratorFalso()

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)

    chamadas_reconhecedor = []
    monkeypatch.setattr(m, "Reconhecedor", lambda turma_id: chamadas_reconhecedor.append(turma_id))
    _mockar_banco(monkeypatch, turma=None)
    mqtt_falso = _mockar_mqtt(monkeypatch)

    m.main()

    assert chamadas_reconhecedor == []  # Reconhecedor nunca deveria ser instanciado
    assert "chamada automatica desativada" in capsys.readouterr().out
    assert not any(tipo == "sessao" for tipo, _, _ in mqtt_falso.publicacoes)


def test_turma_ativa_marca_presenca_uma_vez_por_aluno(monkeypatch, capsys, relogio):
    camera = CameraFalsa(frames=["frame1", "frame2"])
    extrator = ExtratorFalso()

    class DetectorComPessoa:
        def detectar_pessoas_e_celulares(self, frame):
            return [(0, 0, 10, 10)], []

    class ReconhecedorFalso:
        def __init__(self, turma_id):
            self.turma_id = turma_id
            self.roster = [("32TB-01", None), ("32TB-02", None)]

        def atualizar_roster(self):
            pass

        def reconhecer_lote_detalhado(self, frame, boxes):
            # sempre reconhece o mesmo aluno
            return [{"ra": "32TB-01", "similaridade": 0.9, "ra_candidato": "32TB-01"}]

    presencas_marcadas = []
    chamadas_iniciar_sessao = []

    # Avanca o relogio 2s a cada frame lido, garantindo que o throttle de
    # reconhecimento (ATUALIZACAO_AGREGACAO_SEGUNDOS) libere nos dois frames.
    frames_originais = list(camera._frames)

    def ler_frame_avancando_relogio():
        if frames_originais:
            frames_originais.pop(0)
            relogio["agora"] += 2.0
            return "frame"
        return None

    camera.ler_frame = ler_frame_avancando_relogio

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorComPessoa)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    monkeypatch.setattr(m, "Reconhecedor", ReconhecedorFalso)
    monkeypatch.setattr(
        m, "marcar_presenca", lambda sessao_id, ra: presencas_marcadas.append((sessao_id, ra))
    )
    monkeypatch.setattr(m, "inicializar_banco", lambda: None)
    # buscar_aula_atual devolve a Row da AULA (nao da turma) — a selecao
    # automatica passa a resolver a aula em curso e usar a turma dela.
    monkeypatch.setattr(
        m,
        "buscar_aula_atual",
        lambda sala_id: {"aula_id": 42, "turma_id": 1, "turma_nome": "32TB - Biologia", "sala_id": sala_id},
    )
    monkeypatch.setattr(
        m, "buscar_turma_por_id", lambda turma_id: {"id": 1, "nome": "32TB - Biologia", "sala_id": None}
    )

    def iniciar_sessao_falso(turma_id, aula_id=None, professor_id=None):
        chamadas_iniciar_sessao.append((turma_id, aula_id))
        return 7

    monkeypatch.setattr(m, "iniciar_sessao", iniciar_sessao_falso)
    monkeypatch.setattr(m, "encerrar_sessao", lambda sessao_id: None)
    monkeypatch.setattr(m, "gerar_insights_da_sessao", lambda sessao_id: [])
    mqtt_falso = _mockar_mqtt(monkeypatch)

    m.main()

    # A aula em curso (aula_id 42) tem que chegar em iniciar_sessao — e' assim
    # que a sessao fica sabendo de qual aula ela veio.
    assert chamadas_iniciar_sessao == [(1, 42)]
    assert presencas_marcadas == [(7, "32TB-01")]  # so marcou uma vez, mesmo com 2 frames
    assert "presenca confirmada: 32TB-01" in capsys.readouterr().out

    publicacoes_chamada = [dados for tipo, dados, _ in mqtt_falso.publicacoes if tipo == "chamada"]
    assert len(publicacoes_chamada) == 2  # uma por frame, throttle liberou nos dois
    assert publicacoes_chamada[-1]["total_detectados"] == 1
    assert publicacoes_chamada[-1]["total_esperado"] == 2  # len(roster)

    eventos_sessao = [dados for tipo, dados, _ in mqtt_falso.publicacoes if tipo == "sessao"]
    assert eventos_sessao[0]["evento"] == "inicio"
    assert eventos_sessao[-1]["evento"] == "fim"


def test_celular_detectado_publica_evento_mqtt_sem_identificar_pessoa(monkeypatch):
    camera = CameraFalsa(frames=["frame1"])
    extrator = ExtratorFalso()

    class DetectorComCelular:
        def detectar_pessoas_e_celulares(self, frame):
            return [(0, 0, 10, 10)], [(20, 20, 40, 40)]

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorComCelular)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    mqtt_falso = _mockar_mqtt(monkeypatch)

    m.main()

    eventos = [dados for tipo, dados, _ in mqtt_falso.publicacoes if tipo == "eventos"]
    assert len(eventos) == 1
    assert eventos[0]["tipo"] == "celular_detectado"
    assert eventos[0]["quantidade"] == 1
    assert "ra" not in eventos[0] and "aluno" not in eventos[0]  # nunca identifica ninguem


def test_celular_continuo_publica_so_na_transicao_nao_a_cada_frame(monkeypatch):
    camera = CameraFalsa(frames=["frame1", "frame2", "frame3", "frame4"])
    extrator = ExtratorFalso()

    class DetectorCelularApareceEDesaparece:
        def __init__(self):
            self._chamadas = 0

        def detectar_pessoas_e_celulares(self, frame):
            self._chamadas += 1
            if self._chamadas <= 3:  # celular presente nos 3 primeiros frames
                return [], [(20, 20, 40, 40)]
            return [], []  # some no 4o frame

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorCelularApareceEDesaparece)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    mqtt_falso = _mockar_mqtt(monkeypatch)

    m.main()

    eventos = [dados for tipo, dados, _ in mqtt_falso.publicacoes if tipo == "eventos"]
    assert len(eventos) == 2  # so na aparicao (frame 1) e no sumico (frame 4), nao 3x
    assert eventos[0]["tipo"] == "celular_detectado"
    assert eventos[1]["tipo"] == "celular_removido"


def test_resultado_pronto_grava_engajamento_e_publica_mqtt(monkeypatch):
    camera = CameraFalsa(frames=["frame1"])
    extrator = ExtratorFalso()

    resultado_fixo = {
        "total_amostras": 4,
        "frames_processados": 2,
        "media_pessoas_por_frame": 2.0,
        "percentuais": {"atento": 0.75, "desatento": 0.25},
    }

    class AgregadorComResultado:
        def adicionar(self, rotulos):
            pass

        def calcular_se_pronto(self):
            return resultado_fixo

    registros_engajamento = []

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorComResultado)
    _mockar_banco(monkeypatch)
    monkeypatch.setattr(
        m,
        "registrar_engajamento",
        lambda sala_id, media, percentuais: registros_engajamento.append((sala_id, media, percentuais)),
    )
    mqtt_falso = _mockar_mqtt(monkeypatch)

    m.main()

    assert registros_engajamento == [("sala_32A", 2.0, {"atento": 0.75, "desatento": 0.25})]

    publicacoes_engajamento = [dados for tipo, dados, _ in mqtt_falso.publicacoes if tipo == "engajamento"]
    assert len(publicacoes_engajamento) == 1
    assert publicacoes_engajamento[0]["media_pessoas_por_frame"] == 2.0
    assert publicacoes_engajamento[0]["percentuais"] == {"atento": 0.75, "desatento": 0.25}


def test_engajamento_gravado_na_sala_da_turma_ativa(monkeypatch):
    """Turma de outra sala (ex.: escolhida a mao pra apresentar) -> engajamento
    e' gravado na sala DELA, nao na fixa do config. Sem isso, os insights (que
    buscam engajamento pela sala da sessao) viriam vazios ('Sem dados')."""
    camera = CameraFalsa(frames=["frame1"])
    extrator = ExtratorFalso()

    resultado_fixo = {
        "total_amostras": 4,
        "frames_processados": 2,
        "media_pessoas_por_frame": 2.0,
        "percentuais": {"atento": 0.75, "desatento": 0.25},
    }

    class AgregadorComResultado:
        def adicionar(self, rotulos):
            pass

        def calcular_se_pronto(self):
            return resultado_fixo

    registros_engajamento = []

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorComResultado)
    # Reconhecedor minimo: turma ativa exige um, mas este teste so' checa a sala
    # do engajamento, entao um roster vazio basta (ninguem a reconhecer).
    class ReconhecedorMinimo:
        def __init__(self, turma_id):
            self.roster = []

        def atualizar_roster(self):
            pass

        def reconhecer_lote_detalhado(self, frame, boxes):
            return []

    # Turma ativa numa sala DIFERENTE da fixa do config (sala_32A).
    turma_outra_sala = {"id": 7, "nome": "12A", "sala_id": "sala_12A"}
    _mockar_banco(monkeypatch, turma=turma_outra_sala)
    monkeypatch.setattr(m, "Reconhecedor", ReconhecedorMinimo)
    # Sem painel: este teste checa so' a sala do engajamento, nao a visualizacao.
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", False)
    monkeypatch.setattr(
        m,
        "registrar_engajamento",
        lambda sala_id, media, percentuais: registros_engajamento.append(sala_id),
    )
    _mockar_mqtt(monkeypatch)

    m.main()

    assert registros_engajamento == ["sala_12A"]


def test_mqtt_indisponivel_nao_impede_funcionamento(monkeypatch, capsys):
    """Broker ausente: main() roda normalmente, so avisa no terminal."""
    camera = CameraFalsa(frames=[])
    extrator = ExtratorFalso()

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    _mockar_mqtt(monkeypatch, conectado=False)

    m.main()  # nao deve lancar excecao

    assert "MQTT indisponivel" in capsys.readouterr().out
    assert camera.liberada is True


def test_falha_isolada_em_um_frame_nao_derruba_a_sessao(monkeypatch, capsys):
    """Erro nao previsto processando 1 frame nao pode parar a sessao inteira (Fase 6)."""
    camera = CameraFalsa(frames=["frame1", "frame2"])
    extrator = ExtratorFalso()

    class DetectorFalhaNoPrimeiroFrame:
        def __init__(self):
            self._chamadas = 0

        def detectar_pessoas_e_celulares(self, frame):
            self._chamadas += 1
            if self._chamadas == 1:
                raise RuntimeError("falha simulada no YOLO")
            return [], []

    resultado_fixo = {
        "total_amostras": 1,
        "frames_processados": 1,
        "media_pessoas_por_frame": 1.0,
        "percentuais": {"atento": 1.0},
    }

    class AgregadorComResultado:
        def adicionar(self, rotulos):
            pass

        def calcular_se_pronto(self):
            return resultado_fixo

    registros_engajamento = []

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalhaNoPrimeiroFrame)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorComResultado)
    _mockar_banco(monkeypatch)
    monkeypatch.setattr(
        m,
        "registrar_engajamento",
        lambda sala_id, media, percentuais: registros_engajamento.append((sala_id, media, percentuais)),
    )
    _mockar_mqtt(monkeypatch)

    m.main()  # nao deve propagar o RuntimeError do primeiro frame

    saida = capsys.readouterr().out
    assert "[erro] falha ao processar frame" in saida
    assert "falha simulada no YOLO" in saida

    # frame 2 processou normalmente, apesar do frame 1 ter falhado
    assert registros_engajamento == [("sala_32A", 1.0, {"atento": 1.0})]
    assert camera.liberada is True
    assert extrator.liberado is True


def test_debug_desativado_nao_instancia_painel(monkeypatch):
    camera = CameraFalsa(frames=["frame1"])
    extrator = ExtratorFalso()

    class DetectorComPessoa:
        def detectar_pessoas_e_celulares(self, frame):
            return [(0, 0, 10, 10)], []

    instancias = _mockar_painel(monkeypatch)
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", False)
    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorComPessoa)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    _mockar_mqtt(monkeypatch)

    m.main()

    assert instancias == []  # sem debug, o Painel nunca e' criado


def test_debug_ativado_desenha_com_dados_de_pessoa_celular_e_rotulo(monkeypatch):
    camera = CameraFalsa(frames=["frame1"])
    extrator = ExtratorFalso()

    class DetectorComPessoaECelular:
        def detectar_pessoas_e_celulares(self, frame):
            return [(0, 0, 10, 10)], [(20, 20, 30, 30)]

    class ClassificadorAtento:
        def classificar_lote(self, landmarks):
            return ["atento"]

    instancias = _mockar_painel(monkeypatch)
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", True)
    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorComPessoaECelular)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorAtento)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    _mockar_mqtt(monkeypatch)

    m.main()

    assert len(instancias) == 1
    painel = instancias[0]
    assert painel.fechou is True

    # main() deve passar boxes/rotulos/celulares corretos pro painel desenhar.
    dados = painel.chamadas_desenhar[0]
    assert dados["boxes"] == [(0, 0, 10, 10)]
    assert dados["rotulos"] == ["atento"]
    assert dados["boxes_celulares"] == [(20, 20, 30, 30)]
    assert dados["modo_calibracao"] == m.MODO_CALIBRACAO


def test_debug_tecla_q_encerra_o_loop_antes_da_camera_esgotar(monkeypatch):
    camera = CameraFalsa(frames=["frame1", "frame2", "frame3"])
    extrator = ExtratorFalso()

    instancias = _mockar_painel(monkeypatch, pedir_saida=True)
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", True)
    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    _mockar_mqtt(monkeypatch)

    m.main()

    assert len(camera._frames) == 2  # so consumiu 1 frame antes de sair pela tecla 'q'
    assert camera.liberada is True
    assert instancias[0].fechou is True


def test_debug_identidade_so_aparece_no_frame_em_que_reconhecimento_rodou(monkeypatch, relogio):
    camera = CameraFalsa(frames=["frame1", "frame2"])
    extrator = ExtratorFalso()

    class DetectorComPessoa:
        def detectar_pessoas_e_celulares(self, frame):
            return [(0, 0, 10, 10)], []

    class ReconhecedorFalso:
        def __init__(self, turma_id):
            self.roster = [("32TB-01", None)]
            self._chamadas = 0

        def atualizar_roster(self):
            pass

        def reconhecer_lote_detalhado(self, frame, boxes):
            self._chamadas += 1
            return [{"ra": "32TB-01", "similaridade": 0.9, "ra_candidato": "32TB-01"}]

    # 1o frame: relogio nao avancou o suficiente pro throttle (fica em 0), reconhecimento
    # nao roda -> reconhecimentos None. 2o frame: relogio avanca 2s, throttle libera.
    frames = ["frame1", "frame2"]

    def ler_frame_avancando_relogio():
        if not frames:
            return None
        frames.pop(0)
        # so' avanca a partir do 2o frame, pra o 1o cair no None (throttle nao liberou)
        if len(frames) == 0:
            relogio["agora"] += 2.0
        return "frame"

    camera.ler_frame = ler_frame_avancando_relogio

    instancias = _mockar_painel(monkeypatch)
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", True)
    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorComPessoa)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    monkeypatch.setattr(m, "Reconhecedor", ReconhecedorFalso)
    monkeypatch.setattr(m, "inicializar_banco", lambda: None)
    monkeypatch.setattr(
        m,
        "buscar_aula_atual",
        lambda sala_id: {"aula_id": 42, "turma_id": 1, "turma_nome": "32TB - Biologia", "sala_id": sala_id},
    )
    monkeypatch.setattr(
        m, "buscar_turma_por_id", lambda turma_id: {"id": 1, "nome": "32TB - Biologia", "sala_id": None}
    )
    monkeypatch.setattr(m, "iniciar_sessao", lambda turma_id, aula_id=None, professor_id=None: 7)
    monkeypatch.setattr(m, "encerrar_sessao", lambda sessao_id: None)
    monkeypatch.setattr(m, "marcar_presenca", lambda sessao_id, ra: None)
    monkeypatch.setattr(m, "registrar_engajamento", lambda sala_id, media, percentuais: None)
    monkeypatch.setattr(m, "gerar_insights_da_sessao", lambda sessao_id: [])
    _mockar_mqtt(monkeypatch)

    m.main()

    chamadas = instancias[0].chamadas_desenhar
    assert len(chamadas) == 2
    # 1o frame: throttle nao liberou (relogio ainda em 0) -> reconhecimentos None
    assert chamadas[0]["reconhecimentos"] is None
    # 2o frame: throttle liberou -> lista detalhada com o RA reconhecido
    assert chamadas[1]["reconhecimentos"] == [
        {"ra": "32TB-01", "similaridade": 0.9, "ra_candidato": "32TB-01"}
    ]


def test_roster_e_atualizado_a_cada_ciclo_de_reconhecimento(monkeypatch, relogio):
    """Fase 6: o loop chama atualizar_roster() antes de cada reconhecimento, pra
    pegar aluno cadastrado/movido pra turma no meio da aula sem reiniciar o main."""
    camera = CameraFalsa(frames=["frame1", "frame2"])
    extrator = ExtratorFalso()

    class DetectorComPessoa:
        def detectar_pessoas_e_celulares(self, frame):
            return [(0, 0, 10, 10)], []

    class ReconhecedorFalso:
        def __init__(self, turma_id):
            self.roster = [("32TB-01", None)]
            self.atualizacoes = 0

        def atualizar_roster(self):
            self.atualizacoes += 1

        def reconhecer_lote_detalhado(self, frame, boxes):
            return [{"ra": None, "similaridade": None, "ra_candidato": None}]

    instancias = []

    def construir_reconhecedor(turma_id):
        instancia = ReconhecedorFalso(turma_id)
        instancias.append(instancia)
        return instancia

    def ler_frame_avancando_relogio():
        if camera._frames:
            relogio["agora"] += 2.0  # garante que o throttle libera nos dois frames
            return camera._frames.pop(0)
        return None

    camera.ler_frame = ler_frame_avancando_relogio

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorComPessoa)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    monkeypatch.setattr(m, "Reconhecedor", construir_reconhecedor)
    _mockar_banco(monkeypatch, turma={"id": 1, "nome": "32TB - Biologia"})
    _mockar_mqtt(monkeypatch)

    m.main()

    assert instancias[0].atualizacoes == 2  # uma vez por frame processado


def test_log_persistente_grava_mensagens_no_arquivo(monkeypatch):
    """Fase 6: alem do terminal, as mensagens tambem vao pro arquivo de log persistente
    (cupcam.log em producao — aqui, o caminho temporario da fixture log_isolado)."""
    camera = CameraFalsa(frames=[])
    extrator = ExtratorFalso()

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch, turma=None)
    _mockar_mqtt(monkeypatch, conectado=False)

    m.main()

    conteudo_log = Path(m.LOG_PATH).read_text(encoding="utf-8")
    assert "MQTT indisponivel" in conteudo_log
    assert "chamada automatica desativada" in conteudo_log


def test_debug_celular_nao_polui_o_log_persistente(monkeypatch):
    """[debug celular] roda em nivel DEBUG — nao deve aparecer no arquivo (nivel INFO),
    senao um celular parado na mesa enche o log rapido (ate 15 linhas/segundo)."""
    camera = CameraFalsa(frames=["frame1"])
    extrator = ExtratorFalso()

    class DetectorComCelular:
        def detectar_pessoas_e_celulares(self, frame):
            return [], [(20, 20, 40, 40)]

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorComCelular)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    _mockar_mqtt(monkeypatch)

    m.main()

    conteudo_log = Path(m.LOG_PATH).read_text(encoding="utf-8")
    assert "[debug celular]" not in conteudo_log


def test_quatro_alunos_sao_classificados_marcados_e_exibidos(monkeypatch, relogio):
    """Fase 8: cenario-alvo do projeto — 4 alunos no mesmo frame. O loop precisa
    classificar os 4, marcar presenca de todos os reconhecidos (aqui 3 de 4 — um
    rosto nao detectado, cenario realista) e entregar as 4 caixas pro painel; a
    chamada via MQTT reporta a contagem agregada certa, nunca RA individual."""
    camera = CameraFalsa(frames=["frame1"])
    extrator = ExtratorFalso()

    quatro_boxes = [(0, 0, 10, 10), (20, 0, 30, 10), (40, 0, 50, 10), (60, 0, 70, 10)]

    class DetectorComQuatroPessoas:
        def detectar_pessoas_e_celulares(self, frame):
            return list(quatro_boxes), []

    class ClassificadorQuatro:
        def classificar_lote(self, landmarks):
            return ["atento", "desatento", "usando_celular", "atento"]

    class ReconhecedorQuatro:
        def __init__(self, turma_id):
            self.roster = [("32TB-01", None), ("32TB-02", None), ("32TB-03", None), ("32TB-04", None)]

        def atualizar_roster(self):
            pass

        def reconhecer_lote_detalhado(self, frame, boxes):
            return [
                {"ra": "32TB-01", "similaridade": 0.8, "ra_candidato": "32TB-01"},
                {"ra": "32TB-02", "similaridade": 0.7, "ra_candidato": "32TB-02"},
                {"ra": None, "similaridade": None, "ra_candidato": None},
                {"ra": "32TB-04", "similaridade": 0.9, "ra_candidato": "32TB-04"},
            ]

    def ler_frame_avancando_relogio():
        if camera._frames:
            relogio["agora"] += 2.0  # libera o throttle do reconhecimento
            return camera._frames.pop(0)
        return None

    camera.ler_frame = ler_frame_avancando_relogio

    presencas = []
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", True)
    paineis = _mockar_painel(monkeypatch)
    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorComQuatroPessoas)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorQuatro)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    monkeypatch.setattr(m, "Reconhecedor", ReconhecedorQuatro)
    _mockar_banco(monkeypatch, turma={"id": 1, "nome": "32TB - Biologia"})
    monkeypatch.setattr(m, "marcar_presenca", lambda sessao_id, ra: presencas.append(ra))
    mqtt_falso = _mockar_mqtt(monkeypatch)

    m.main()

    assert sorted(presencas) == ["32TB-01", "32TB-02", "32TB-04"]

    publicacoes_chamada = [dados for tipo, dados, _ in mqtt_falso.publicacoes if tipo == "chamada"]
    assert publicacoes_chamada[-1]["total_detectados"] == 3
    assert publicacoes_chamada[-1]["total_esperado"] == 4
    assert all("ra" not in dados for dados in publicacoes_chamada)  # MQTT nunca leva RA

    dados_painel = paineis[0].chamadas_desenhar[0]
    assert len(dados_painel["boxes"]) == 4
    assert dados_painel["rotulos"] == ["atento", "desatento", "usando_celular", "atento"]
    assert dados_painel["ras_presentes"] == {"32TB-01", "32TB-02", "32TB-04"}
    assert dados_painel["total_esperado"] == 4


def test_preparar_banco_sobe_pendentes_antes_de_descer(monkeypatch):
    """Descer primeiro apagaria do notebook uma aula que ainda nao subiu (spec, secao 5)."""
    ordem = []
    monkeypatch.setattr(m, "subir_sem_falhar", lambda *a: ordem.append("subir") or {})
    monkeypatch.setattr(m, "descer_sem_falhar", lambda: ordem.append("descer") or True)

    m._preparar_banco_da_aula()

    assert ordem == ["subir", "descer"]


@pytest.mark.parametrize("resultado, esperado", [(True, False), (None, False), (False, True)])
def test_cadastro_so_fica_desatualizado_quando_a_descida_falha(monkeypatch, resultado, esperado):
    monkeypatch.setattr(m, "subir_sem_falhar", lambda *a: {})
    monkeypatch.setattr(m, "descer_sem_falhar", lambda: resultado)

    assert m._preparar_banco_da_aula() is esperado


def test_subida_falhando_nao_desce(monkeypatch):
    """Descer sem ter subido trocaria conteudo local nao enviado pela copia velha da nuvem."""
    desceu = []
    monkeypatch.setattr(m, "subir_sem_falhar", lambda *a: None)
    monkeypatch.setattr(m, "descer_sem_falhar", lambda: desceu.append(True) or True)
    monkeypatch.setattr(m, "ha_nuvem", lambda: True)

    assert m._preparar_banco_da_aula() is True
    assert desceu == []


def test_sem_nuvem_nao_avisa_nem_desce(monkeypatch):
    monkeypatch.setattr(m, "subir_sem_falhar", lambda *a: None)
    monkeypatch.setattr(m, "descer_sem_falhar", lambda: pytest.fail("nao devia descer"))
    monkeypatch.setattr(m, "ha_nuvem", lambda: False)

    assert m._preparar_banco_da_aula() is False


def test_aviso_de_cadastro_chega_no_estado_ao_vivo(monkeypatch, relogio):
    _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modos.AULA)
    monkeypatch.setattr(m, "_preparar_banco_da_aula", lambda: True)
    avisos = []
    montar_real = m.montar_estado

    def montar_espionado(**kwargs):
        avisos.append(kwargs["cadastro_desatualizado"])
        return montar_real(**kwargs)

    monkeypatch.setattr(m, "montar_estado", montar_espionado)
    monkeypatch.setattr(m, "escrever_estado", lambda caminho, estado: None)

    m.main()

    assert avisos and all(avisos)


def test_fim_da_aula_sobe_a_sessao(monkeypatch):
    camera = CameraFalsa(frames=[])
    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: ExtratorFalso())
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    monkeypatch.setattr(m, "Reconhecedor", lambda turma_id: None)
    _mockar_banco(monkeypatch, turma={"id": 1, "nome": "32TB - Biologia"}, sessao_id=7)
    _mockar_mqtt(monkeypatch)
    subidas = []
    monkeypatch.setattr(m, "subir_sem_falhar", lambda sessao_ids=None: subidas.append(sessao_ids) or {})
    monkeypatch.setattr(m, "descer_sem_falhar", lambda: True)

    m.main()

    assert [7] in subidas


def test_encerrar_sessao_gera_insights(monkeypatch):
    """Fase 8: ao encerrar uma sessao ativa, main() chama gerar_insights_da_sessao."""
    camera = CameraFalsa(frames=[])
    extrator = ExtratorFalso()

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    monkeypatch.setattr(m, "Reconhecedor", lambda turma_id: None)

    insights_chamados = []
    # Turma ativa -> sessao_id 7 -> encerra e deve gerar insight.
    _mockar_banco(monkeypatch, turma={"id": 1, "nome": "32TB - Biologia"}, sessao_id=7)
    monkeypatch.setattr(
        m,
        "gerar_insights_da_sessao",
        lambda sessao_id: insights_chamados.append(sessao_id) or ["resumo_sessao"],
    )
    _mockar_mqtt(monkeypatch)

    m.main()

    assert insights_chamados == [7]


def test_encerrar_remove_arquivo_de_estado(tmp_path, monkeypatch):
    """O finally do main limpa o estado_camera.json (sinaliza camera parada)."""
    caminho = tmp_path / "estado_camera.json"
    caminho.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(m, "ESTADO_CAMERA_PATH", str(caminho))

    m.limpar_estado_camera()

    assert not caminho.exists()


def test_limpar_estado_nao_estoura_se_arquivo_ausente(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "ESTADO_CAMERA_PATH", str(tmp_path / "nao_existe.json"))
    m.limpar_estado_camera()  # nao deve levantar


def test_falha_ao_gerar_insights_nao_impede_liberar_recursos(monkeypatch, capsys):
    """Fase 8: se gerar_insights_da_sessao levantar, a camera/extrator/MQTT ainda
    precisam ser liberados — insight quebrado nunca derruba o encerramento limpo."""
    camera = CameraFalsa(frames=[])
    extrator = ExtratorFalso()

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    monkeypatch.setattr(m, "Reconhecedor", lambda turma_id: None)

    _mockar_banco(monkeypatch, turma={"id": 1, "nome": "32TB - Biologia"}, sessao_id=7)

    def insight_quebrado(sessao_id):
        raise RuntimeError("falha simulada ao gerar insight")

    monkeypatch.setattr(m, "gerar_insights_da_sessao", insight_quebrado)
    mqtt_falso = _mockar_mqtt(monkeypatch)

    m.main()  # nao deve propagar o RuntimeError

    saida = capsys.readouterr().out
    assert "[insights] falha ao gerar insights" in saida
    assert camera.liberada is True
    assert extrator.liberado is True
    assert mqtt_falso.desconectou is True


# --- modos da camera no ciclo do main ----------------------------------------


class _ExtratorContado:
    """Extrator que conta quantas vezes a pose foi de fato extraida."""

    def __init__(self):
        self.chamadas = 0
        self.liberado = False

    def extrair(self, frame, boxes):
        self.chamadas += 1
        return [None] * len(boxes)

    def liberar(self):
        self.liberado = True


def _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=None, frames=2):
    """Monta um main() de N frames com turma ativa, devolvendo o que foi gravado.

    Isola tudo que toca banco/rede: aqui interessa so' o que o MODO liga e
    desliga dentro do ciclo.

    `frames` existe pros testes do modo Lousa: cada frame vira um ciclo de
    polling, e provar que um pedido repetido NAO captura de novo exige mais de
    dois deles.
    """
    camera = CameraFalsa(["frame"] * frames)
    extrator = _ExtratorContado()
    engajamentos = []
    modos_registrados = []

    class DetectorComCelular:
        def detectar_pessoas_e_celulares(self, frame):
            # Sempre uma pessoa e um celular em cena: assim da' pra ver se o
            # modo publica ou nao o evento de celular.
            return [(0, 0, 10, 10)], [(1, 1, 5, 5)]

    class ClassificadorFalso:
        def classificar_lote(self, landmarks):
            return ["atento"] * len(landmarks)

    class AgregadorSemprePronto:
        def __init__(self):
            self.reinicios = 0

        def adicionar(self, rotulos):
            pass

        def calcular_se_pronto(self):
            return {"media_pessoas_por_frame": 1.0, "percentuais": {"atento": 1.0}}

        def reiniciar(self):
            self.reinicios += 1

    frames_restantes = list(camera._frames)

    def ler_frame_avancando_relogio():
        if frames_restantes:
            frames_restantes.pop(0)
            relogio["agora"] += 2.0  # libera os throttles de 1s
            return "frame"
        return None

    camera.ler_frame = ler_frame_avancando_relogio

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorComCelular)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorSemprePronto)
    # Sem painel: o frame aqui e' a string "frame", e o painel real chamaria
    # cv2.rectangle nela. O que estes testes checam e' o ciclo, nao o desenho.
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", False)
    monkeypatch.setattr(m, "inicializar_banco", lambda: None)
    monkeypatch.setattr(
        m,
        "buscar_aula_atual",
        lambda sala_id: {"aula_id": 42, "turma_id": 1, "turma_nome": "3B", "sala_id": sala_id},
    )
    monkeypatch.setattr(
        m, "buscar_turma_por_id", lambda turma_id: {"id": 1, "nome": "3B", "sala_id": "sala_32A"}
    )
    monkeypatch.setattr(m, "Reconhecedor", lambda turma_id: _ReconhecedorVazio())
    monkeypatch.setattr(m, "iniciar_sessao", lambda turma_id, aula_id=None, professor_id=None: 7)
    monkeypatch.setattr(m, "encerrar_sessao", lambda sessao_id: None)
    monkeypatch.setattr(m, "marcar_presenca", lambda sessao_id, ra: None)
    monkeypatch.setattr(m, "gerar_insights_da_sessao", lambda sessao_id: [])
    monkeypatch.setattr(
        m,
        "registrar_engajamento",
        lambda sala_id, media, percentuais: engajamentos.append(sala_id),
    )
    monkeypatch.setattr(
        m, "registrar_modo", lambda sessao_id, modo: modos_registrados.append(modo)
    )
    # Modo Lousa: `lousas` guarda cada (sessao_id, imagem) gravada, pros testes
    # de captura conferirem o que foi parar no banco sem tocar em banco real.
    # Por padrao nao ha pedido nenhum — captura e' sempre acao explicita.
    lousas = []
    monkeypatch.setattr(m, "apagar_lousas_expiradas", lambda: 0)
    monkeypatch.setattr(
        m,
        "registrar_lousa",
        lambda sessao_id, imagem: lousas.append((sessao_id, imagem)) or len(lousas),
    )
    monkeypatch.setattr(m, "ler_pedido_de_lousa", lambda: None)
    monkeypatch.setattr(m, "codificar_jpeg", lambda frame: b"jpeg-de-teste")
    if modo_inicial is not None:
        monkeypatch.setenv("CUPCAM_MODO_INICIAL", modo_inicial)
    mqtt_falso = _mockar_mqtt(monkeypatch)

    return {
        "extrator": extrator,
        "engajamentos": engajamentos,
        "modos_registrados": modos_registrados,
        "lousas": lousas,
        "mqtt": mqtt_falso,
    }


class _ReconhecedorVazio:
    roster = []

    def __init__(self, *args):
        pass

    def atualizar_roster(self):
        pass

    def reconhecer_lote_detalhado(self, frame, boxes):
        return []


def test_modo_aula_extrai_pose_e_grava_engajamento(monkeypatch, relogio):
    ctx = _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modos.AULA)
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modos.AULA)

    m.main()

    assert ctx["extrator"].chamadas > 0
    assert ctx["engajamentos"]  # gravou na tabela engajamento
    assert ctx["modos_registrados"][0] == modos.AULA


@pytest.mark.parametrize("modo", [modos.DESCANSO, modos.PROVA])
def test_modo_sem_atencao_nao_extrai_pose_nem_grava(monkeypatch, relogio, modo):
    """O ganho real da feature: a etapa mais cara do ciclo nem roda, e o
    engajamento nao e' gravado — 'desatento' nao significaria nada ali."""
    ctx = _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modo)
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modo)

    m.main()

    assert ctx["extrator"].chamadas == 0
    assert ctx["engajamentos"] == []
    assert ctx["modos_registrados"][0] == modo


def test_modo_descanso_nao_publica_evento_de_celular(monkeypatch, relogio):
    """Em aula livre nao ha o que fiscalizar."""
    ctx = _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modos.DESCANSO)
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modos.DESCANSO)

    m.main()

    eventos = [dados for tipo, dados, _ in ctx["mqtt"].publicacoes if tipo == "eventos"]
    assert eventos == []


def test_modo_prova_ainda_publica_evento_de_celular(monkeypatch, relogio):
    """Numa prova o celular e' justamente o que importa vigiar."""
    ctx = _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modos.PROVA)
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modos.PROVA)

    m.main()

    eventos = [dados for tipo, dados, _ in ctx["mqtt"].publicacoes if tipo == "eventos"]
    assert any(evento["tipo"] == "celular_detectado" for evento in eventos)


def test_troca_de_modo_no_meio_da_sessao_e_registrada(monkeypatch, relogio):
    """O professor troca ao vivo: o main le o comando e abre um periodo novo."""
    ctx = _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modos.AULA)

    # 1o frame le Aula (sem troca), 2o le Descanso.
    leituras = iter([modos.AULA, modos.DESCANSO])
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: next(leituras, modos.DESCANSO))

    m.main()

    assert ctx["modos_registrados"] == [modos.AULA, modos.DESCANSO]


def test_modo_inicial_invalido_cai_no_padrao(monkeypatch, relogio):
    """Env escrito errado nao pode impedir a captura de subir."""
    ctx = _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial="ferias")
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modos.AULA)

    m.main()

    assert ctx["modos_registrados"][0] == modos.AULA


def test_falha_ao_registrar_modo_nao_derruba_a_captura(monkeypatch, relogio, capsys):
    """Registro de periodo e' secundario: nunca pode interromper a aula."""
    ctx = _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modos.AULA)

    def registrar_quebrado(sessao_id, modo):
        raise RuntimeError("banco travado")

    monkeypatch.setattr(m, "registrar_modo", registrar_quebrado)
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modos.AULA)

    m.main()  # nao pode levantar

    assert "[modo] falha ao registrar" in capsys.readouterr().out
    # A captura seguiu: o engajamento do modo Aula continuou sendo gravado.
    assert ctx["engajamentos"]


def test_audio_desligado_nao_cria_gravador(monkeypatch):
    """AUDIO_ATIVO False e sem comando: nenhuma gravacao acontece. Consentimento
    e' o default, nao a excecao."""
    monkeypatch.setattr(m, "AUDIO_ATIVO", False)
    monkeypatch.setattr(m, "ler_comando_audio", lambda caminho: False)

    assert m._gravador_de_audio_seguro(1) is None


def test_audio_inicial_sem_ambiente_e_desligado(monkeypatch):
    """Padrao seguro: sem pedido explicito, nao grava. Gravar audio de uma sala
    com menores nunca pode acontecer por omissao."""
    monkeypatch.delenv("CUPCAM_AUDIO_INICIAL", raising=False)

    assert m._audio_inicial() is False


def test_audio_inicial_ligado_pelo_ambiente(monkeypatch):
    monkeypatch.setenv("CUPCAM_AUDIO_INICIAL", "1")

    assert m._audio_inicial() is True


def test_audio_inicial_com_lixo_no_ambiente_e_desligado(monkeypatch):
    """Valor invalido cai no seguro, nao no permissivo."""
    monkeypatch.setenv("CUPCAM_AUDIO_INICIAL", "talvez")

    assert m._audio_inicial() is False


def test_escolha_da_tela_liga_o_gravador(monkeypatch, tmp_path):
    """O professor marcou o microfone antes de Ligar: a captura sobe gravando,
    sem depender do arquivo de comando."""
    monkeypatch.setattr(m, "AUDIO_ATIVO", False)
    monkeypatch.setattr(m, "ler_comando_audio", lambda caminho: False)
    monkeypatch.setenv("CUPCAM_AUDIO_INICIAL", "1")
    monkeypatch.setattr(m, "AUDIO_DIR", str(tmp_path))

    class GravadorFalso:
        def __init__(self, *args, **kwargs):
            self.iniciou = False

        def iniciar(self):
            self.iniciou = True

    monkeypatch.setattr(m, "GravadorDeAudio", GravadorFalso)

    gravador = m._gravador_de_audio_seguro(1)

    # `is not None` sozinho nao provava o que o nome do teste promete: com o
    # `iniciar()` removido do caminho da escolha na tela, a captura subiria SEM
    # gravar e o teste continuaria verde — a aula sairia muda.
    #
    # O GravadorFalso ja' expunha `iniciou` justamente pra isto (o teste irmao
    # abaixo usa). Assercao reforcada em 24/08/2026.
    assert gravador is not None
    assert gravador.iniciou is True


def test_comando_do_professor_liga_o_audio(monkeypatch, tmp_path):
    monkeypatch.setattr(m, "AUDIO_ATIVO", False)
    monkeypatch.setattr(m, "ler_comando_audio", lambda caminho: True)
    monkeypatch.setattr(m, "AUDIO_DIR", str(tmp_path))

    class GravadorFalso:
        def __init__(self, *args, **kwargs):
            self.iniciou = False

        def iniciar(self):
            self.iniciou = True

    monkeypatch.setattr(m, "GravadorDeAudio", GravadorFalso)
    gravador = m._gravador_de_audio_seguro(1)

    assert gravador is not None
    assert gravador.iniciou is True


def test_falha_ao_iniciar_audio_nao_derruba_a_captura(monkeypatch):
    """Mesma garantia de _registrar_modo_seguro: audio e' secundario, a aula nao
    pode parar porque o microfone falhou."""
    monkeypatch.setattr(m, "AUDIO_ATIVO", True)
    monkeypatch.setattr(m, "ler_comando_audio", lambda caminho: True)

    def gravador_quebrado(*args, **kwargs):
        raise OSError("nenhum dispositivo de audio")

    monkeypatch.setattr(m, "GravadorDeAudio", gravador_quebrado)

    assert m._gravador_de_audio_seguro(1) is None  # nao levanta


def test_parar_audio_dispara_o_pos_sessao(monkeypatch, tmp_path):
    wav = tmp_path / "sessao-5.wav"
    wav.write_bytes(b"audio")
    chamadas = []

    class GravadorFalso:
        gravando = True

        def parar(self):
            return str(wav)

    monkeypatch.setattr(
        m, "disparar_pos_sessao",
        lambda sessao_id, caminho: chamadas.append((sessao_id, caminho)),
    )

    m._parar_audio_seguro(GravadorFalso(), 5)

    assert chamadas == [(5, str(wav))]


def test_parar_audio_sem_gravador_nao_faz_nada(monkeypatch):
    chamadas = []
    monkeypatch.setattr(m, "disparar_pos_sessao", lambda *a: chamadas.append(a))

    m._parar_audio_seguro(None, 5)

    assert chamadas == []


def test_falha_ao_parar_audio_nao_derruba_o_encerramento(monkeypatch):
    chamadas = []
    monkeypatch.setattr(m, "disparar_pos_sessao", lambda *a: chamadas.append(a))

    class GravadorQuebrado:
        gravando = True

        def parar(self):
            raise OSError("dispositivo sumiu")

    m._parar_audio_seguro(GravadorQuebrado(), 5)  # nao levanta

    assert chamadas == []


def test_escolha_de_microfone_da_tela_sobrevive_ao_primeiro_ciclo(monkeypatch, relogio):
    """REGRESSAO (bug ao vivo, 31/07/2026): "ligo a camera e o microfone ja
    comeca desligado".

    O loop decidia `AUDIO_ATIVO or ler_comando_audio(...)`, sem a escolha
    inicial da tela. Como `ligar()` apaga o comando_audio.json ao subir a
    captura, o primeiro ciclo (~1s depois) lia ausencia = desligado e o `elif`
    matava o gravador que a guarda tinha acabado de criar.

    O rastro disso em producao era "[audio] gravando o audio da aula" DUAS vezes
    por sessao (13:30:49 e 13:31:05 na sessao 23): criado, morto, e recriado so'
    quando o professor foi no toggle.

    Aqui: o professor marcou o microfone na tela, nao ha comando nenhum em
    disco, e o gravador tem que continuar vivo o ciclo inteiro.
    """
    ctx = _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modos.AULA)
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: None)
    monkeypatch.setattr(m, "AUDIO_ATIVO", False)
    monkeypatch.setenv("CUPCAM_AUDIO_INICIAL", "1")
    # Sem comando em disco: exatamente o estado depois de Ligar.
    monkeypatch.setattr(m, "ler_comando_audio_pedido", lambda caminho: None)
    monkeypatch.setattr(m, "ler_comando_audio", lambda caminho: False)

    # O `audio_ativo` do estado ao vivo e' o que a tela mostra ao professor, e
    # espelha `gravador_audio is not None` a cada ciclo. E' a evidencia direta
    # do sintoma relatado ("o microfone ja comeca desligado"): com o bug, ele
    # cai pra False no primeiro ciclo.
    audio_por_ciclo = []
    montar_real = m.montar_estado

    def montar_espionado(**kwargs):
        audio_por_ciclo.append(kwargs["audio_ativo"])
        return montar_real(**kwargs)

    monkeypatch.setattr(m, "montar_estado", montar_espionado)
    monkeypatch.setattr(m, "escrever_estado", lambda caminho, estado: None)

    class GravadorFalso:
        def __init__(self, *args, **kwargs):
            pass

        def iniciar(self):
            pass

        def parar(self):
            return None

    monkeypatch.setattr(m, "GravadorDeAudio", GravadorFalso)

    m.main()

    # Gravando em TODOS os ciclos: a escolha da tela nunca foi descartada.
    assert audio_por_ciclo, "o ciclo de estado ao vivo nao rodou no teste"
    assert all(audio_por_ciclo), (
        f"microfone caiu no meio da aula sem ninguem pedir: {audio_por_ciclo}"
    )


def test_professor_ainda_consegue_desligar_o_microfone_no_meio_da_aula(
    monkeypatch, relogio
):
    """A escolha inicial e' ESTADO INICIAL, nao piso permanente.

    A correcao ingenua do bug acima (somar `_audio_inicial()` ao pedido do loop)
    quebraria isto: `os.environ` e' fixo no processo, entao o env continuaria "1"
    pra sempre e o toggle de desligar viraria no-op — o proximo ciclo religaria o
    microfone. Gravar audio contra a vontade explicita do professor e' pior que o
    bug original.
    """
    ctx = _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modos.AULA)
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: None)
    monkeypatch.setattr(m, "AUDIO_ATIVO", False)
    monkeypatch.setenv("CUPCAM_AUDIO_INICIAL", "1")
    # O professor foi no toggle e DESLIGOU: pedido explicito de False.
    monkeypatch.setattr(m, "ler_comando_audio_pedido", lambda caminho: False)
    monkeypatch.setattr(m, "ler_comando_audio", lambda caminho: False)

    audio_por_ciclo = []
    montar_real = m.montar_estado

    def montar_espionado(**kwargs):
        audio_por_ciclo.append(kwargs["audio_ativo"])
        return montar_real(**kwargs)

    monkeypatch.setattr(m, "montar_estado", montar_espionado)
    monkeypatch.setattr(m, "escrever_estado", lambda caminho, estado: None)

    class GravadorFalso:
        def __init__(self, *args, **kwargs):
            pass

        def iniciar(self):
            pass

        def parar(self):
            return None

    monkeypatch.setattr(m, "GravadorDeAudio", GravadorFalso)
    monkeypatch.setattr(m, "disparar_pos_sessao", lambda *a: None)

    m.main()

    # Desligou no primeiro ciclo e NUNCA voltou sozinho.
    assert audio_por_ciclo, "o ciclo de estado ao vivo nao rodou no teste"
    assert not any(audio_por_ciclo), (
        f"microfone religou sozinho contra o pedido do professor: {audio_por_ciclo}"
    )


def test_audio_pedido_sem_comando_preserva_o_que_ja_valia(monkeypatch):
    """Ausencia de comando nunca troca o estado do microfone, nos dois sentidos."""
    monkeypatch.setattr(m, "AUDIO_ATIVO", False)
    monkeypatch.setattr(m, "ler_comando_audio_pedido", lambda caminho: None)

    assert m._audio_pedido(True) is True
    assert m._audio_pedido(False) is False


def test_audio_pedido_obedece_o_comando_explicito(monkeypatch):
    """O toggle da tela VENCE o estado em vigor, nos dois sentidos."""
    monkeypatch.setattr(m, "AUDIO_ATIVO", False)

    monkeypatch.setattr(m, "ler_comando_audio_pedido", lambda caminho: True)
    assert m._audio_pedido(False) is True

    monkeypatch.setattr(m, "ler_comando_audio_pedido", lambda caminho: False)
    assert m._audio_pedido(True) is False


def test_audio_pedido_nunca_liga_sozinho_com_comando_corrompido(monkeypatch):
    """Privacidade: lixo em disco com o microfone desligado NAO pode ligar audio.

    O comando ilegivel devolve None, e None preserva o estado — que aqui e'
    desligado. Gravar uma sala por causa de um JSON corrompido seria exatamente
    o "por omissao" que o CLAUDE.md proibe.
    """
    monkeypatch.setattr(m, "AUDIO_ATIVO", False)
    monkeypatch.setattr(m, "ler_comando_audio_pedido", lambda caminho: None)

    assert m._audio_pedido(False) is False


def test_transcricao_sobrevive_ao_desligar_da_camera(monkeypatch):
    """REGRESSAO (bug ao vivo, 31/07/2026): transcricao presa em 'transcrevendo'.

    `camera_control.desligar()` para a captura com CTRL_BREAK_EVENT. No Windows
    um evento de console vai pro GRUPO de processo inteiro, e o transcritor era
    disparado com Popen simples — herdando o grupo do main e levando o mesmo
    sinal. Como o disparo acontece no `finally`, milissegundos antes do fim, o
    filho morria entre `iniciar_transcricao` e `concluir_transcricao` e a linha
    ficava presa pra sempre (transcricoes 4 e 6, sessoes 23 e 24).

    CREATE_NEW_PROCESS_GROUP isola o filho do sinal do pai.
    """
    capturado = {}

    def popen_falso(*args, **kwargs):
        capturado.update(kwargs)

        class ProcessoFalso:
            pid = 999

        return ProcessoFalso()

    monkeypatch.setattr(m.subprocess, "Popen", popen_falso)

    m.disparar_pos_sessao(23, "audio/sessao-23-1.wav")

    esperado = getattr(m.subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    assert capturado["creationflags"] == esperado


def test_modo_inicial_sobrevive_ao_primeiro_ciclo_sem_comando(monkeypatch, relogio):
    """Camera ligada em Descanso pela tela CONTINUA em Descanso.

    Bug real encontrado pelo usuario em 30/07/2026: pre-selecionar Descanso ou
    Prova na tela e clicar Ligar subia no modo certo, mas ~1s depois a captura
    voltava sozinha pra Aula. Causa: `ligar()` apaga o modo_camera.json a cada
    captura nova, e o `ler_modo()` antigo lia essa ausencia como um pedido
    explicito de Aula — o main via "troca de modo" onde nao houve pedido nenhum.

    Sem comando no arquivo (None), nada pode ser trocado.
    """
    ctx = _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modos.DESCANSO)
    # Nenhum comando pendente: e' exatamente o estado depois de Ligar.
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: None)

    m.main()

    assert ctx["modos_registrados"] == [modos.DESCANSO]


def test_microfone_marcado_na_tela_continua_gravando_nos_ciclos_seguintes(
    monkeypatch, relogio
):
    """O gravador criado pela escolha da tela sobrevive ao primeiro ciclo.

    REGRESSAO do bug reportado pelo usuario em 31/07/2026: "deixo pre-setado o
    microfone ligado e ligo a camera, ele vem desligado".

    Mecanica: `ligar()` APAGA o comando_audio.json ao subir a captura (pra uma
    aula nao herdar o microfone de ontem), entao no primeiro ciclo o arquivo nao
    existe. O loop usava `AUDIO_ATIVO or ler_comando_audio(...)`, a ausencia dava
    False, e o `elif` parava o gravador que a guarda tinha acabado de criar.

    Este teste espiona `montar_estado` — o mesmo `audio_ativo` que a tela le —
    porque e' o unico jeito de ver o estado POR CICLO. Os testes de
    `_audio_pedido` isolada passam mesmo com o bug presente: a funcao sempre
    esteve certa, o que faltava era o loop chama-la.
    """
    _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modos.AULA)
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: None)
    monkeypatch.setattr(m, "AUDIO_ATIVO", False)
    # A tela mandou o microfone marcado.
    monkeypatch.setenv("CUPCAM_AUDIO_INICIAL", "1")
    # E nao ha comando em disco: exatamente o que `ligar()` deixa pra tras.
    monkeypatch.setattr(m, "ler_comando_audio_pedido", lambda caminho: None)
    monkeypatch.setattr(m, "ler_comando_audio", lambda caminho: False)

    audio_por_ciclo = []
    montar_real = m.montar_estado

    def montar_espionado(**kwargs):
        audio_por_ciclo.append(kwargs["audio_ativo"])
        return montar_real(**kwargs)

    monkeypatch.setattr(m, "montar_estado", montar_espionado)
    monkeypatch.setattr(m, "escrever_estado", lambda caminho, estado: None)

    class GravadorFalso:
        def __init__(self, *args, **kwargs):
            pass

        def iniciar(self):
            pass

        def parar(self):
            return None

    monkeypatch.setattr(m, "GravadorDeAudio", GravadorFalso)
    monkeypatch.setattr(m, "disparar_pos_sessao", lambda *a: None)

    m.main()

    assert audio_por_ciclo, "o ciclo de estado ao vivo nao rodou no teste"
    assert all(audio_por_ciclo), (
        f"o microfone marcado na tela morreu durante a captura: {audio_por_ciclo}"
    )


# --- modo Lousa: captura do quadro -------------------------------------------


def test_sem_pedido_nenhum_quadro_e_guardado(monkeypatch, relogio):
    """Captura e' sempre acao explicita do professor.

    Estar no modo Lousa nao basta: sem o clique, nenhuma imagem entra no banco.
    E' a diferenca entre uma ferramenta que o professor aciona e uma camera que
    fotografa a sala sozinha.
    """
    ctx = _preparar_ciclo_com_modo(
        monkeypatch, relogio, frames=3, modo_inicial=modos.LOUSA
    )
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modos.LOUSA)

    m.main()

    assert ctx["lousas"] == []


def test_pedido_no_modo_lousa_guarda_o_quadro_uma_vez(monkeypatch, relogio):
    """Um clique = uma foto, mesmo o pedido continuando em disco.

    O arquivo de comando NAO e' apagado depois de atendido: o main compara o id
    com o ultimo que atendeu. Sem essa comparacao, cada ciclo de ~1s veria o
    mesmo arquivo e gravaria outra foto — uma aula de 50 minutos viraria
    milhares de imagens da sala.
    """
    ctx = _preparar_ciclo_com_modo(
        monkeypatch, relogio, frames=4, modo_inicial=modos.LOUSA
    )
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modos.LOUSA)
    monkeypatch.setattr(m, "ler_pedido_de_lousa", lambda: "pedido-1")

    m.main()

    assert ctx["lousas"] == [(7, b"jpeg-de-teste")]


def test_pedido_novo_guarda_outro_quadro(monkeypatch, relogio):
    """O "ler de novo": id diferente e' pedido diferente, e vale outra foto."""
    ctx = _preparar_ciclo_com_modo(
        monkeypatch, relogio, frames=4, modo_inicial=modos.LOUSA
    )
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modos.LOUSA)
    pedidos = iter(["pedido-1", "pedido-1", "pedido-2", "pedido-2"])
    monkeypatch.setattr(m, "ler_pedido_de_lousa", lambda: next(pedidos, "pedido-2"))

    m.main()

    assert ctx["lousas"] == [(7, b"jpeg-de-teste"), (7, b"jpeg-de-teste")]


def test_pedido_fora_do_modo_lousa_nao_guarda_nada(monkeypatch, relogio):
    """Guardar frame e' excecao autorizada SO' no modo Lousa.

    A rota ja recusa o pedido fora dele, mas esta e' a trava de verdade: se um
    arquivo de comando sobrevivesse a uma troca de modo, a camera gravaria uma
    foto da sala durante uma aula comum — exatamente o que a regra de
    privacidade nao autoriza.
    """
    ctx = _preparar_ciclo_com_modo(
        monkeypatch, relogio, frames=3, modo_inicial=modos.AULA
    )
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modos.AULA)
    monkeypatch.setattr(m, "ler_pedido_de_lousa", lambda: "pedido-1")

    m.main()

    assert ctx["lousas"] == []


def test_pedido_ignorado_fora_do_modo_nao_dispara_ao_entrar_na_lousa(
    monkeypatch, relogio
):
    """Pedido feito no modo errado morre ali — nao fica pendurado esperando.

    Sem isso, o professor pediria captura sem querer durante a aula, trocaria
    pra Lousa dez minutos depois e receberia uma foto que ele ja tinha
    esquecido de ter pedido.
    """
    ctx = _preparar_ciclo_com_modo(
        monkeypatch, relogio, frames=4, modo_inicial=modos.AULA
    )
    # Comeca em Aula e passa pra Lousa, com o MESMO pedido em disco o tempo todo.
    leituras = iter([modos.AULA, modos.LOUSA])
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: next(leituras, modos.LOUSA))
    monkeypatch.setattr(m, "ler_pedido_de_lousa", lambda: "pedido-1")

    m.main()

    assert ctx["lousas"] == []


def test_falha_ao_guardar_o_quadro_nao_derruba_a_aula(monkeypatch, relogio):
    """A aula e a chamada valem mais que uma foto do quadro.

    Disco cheio ou banco travado ao gravar a imagem nao pode interromper a
    captura: o professor perderia a chamada da aula inteira por causa de uma
    foto que nao coube.
    """
    ctx = _preparar_ciclo_com_modo(
        monkeypatch, relogio, frames=3, modo_inicial=modos.LOUSA
    )
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modos.LOUSA)
    monkeypatch.setattr(m, "ler_pedido_de_lousa", lambda: "pedido-1")
    # A sessao so' e' encerrada no finally do main; se a excecao escapasse,
    # este registro nao aconteceria.
    sessoes_encerradas = []
    monkeypatch.setattr(
        m, "encerrar_sessao", lambda sessao_id: sessoes_encerradas.append(sessao_id)
    )

    def explodir(sessao_id, imagem):
        raise RuntimeError("disco cheio")

    monkeypatch.setattr(m, "registrar_lousa", explodir)

    m.main()  # nao pode levantar

    # A captura rodou ate' o fim e fechou a sessao limpo, apesar da falha.
    assert sessoes_encerradas == [7]
    assert ctx["lousas"] == []


def test_quadro_ilegivel_nao_grava_linha_no_banco(monkeypatch, relogio):
    """Codificacao que falha nao pode virar uma lousa sem imagem: a tela
    mostraria um registro vazio que o professor nao consegue interpretar."""
    ctx = _preparar_ciclo_com_modo(
        monkeypatch, relogio, frames=3, modo_inicial=modos.LOUSA
    )
    monkeypatch.setattr(m, "ler_modo_pedido", lambda: modos.LOUSA)
    monkeypatch.setattr(m, "ler_pedido_de_lousa", lambda: "pedido-1")
    monkeypatch.setattr(m, "codificar_jpeg", lambda frame: None)

    m.main()

    assert ctx["lousas"] == []


# --- registro de conteudo (feature C) ----------------------------------------


def test_parar_audio_seguro_avisa_que_disparou(monkeypatch):
    """O retorno True e' o que diz ao finally que o registro de conteudo ja tem
    dono — sem ele, o main gravaria um registro vazio por cima do bom."""
    class GravadorFalso:
        def parar(self):
            return "sessao-7-1.wav"

    disparos = []
    monkeypatch.setattr(
        m, "disparar_pos_sessao", lambda sessao_id, caminho: disparos.append(caminho)
    )

    disparou = m._parar_audio_seguro(GravadorFalso(), 7)

    assert disparou is True
    assert disparos == ["sessao-7-1.wav"]


def test_parar_audio_seguro_sem_gravador_devolve_false():
    assert m._parar_audio_seguro(None, 7) is False


def test_parar_audio_seguro_sem_arquivo_devolve_false():
    class GravadorVazio:
        def parar(self):
            return None

    assert m._parar_audio_seguro(GravadorVazio(), 7) is False


def test_parar_audio_seguro_com_gravador_quebrado_devolve_false():
    class GravadorQuebrado:
        def parar(self):
            raise RuntimeError("dispositivo sumiu")

    assert m._parar_audio_seguro(GravadorQuebrado(), 7) is False


# --- A peneira da pose (06/09/2026) ------------------------------------------
#
# Depois de ligar a GPU, o MediaPipe virou o gargalo: ~55 ms POR PESSOA, o que
# numa sala de 20 alunos da' 1,1 s por frame. Nao da' pra resolver ligando a GPU
# nele (o wheel do Windows e' compilado sem suporte), entao a pose passou a
# rodar 1 frame a cada POSE_1_FRAME_A_CADA.
#
# O que estes testes protegem: que a economia venha de PULAR, e nao de medir
# errado — o agregador nao pode receber amostra repetida, e o painel nao pode
# pintar caixa que nao existe mais.


class ExtratorContador:
    """Conta quantas vezes a pose foi extraida de verdade."""

    def __init__(self):
        self.chamadas = 0
        self.liberado = False

    def extrair(self, frame, boxes):
        self.chamadas += 1
        return [object()] * len(boxes)

    def liberar(self):
        self.liberado = True


class AgregadorQueRegistra:
    def __init__(self):
        self.recebidos = []

    def adicionar(self, rotulos):
        self.recebidos.append(list(rotulos))

    def calcular_se_pronto(self):
        return None

    def reiniciar(self):
        self.recebidos.clear()


def _rodar_loop_com_pose(monkeypatch, quantidade_de_frames, pessoas=1):
    """Roda o main com N frames e devolve (extrator, agregador)."""
    camera = CameraFalsa(frames=["f"] * quantidade_de_frames)
    extrator = ExtratorContador()
    agregador = AgregadorQueRegistra()
    caixas = [(0, 0, 10, 10)] * pessoas

    class DetectorComPessoas:
        def detectar_pessoas_e_celulares(self, frame):
            return list(caixas), []

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorComPessoas)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", lambda *a, **k: agregador)
    _mockar_banco(monkeypatch, turma=None)
    _mockar_mqtt(monkeypatch)

    m.main()
    return extrator, agregador


def test_a_pose_roda_1_frame_a_cada_n(monkeypatch):
    """A economia inteira depende disto: 9 frames, 3 poses (nao 9)."""
    extrator, _ = _rodar_loop_com_pose(monkeypatch, quantidade_de_frames=9)

    esperado = -(-9 // m.POSE_1_FRAME_A_CADA)  # teto da divisao
    assert extrator.chamadas == esperado
    assert extrator.chamadas == 3


def test_o_primeiro_frame_ja_roda_a_pose(monkeypatch):
    """Se a primeira pose so' saisse no frame 3, a tela abriria sem rotulo e
    pareceria travada — mesmo cuidado que a coleta ja toma."""
    extrator, _ = _rodar_loop_com_pose(monkeypatch, quantidade_de_frames=1)

    assert extrator.chamadas == 1


def test_o_agregador_so_recebe_os_frames_que_rodaram(monkeypatch):
    """O frame pulado NAO pode entrar no agregador reaproveitando o rotulo
    velho: isso contaria a mesma leitura tres vezes e daria peso extra a um
    instante qualquer da aula."""
    _, agregador = _rodar_loop_com_pose(monkeypatch, quantidade_de_frames=9)

    assert len(agregador.recebidos) == 3


def test_a_janela_do_agregador_e_por_tempo_e_nao_por_frame():
    """O que torna a peneira segura.

    Se a janela contasse FRAMES, pular 2 em cada 3 encolheria a amostra e
    mudaria a media. Como ela desliza por TIMESTAMP, o que muda e' so' a
    densidade de amostras dentro dos mesmos 5 segundos.
    """
    import inspect

    from cupcam.analytics.aggregator import Agregador

    fonte = inspect.getsource(Agregador)
    assert "monotonic" in fonte, "a janela precisa ser por tempo, não por contagem"


def test_a_peneira_nao_afeta_o_yolo(monkeypatch):
    """O YOLO continua em todo frame: e' ele que desenha as caixas do painel e
    detecta celular, e a 23 ms nao e' mais o gargalo."""
    camera = CameraFalsa(frames=["f"] * 6)
    extrator = ExtratorContador()
    chamadas_yolo = []

    class DetectorContador:
        def detectar_pessoas_e_celulares(self, frame):
            chamadas_yolo.append(frame)
            return [(0, 0, 10, 10)], []

    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorContador)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch, turma=None)
    _mockar_mqtt(monkeypatch)

    m.main()

    assert len(chamadas_yolo) == 6
    assert extrator.chamadas == 2


# --- Pose e rosto em segundo plano (28/09/2026) ---------------------------------
#
# Medido: o rosto (~500 ms por ciclo) e a pose (~25-50 ms) paravam o video.
# Agora eles rodam em trabalhadores (cupcam/concorrencia.py) e o resultado chega
# ALGUNS FRAMES DEPOIS. O que estes testes protegem:
#   - o rotulo atrasado cai na caixa da pessoa certa, mesmo com a ordem trocada;
#   - leitura medida antes de uma troca de modo nao entra no agregador do novo;
#   - o reconhecimento em andamento no fim da aula ainda marca presenca;
#   - a captura pede pro Windows nao limitar a CPU dela.


class TrabalhadorAtrasado:
    """Duble deterministico do TrabalhadorEmSegundoPlano: aceita todo pedido,
    calcula na hora, mas so' ENTREGA o resultado `atraso` coletas depois —
    simula a analise chegando com o video ja' alguns frames a frente."""

    atraso = 1
    instancias = {}

    def __init__(self, funcao, nome, em_thread=True):
        self._funcao = funcao
        self._fila = []  # [coletas_restantes, resultado]
        TrabalhadorAtrasado.instancias[nome] = self

    def enviar(self, *args):
        self._fila.append([self.atraso, self._funcao(*args)])
        return True

    def coletar(self):
        for item in self._fila:
            item[0] -= 1
        if self._fila and self._fila[0][0] < 0:
            return self._fila.pop(0)[1]
        return None

    def encerrar(self, espera_maxima=5.0):
        pass


@pytest.fixture
def trabalhador_atrasado(monkeypatch):
    TrabalhadorAtrasado.instancias = {}
    monkeypatch.setattr(TrabalhadorAtrasado, "atraso", 1)
    monkeypatch.setattr(m, "TrabalhadorEmSegundoPlano", TrabalhadorAtrasado)
    return TrabalhadorAtrasado


def test_rotulo_atrasado_cai_na_pessoa_certa_mesmo_com_a_ordem_trocada(
    monkeypatch, trabalhador_atrasado
):
    """Frame 1: pose de [A, B] = [atento, desatento]. Frame 2: o YOLO devolve as
    MESMAS pessoas na ordem [B, A], um pouco mexidas, e a leitura do frame 1 so'
    chega agora. Casar pelo indice pintaria "atento" no B."""
    caixa_a = (0, 0, 100, 200)
    caixa_b = (300, 0, 400, 200)
    deteccoes = [[caixa_a, caixa_b], [(302, 2, 401, 201), (1, 1, 99, 199)]]

    class DetectorQueTrocaAOrdem:
        def detectar_pessoas_e_celulares(self, frame):
            return deteccoes.pop(0), []

    class ClassificadorDoisRotulos:
        def classificar_lote(self, landmarks):
            return ["atento", "desatento"]

    camera = CameraFalsa(frames=["frame1", "frame2"])
    paineis = _mockar_painel(monkeypatch)
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", True)
    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorQueTrocaAOrdem)
    monkeypatch.setattr(m, "ExtractorLandmarks", ExtratorFalso)
    monkeypatch.setattr(m, "Classificador", ClassificadorDoisRotulos)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch, turma=None)
    _mockar_mqtt(monkeypatch)

    m.main()

    desenhos = paineis[0].chamadas_desenhar
    assert desenhos[0]["rotulos"] == [None, None]  # leitura ainda nao chegou
    assert desenhos[1]["rotulos"] == ["desatento", "atento"]


def test_leitura_de_pose_de_antes_da_troca_de_modo_e_descartada(
    monkeypatch, relogio, trabalhador_atrasado
):
    """Pose pedida em Aula que so' chega depois de Aula -> Descanso -> Aula.
    Ela foi medida num periodo que nao conta mais: nao pode entrar no agregador
    do periodo novo."""
    monkeypatch.setattr(trabalhador_atrasado, "atraso", 2)
    agregador = AgregadorQueRegistra()

    class ClassificadorAtento:
        def classificar_lote(self, landmarks):
            return ["atento"] * len(landmarks)

    # O modo e' relido 1x por "segundo"; o relogio anda 2s por frame, entao
    # cada frame termina com uma leitura: Descanso, depois Aula de novo.
    pedidos_de_modo = [modos.DESCANSO, modos.AULA, modos.AULA]
    monkeypatch.setattr(
        m, "ler_modo_pedido", lambda: pedidos_de_modo.pop(0) if pedidos_de_modo else None
    )

    frames = ["f1", "f2", "f3"]

    class CameraComRelogio(CameraFalsa):
        def ler_frame(self):
            if not frames:
                return None
            relogio["agora"] += 2.0
            return frames.pop(0)

    class DetectorComPessoa:
        def detectar_pessoas_e_celulares(self, frame):
            return [(0, 0, 10, 10)], []

    monkeypatch.setattr(m, "MOSTRAR_DEBUG", False)
    monkeypatch.setattr(m, "Camera", CameraComRelogio)
    monkeypatch.setattr(m, "Detector", DetectorComPessoa)
    monkeypatch.setattr(m, "ExtractorLandmarks", ExtratorContador)
    monkeypatch.setattr(m, "Classificador", ClassificadorAtento)
    monkeypatch.setattr(m, "Agregador", lambda *a, **k: agregador)
    monkeypatch.setattr(m, "ler_pedido_de_lousa", lambda: None)
    _mockar_banco(monkeypatch, turma=None)
    _mockar_mqtt(monkeypatch)

    m.main()

    # f1 (Aula) pediu pose; f3 (Aula de novo) pediu outra. A de f1 chega em f3
    # com a geracao velha -> descartada. A de f3 so' chegaria em f5.
    assert agregador.recebidos == []


def test_reconhecimento_em_andamento_no_fim_da_aula_ainda_marca_presenca(
    monkeypatch, relogio, trabalhador_atrasado
):
    """O aluno foi reconhecido no ultimo ciclo, mas o resultado so' ficaria
    pronto depois do ultimo frame. Sem o registro no encerramento, ele sairia
    como falta so' porque a camera desligou no meio do ciclo."""
    monkeypatch.setattr(trabalhador_atrasado, "atraso", 5)  # nunca chega no loop

    # O encerrar() real espera a thread terminar, e ai' o resultado fica pronto.
    def encerrar_entregando(self, espera_maxima=5.0):
        for item in self._fila:
            item[0] = 0

    monkeypatch.setattr(trabalhador_atrasado, "encerrar", encerrar_entregando)

    class ReconhecedorUmAluno:
        roster = [("32TB-01", None)]

        def __init__(self, turma_id):
            pass

        def atualizar_roster(self):
            pass

        def reconhecer_lote_detalhado(self, frame, boxes):
            return [{"ra": "32TB-01", "similaridade": 0.9, "ra_candidato": "32TB-01"}]

    frames = ["f1"]

    class CameraComRelogio(CameraFalsa):
        def ler_frame(self):
            if not frames:
                return None
            relogio["agora"] += 2.0
            return frames.pop(0)

    class DetectorComPessoa:
        def detectar_pessoas_e_celulares(self, frame):
            return [(0, 0, 10, 10)], []

    presencas = []
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", False)
    monkeypatch.setattr(m, "Camera", CameraComRelogio)
    monkeypatch.setattr(m, "Detector", DetectorComPessoa)
    monkeypatch.setattr(m, "ExtractorLandmarks", ExtratorFalso)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    monkeypatch.setattr(m, "Reconhecedor", ReconhecedorUmAluno)
    _mockar_banco(monkeypatch, turma={"id": 1, "nome": "32TB - Biologia"})
    monkeypatch.setattr(m, "marcar_presenca", lambda sessao_id, ra: presencas.append(ra))
    _mockar_mqtt(monkeypatch)

    m.main()

    assert presencas == ["32TB-01"]


def test_trabalhadores_param_antes_de_fechar_o_mediapipe(monkeypatch, trabalhador_atrasado):
    """Fechar o MediaPipe com uma pose em andamento na outra thread derruba o
    processo; a ordem do encerramento e' o que impede isso."""
    ordem = []

    class ExtratorQueAnota(ExtratorFalso):
        def liberar(self):
            ordem.append("extrator liberado")

    def encerrar_anotando(self, espera_maxima=5.0):
        ordem.append("trabalhador encerrado")

    monkeypatch.setattr(trabalhador_atrasado, "encerrar", encerrar_anotando)
    monkeypatch.setattr(m, "Camera", lambda: CameraFalsa(frames=["f1"]))
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", ExtratorQueAnota)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", False)
    _mockar_banco(monkeypatch)
    _mockar_mqtt(monkeypatch)

    m.main()

    assert ordem == ["trabalhador encerrado", "extrator liberado"]


def test_captura_pede_pro_windows_nao_limitar_a_cpu(monkeypatch):
    chamadas = []
    monkeypatch.setattr(m, "desligar_limitacao_de_energia", lambda: chamadas.append(1) or True)
    monkeypatch.setattr(m, "Camera", lambda: CameraFalsa(frames=[]))
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", ExtratorFalso)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    _mockar_mqtt(monkeypatch)

    m.main()

    assert chamadas == [1]


def test_em_segundo_plano_de_verdade_a_aula_roda_e_marca_presenca(monkeypatch, relogio):
    """Integracao com as threads REAIS (leitor da camera + pose + rosto): o
    loop tem que terminar, soltar camera e extrator, e a chamada tem que sair —
    pelo loop ou, no pior caso, pelo registro do encerramento."""
    monkeypatch.setattr(m, "PROCESSAMENTO_EM_SEGUNDO_PLANO", True)

    class ReconhecedorUmAluno:
        roster = [("32TB-01", None)]

        def __init__(self, turma_id):
            pass

        def atualizar_roster(self):
            pass

        def reconhecer_lote_detalhado(self, frame, boxes):
            return [{"ra": "32TB-01", "similaridade": 0.9, "ra_candidato": "32TB-01"}] * len(boxes)

    class CameraComFramesDeVerdade(CameraFalsa):
        """Frames numpy: o modo em thread copia o frame antes de analisar."""

        def ler_frame(self):
            if not self._frames:
                return None
            self._frames.pop(0)
            return np.zeros((4, 4, 3), dtype=np.uint8)

    class DetectorComPessoa:
        # O relogio anda AQUI, no loop, e nao na camera: a thread de leitura
        # consome os frames falsos antes de o loop comecar, e o relogio andaria
        # antes de o cronometro do reconhecimento ser zerado.
        def detectar_pessoas_e_celulares(self, frame):
            relogio["agora"] += 2.0
            return [(0, 0, 2, 2)], []

    camera = CameraComFramesDeVerdade(frames=["f"] * 5)
    extrator = ExtratorContador()
    presencas = []
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", False)
    monkeypatch.setattr(m, "Camera", lambda: camera)
    monkeypatch.setattr(m, "Detector", DetectorComPessoa)
    monkeypatch.setattr(m, "ExtractorLandmarks", lambda: extrator)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    monkeypatch.setattr(m, "Reconhecedor", ReconhecedorUmAluno)
    _mockar_banco(monkeypatch, turma={"id": 1, "nome": "32TB - Biologia"})
    monkeypatch.setattr(m, "marcar_presenca", lambda sessao_id, ra: presencas.append(ra))
    _mockar_mqtt(monkeypatch)

    m.main()

    assert presencas == ["32TB-01"]
    assert camera.liberada is True
    assert extrator.liberado is True
    vivas = {t.name for t in threading.enumerate() if t.is_alive()}
    assert not vivas & {"camera", "pose", "rosto"}


def test_sincronizacao_roda_enquanto_os_modelos_carregam(monkeypatch, relogio):
    """29/09/2026: a descida da nuvem (13-17s) nao espera mais a carga dos modelos.

    A camera falsa so' "abre" depois de ver a sincronizacao comecar. Em serie
    (o codigo antigo), a sincronizacao so' comecava depois da camera, e a
    espera abaixo estourava o prazo.
    """
    import threading

    _preparar_ciclo_com_modo(monkeypatch, relogio, modo_inicial=modos.AULA)
    sincronizacao_comecou = threading.Event()
    camera_viu_em_paralelo = []

    def preparar_banco():
        sincronizacao_comecou.set()
        return False

    camera_original = m.Camera

    def camera_que_espera():
        camera_viu_em_paralelo.append(sincronizacao_comecou.wait(timeout=5))
        return camera_original()

    monkeypatch.setattr(m, "_preparar_banco_da_aula", preparar_banco)
    monkeypatch.setattr(m, "Camera", camera_que_espera)

    m.main()

    assert camera_viu_em_paralelo == [True]


def test_inicializa_o_banco_antes_de_sincronizar(monkeypatch):
    ordem = []
    monkeypatch.setattr(m, "inicializar_banco", lambda: ordem.append("inicializar"))
    monkeypatch.setattr(m, "_preparar_banco_da_aula", lambda: ordem.append("sincronizar") or True)

    assert m._inicializar_e_sincronizar_banco() is True
    assert ordem == ["inicializar", "sincronizar"]


class _AnalisadorFalso:
    """Faz o papel da IA: conta as chamadas e responde "escrevendo" pra todos."""

    def __init__(self):
        self.chamadas = 0

    def __call__(self, frame, caixas, hora_da_foto):
        self.chamadas += 1
        item = {"acao": "escrevendo", "atento": True, "motivo": "x"}
        return Veredito(hora_da_foto, tuple(caixas), tuple(item for _ in caixas))


def _rodar_com_ia(monkeypatch, frames, pedidos_ia, analisador, debug=True, fabrica=None):
    class DetectorComUmaPessoa:
        def detectar_pessoas_e_celulares(self, frame):
            return [(0, 0, 100, 200)], []

    instancias = _mockar_painel(monkeypatch, pedidos_ia=pedidos_ia)
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", debug)
    monkeypatch.setattr(m, "criar_analisador", fabrica if fabrica is not None else (lambda: analisador))
    monkeypatch.setattr(m, "Camera", lambda: CameraFalsa(frames=frames))
    monkeypatch.setattr(m, "Detector", DetectorComUmaPessoa)
    monkeypatch.setattr(m, "ExtractorLandmarks", ExtratorFalso)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    _mockar_mqtt(monkeypatch)
    m.main()
    return instancias


def test_ia_comeca_desligada_e_nada_sai_sem_a_tecla(monkeypatch):
    analisador = _AnalisadorFalso()
    instancias = _rodar_com_ia(monkeypatch, ["f1", "f2", "f3"], [], analisador)
    assert analisador.chamadas == 0
    dados = instancias[0].chamadas_desenhar[-1]
    assert dados["status_ia"] == "IA desligada"
    assert dados["acoes_ia"] == [None]


def test_tecla_i_liga_e_a_acao_aparece_no_frame_seguinte(monkeypatch):
    analisador = _AnalisadorFalso()
    instancias = _rodar_com_ia(monkeypatch, ["f1", "f2"], [True], analisador)
    assert analisador.chamadas == 1
    primeiro, segundo = instancias[0].chamadas_desenhar
    assert primeiro["acoes_ia"] == [None]
    assert segundo["acoes_ia"][0]["acao"] == "escrevendo"
    assert segundo["status_ia"] == "IA ligada"


def test_ia_ligada_grava_o_log_de_comparacao(monkeypatch):
    _rodar_com_ia(monkeypatch, ["f1", "f2"], [True], _AnalisadorFalso())
    with open(m.IA_VISAO_LOG_PATH, encoding="utf-8") as arquivo:
        linhas = arquivo.read().splitlines()
    assert len(linhas) == 1 and '"ia": "escrevendo"' in linhas[0]


def test_sem_chave_a_tecla_nao_liga(monkeypatch):
    instancias = _rodar_com_ia(monkeypatch, ["f1", "f2"], [True], None)
    assert instancias[0].chamadas_desenhar[-1]["status_ia"] == "IA indisponivel (sem chave)"


def test_sem_painel_a_ia_nem_e_criada(monkeypatch):
    criada = []
    instancias = _mockar_painel(monkeypatch)
    monkeypatch.setattr(m, "MOSTRAR_DEBUG", False)
    monkeypatch.setattr(m, "criar_analisador", lambda: criada.append("criou"))
    monkeypatch.setattr(m, "Camera", lambda: CameraFalsa(frames=["f1"]))
    monkeypatch.setattr(m, "Detector", DetectorFalso)
    monkeypatch.setattr(m, "ExtractorLandmarks", ExtratorFalso)
    monkeypatch.setattr(m, "Classificador", ClassificadorFalso)
    monkeypatch.setattr(m, "Agregador", AgregadorFalso)
    _mockar_banco(monkeypatch)
    _mockar_mqtt(monkeypatch)
    m.main()
    assert criada == [] and instancias == []


def test_tecla_i_fora_do_modo_aula_nao_envia(monkeypatch):
    # CUPCAM_MODO_INICIAL e "descanso" conferidos em cupcam/main.py:_modo_inicial
    # e cupcam/modos.py (05/10).
    monkeypatch.setenv("CUPCAM_MODO_INICIAL", "descanso")
    analisador = _AnalisadorFalso()
    instancias = _rodar_com_ia(monkeypatch, ["f1", "f2"], [True], analisador)
    assert analisador.chamadas == 0
    assert instancias[0].chamadas_desenhar[-1]["status_ia"] == "IA so no modo Aula"


def test_falha_ao_criar_analisador_nao_derruba_a_camera(monkeypatch):
    def fabrica_que_quebra():
        raise RuntimeError("chave=SEGREDO")

    instancias = _rodar_com_ia(monkeypatch, ["f1", "f2"], [True], None, fabrica=fabrica_que_quebra)
    assert len(instancias[0].chamadas_desenhar) == 2
    # A chave EXISTE; so' a criacao do cliente falhou: a janela nao pode
    # afirmar "sem chave" (mensagem de erro nunca afirma causa desconhecida).
    assert instancias[0].chamadas_desenhar[-1]["status_ia"] == "IA indisponivel (ver cupcam.log)"
    with open(m.LOG_PATH, encoding="utf-8") as arquivo:
        log = arquivo.read()
    assert "SEGREDO" not in log
    assert "sem GEMINI_API_KEY" not in log
    assert "nao consegui criar o cliente do Gemini: RuntimeError" in log


def test_encerramento_nao_espera_a_chamada_da_ia_em_andamento(monkeypatch):
    # O launcher mata o processo 10 s apos o pedido de parada (TerminateProcess
    # pula o finally): esperar ate' 5 s pelo Gemini atrasaria a sessao e o upload.
    esperas = []
    original = m.TrabalhadorEmSegundoPlano.encerrar

    def anotar(self, espera_maxima=5.0):
        if self._nome.startswith("ia-visao-"):
            esperas.append(espera_maxima)
        return original(self, espera_maxima)

    monkeypatch.setattr(m.TrabalhadorEmSegundoPlano, "encerrar", anotar)
    _rodar_com_ia(monkeypatch, ["f1"], [True], _AnalisadorFalso())
    # Todos os trabalhadores do grupo, nenhum espera.
    assert esperas == [0] * m.IA_VISAO_CHAMADAS_SIMULTANEAS


def test_professor_que_ligou_pelo_ambiente(monkeypatch):
    monkeypatch.setenv("CUPCAM_PROFESSOR_ID", "12")
    assert m._professor_que_ligou() == 12
    monkeypatch.setenv("CUPCAM_PROFESSOR_ID", "abc")
    assert m._professor_que_ligou() is None
    monkeypatch.delenv("CUPCAM_PROFESSOR_ID", raising=False)
    assert m._professor_que_ligou() is None
