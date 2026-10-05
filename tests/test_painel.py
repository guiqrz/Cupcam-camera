import numpy as np
import pytest

import cupcam.visualizacao.painel as painel_mod
from cupcam.visualizacao.painel import Painel


class CV2Falso:
    """Substitui o cv2 usado pelo painel — nunca deve abrir janela de verdade.

    Registra tudo que foi desenhado (retangulos preenchidos ou nao, textos) e a
    tecla a devolver, no mesmo espirito do CV2Falso de test_main.py.
    """

    FONT_HERSHEY_SIMPLEX = 0
    # Valores reais do OpenCV, pra os bits combinados (NORMAL | KEEPRATIO) baterem.
    WINDOW_NORMAL = 0x00000000
    WINDOW_KEEPRATIO = 0x00000000
    WINDOW_GUI_EXPANDED = 0x00000000
    WND_PROP_FULLSCREEN = 0
    WINDOW_FULLSCREEN = 1

    def __init__(self):
        self.janelas_criadas = []  # (nome, flags) de cada namedWindow
        self.propriedades = []     # (nome, prop, valor) de cada setWindowProperty
        self.retangulos = []  # (pt1, pt2, cor, espessura)
        self.textos = []      # so' o texto, pra facilitar as asserções
        self.imshow_chamado = False
        self.imshow_shape = None  # shape do canvas passado pro imshow
        self.destroy_chamado = False
        self.tecla_a_devolver = -1  # -1 = nenhuma tecla, igual ao waitKey real

    def rectangle(self, imagem, pt1, pt2, cor, espessura):
        self.retangulos.append((pt1, pt2, cor, espessura))

    def putText(self, imagem, texto, pos, fonte, escala, cor, espessura):
        self.textos.append(texto)

    def imshow(self, nome_janela, canvas):
        self.imshow_chamado = True
        self.imshow_shape = canvas.shape

    def waitKey(self, ms):
        return self.tecla_a_devolver

    def destroyAllWindows(self):
        self.destroy_chamado = True

    def namedWindow(self, nome_janela, flags):
        self.janelas_criadas.append((nome_janela, flags))

    def setWindowProperty(self, nome_janela, prop, valor):
        self.propriedades.append((nome_janela, prop, valor))

    def resizeWindow(self, nome_janela, largura, altura):
        pass


@pytest.fixture
def cv2_falso(monkeypatch):
    falso = CV2Falso()
    monkeypatch.setattr(painel_mod, "cv2", falso)
    return falso


def _frame():
    return np.zeros((480, 640, 3), dtype=np.uint8)


def _dados(**overrides):
    """Monta um dict de dados valido com todas as chaves, permitindo sobrescrever."""
    base = {
        "boxes": [],
        "rotulos": [],
        "boxes_celulares": [],
        "reconhecimentos": None,
        "resultado": None,
        "ras_presentes": set(),
        "total_esperado": None,
        "fps": None,
        "mqtt_conectado": False,
        "modo_calibracao": False,
    }
    base.update(overrides)
    return base


def test_desenha_caixa_rotulo_por_pessoa_e_caixa_de_celular(cv2_falso):
    painel = Painel("sala_32A", nome_turma="32TB - Biologia", sessao_id=7)

    dados = _dados(
        boxes=[(0, 0, 10, 10)],
        rotulos=["atento"],
        boxes_celulares=[(20, 20, 30, 30)],
    )
    painel.desenhar(_frame(), dados)

    # cor magenta (255,0,255) e' exclusiva do celular — serve pra distinguir das
    # caixas de pessoa nos retangulos com contorno (espessura 2, nao -1).
    contornos = [r for r in cv2_falso.retangulos if r[3] == 2]
    cores_contorno = [r[2] for r in contornos]
    assert (0, 200, 0) in cores_contorno       # caixa da pessoa (verde/atento)
    assert (255, 0, 255) in cores_contorno      # caixa do celular (magenta)
    assert "atento" in cv2_falso.textos
    assert cv2_falso.imshow_chamado is True
    # Canvas = video (640) + lateral (320) de largura, mesma altura.
    assert cv2_falso.imshow_shape == (480, 960, 3)


def test_pessoa_sem_rotulo_ainda_vira_caixa_neutra_sem_texto(cv2_falso):
    """Com a pose em segundo plano, quem acabou de entrar no video ainda nao
    tem rotulo (None). A caixa aparece, fina e cinza, e nenhum texto e' escrito
    — nem "None", nem um rotulo emprestado de outra pessoa."""
    painel = Painel("sala_32A")

    painel.desenhar(_frame(), _dados(boxes=[(0, 0, 10, 10), (50, 0, 60, 10)], rotulos=["atento", None]))

    contornos_de_pessoa = [r for r in cv2_falso.retangulos if r[3] in (1, 2) and r[0] != r[1]]
    assert ((50, 0), (60, 10), painel_mod.COR_INATIVO, 1) in contornos_de_pessoa
    assert "atento" in cv2_falso.textos
    assert None not in cv2_falso.textos
    assert "None" not in cv2_falso.textos


def test_caixa_sem_reconhecimento_casado_nao_escreve_identidade(cv2_falso):
    """O main leva o ultimo reconhecimento pras caixas atuais; caixa sem par
    chega como None e simplesmente fica sem RA."""
    painel = Painel("sala_32A")
    reconhecido = {"ra": "32TB-01", "similaridade": 0.9, "ra_candidato": "32TB-01"}

    painel.desenhar(
        _frame(),
        _dados(
            boxes=[(0, 0, 10, 10), (50, 0, 60, 10)],
            rotulos=["atento", "atento"],
            reconhecimentos=[reconhecido, None],
        ),
    )

    assert cv2_falso.textos.count("RA 32TB-01") == 1


def test_barras_de_percentual_aparecem_quando_ha_resultado(cv2_falso):
    painel = Painel("sala_32A")

    resultado = {
        "media_pessoas_por_frame": 2.0,
        "percentuais": {"atento": 0.6, "desatento": 0.3, "usando_celular": 0.1},
    }
    painel.desenhar(_frame(), _dados(resultado=resultado))

    assert "atento 60%" in cv2_falso.textos
    assert "desatento 30%" in cv2_falso.textos
    assert "Desatencao total: 40%" in cv2_falso.textos  # desatento + usando_celular
    # Cada classe desenha um trilho de fundo + preenchimento (retangulos -1).
    preenchidos = [r for r in cv2_falso.retangulos if r[3] == -1]
    assert len(preenchidos) >= 3


def test_aguardando_dados_sem_resultado(cv2_falso):
    painel = Painel("sala_32A")
    painel.desenhar(_frame(), _dados(resultado=None))

    assert "aguardando dados..." in cv2_falso.textos


def test_chamada_mostra_n_de_m_e_lista_ras(cv2_falso):
    painel = Painel("sala_32A", nome_turma="32TB - Biologia")

    dados = _dados(
        ras_presentes={"32TB-01", "32TB-02"},
        total_esperado=5,
    )
    painel.desenhar(_frame(), dados)

    assert "Presentes: 2/5" in cv2_falso.textos
    assert "  32TB-01" in cv2_falso.textos
    assert "  32TB-02" in cv2_falso.textos


def test_chamada_resume_excedente_de_ras(cv2_falso):
    painel = Painel("sala_32A")

    ras = {f"32TB-{i:02d}" for i in range(1, 10)}  # 9 alunos, limite de listagem e' 6
    painel.desenhar(_frame(), _dados(ras_presentes=ras, total_esperado=10))

    assert "Presentes: 9/10" in cv2_falso.textos
    assert "  +3 outros" in cv2_falso.textos  # 9 - 6 listados


def test_secao_de_chamada_ausente_quando_total_esperado_none(cv2_falso):
    painel = Painel("sala_32A")
    painel.desenhar(_frame(), _dados(total_esperado=None, ras_presentes=set()))

    assert not any(texto.startswith("Presentes:") for texto in cv2_falso.textos)


def test_tecla_q_devolve_true(cv2_falso):
    cv2_falso.tecla_a_devolver = ord("q")
    painel = Painel("sala_32A")
    assert painel.desenhar(_frame(), _dados()) is True


def test_outra_tecla_devolve_false(cv2_falso):
    cv2_falso.tecla_a_devolver = ord("x")
    painel = Painel("sala_32A")
    assert painel.desenhar(_frame(), _dados()) is False


def test_janela_e_criada_redimensionavel_uma_vez_so(cv2_falso):
    # Sem namedWindow o imshow cria janela de tamanho FIXO: maximizada, o painel
    # ficava num canto e o resto da tela era cinza (relatado em 01/10/2026).
    painel = Painel("sala_32A")
    painel.desenhar(_frame(), _dados())
    painel.desenhar(_frame(), _dados())
    assert cv2_falso.janelas_criadas == [("CUPCAM - Painel", painel_mod.FLAGS_DA_JANELA)]


def test_tecla_f_alterna_tela_cheia(cv2_falso):
    painel = Painel("sala_32A")
    cv2_falso.tecla_a_devolver = ord("f")
    assert painel.desenhar(_frame(), _dados()) is False  # f nao fecha o painel
    painel.desenhar(_frame(), _dados())
    assert cv2_falso.propriedades == [
        ("CUPCAM - Painel", cv2_falso.WND_PROP_FULLSCREEN, cv2_falso.WINDOW_FULLSCREEN),
        ("CUPCAM - Painel", cv2_falso.WND_PROP_FULLSCREEN, painel_mod.JANELA_NORMAL),
    ]


def test_legenda_mostra_a_tecla_da_tela_cheia(cv2_falso):
    Painel("sala_32A").desenhar(_frame(), _dados())
    assert "q = sair  f = tela cheia  i = IA" in cv2_falso.textos


def test_modo_calibracao_mostra_similaridade_do_reconhecido(cv2_falso):
    painel = Painel("sala_32A")

    reconhecimentos = [{"ra": "32TB-01", "similaridade": 0.62, "ra_candidato": "32TB-01"}]
    dados = _dados(
        boxes=[(0, 0, 10, 10)],
        rotulos=["atento"],
        reconhecimentos=reconhecimentos,
        modo_calibracao=True,
    )
    painel.desenhar(_frame(), dados)

    assert "RA 32TB-01 (0.62)" in cv2_falso.textos
    assert "MODO CALIBRACAO" in cv2_falso.textos


def test_modo_calibracao_mostra_candidato_abaixo_do_limiar(cv2_falso):
    painel = Painel("sala_32A")

    # ra None (abaixo do limiar) mas com candidato comparado — o painel deve mostrar
    # o "? candidato (nota)" pra o usuario ver a similaridade real na calibracao.
    reconhecimentos = [{"ra": None, "similaridade": 0.41, "ra_candidato": "32TB-01"}]
    dados = _dados(
        boxes=[(0, 0, 10, 10)],
        rotulos=["indeterminado"],
        reconhecimentos=reconhecimentos,
        modo_calibracao=True,
    )
    painel.desenhar(_frame(), dados)

    assert "? 32TB-01 (0.41)" in cv2_falso.textos


def test_ra_reconhecido_sem_calibracao_nao_mostra_similaridade(cv2_falso):
    painel = Painel("sala_32A")

    reconhecimentos = [{"ra": "32TB-01", "similaridade": 0.62, "ra_candidato": "32TB-01"}]
    dados = _dados(
        boxes=[(0, 0, 10, 10)],
        rotulos=["atento"],
        reconhecimentos=reconhecimentos,
        modo_calibracao=False,
    )
    painel.desenhar(_frame(), dados)

    assert "RA 32TB-01" in cv2_falso.textos
    assert "RA 32TB-01 (0.62)" not in cv2_falso.textos


def test_fechar_chama_destroy_all_windows(cv2_falso):
    painel = Painel("sala_32A")
    painel.fechar()
    assert cv2_falso.destroy_chamado is True


def test_nao_quebra_com_dados_vazios(cv2_falso):
    """0 pessoas, reconhecimentos None, fps None, sem turma — o painel ainda desenha."""
    painel = Painel("sala_32A")
    resultado = painel.desenhar(_frame(), _dados())

    assert resultado is False
    assert cv2_falso.imshow_chamado is True
    assert "FPS: --" in cv2_falso.textos
    assert "sem turma agendada" in cv2_falso.textos


def test_status_mqtt_reflete_conexao(cv2_falso):
    painel = Painel("sala_32A")

    painel.desenhar(_frame(), _dados(mqtt_conectado=True))
    assert "MQTT: ok" in cv2_falso.textos

    painel.desenhar(_frame(), _dados(mqtt_conectado=False))
    assert "MQTT: offline" in cv2_falso.textos


def test_fps_formatado_com_uma_casa(cv2_falso):
    painel = Painel("sala_32A")
    painel.desenhar(_frame(), _dados(fps=14.37))
    assert "FPS: 14.4" in cv2_falso.textos


def test_tecla_i_vira_pedido_consumido_uma_vez_e_nao_sai(cv2_falso):
    painel = Painel("sala_1")
    cv2_falso.tecla_a_devolver = ord("i")
    assert painel.desenhar(_frame(), _dados()) is False
    assert painel.consumir_pedido_ia() is True
    assert painel.consumir_pedido_ia() is False


def test_sem_tecla_nao_ha_pedido_de_ia(cv2_falso):
    painel = Painel("sala_1")
    painel.desenhar(_frame(), _dados())
    assert painel.consumir_pedido_ia() is False


def test_acao_da_ia_escrita_na_caixa_da_pessoa(cv2_falso):
    painel = Painel("sala_1")
    dados = _dados(
        boxes=[(0, 0, 100, 200), (200, 0, 300, 200)],
        rotulos=["desatento", "atento"],
        acoes_ia=[{"acao": "escrevendo", "atento": True, "motivo": "x"}, None],
        status_ia="IA ligada",
    )
    painel.desenhar(_frame(), dados)
    assert "IA: escrevendo" in cv2_falso.textos
    assert sum(t.startswith("IA: ") for t in cv2_falso.textos) == 1
    assert "IA ligada" in cv2_falso.textos


def test_sem_chaves_da_ia_o_painel_funciona_como_antes(cv2_falso):
    painel = Painel("sala_1")
    painel.desenhar(_frame(), _dados(boxes=[(0, 0, 10, 10)], rotulos=["atento"]))
    assert not any(t.startswith("IA") for t in cv2_falso.textos)
