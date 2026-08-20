from cupcam.config import YOLO_CLASSE_CELULAR, YOLO_CLASSE_PESSOA
from cupcam.vision.detector import Detector


class CaixaFalsa:
    def __init__(self, xyxy, classe, confianca):
        self.xyxy = [xyxy]
        self.cls = [classe]
        self.conf = [confianca]


class ResultadoFalso:
    def __init__(self, boxes):
        self.boxes = boxes


def _detector_com_deteccoes(caixas):
    detector = Detector.__new__(Detector)
    detector.modelo = lambda frame, classes, conf, verbose: [ResultadoFalso(caixas)]
    return detector


def test_separa_pessoas_e_celulares_por_classe():
    # Caixa do celular em tamanho realista (100x160): abaixo de
    # TAMANHO_MINIMO_CELULAR_PIXELS ela seria descartada, e este teste e' sobre
    # separar por CLASSE, nao sobre o filtro de tamanho.
    caixas = [
        CaixaFalsa((0, 0, 300, 400), YOLO_CLASSE_PESSOA, 0.9),
        CaixaFalsa((10, 10, 110, 170), YOLO_CLASSE_CELULAR, 0.9),
    ]
    detector = _detector_com_deteccoes(caixas)

    pessoas, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert pessoas == [(0, 0, 300, 400)]
    assert celulares == [(10, 10, 110, 170)]


def test_celular_com_confianca_abaixo_do_limiar_especifico_e_descartado():
    # A caixa de 20x20px e' descartada pelo tamanho minimo (< 80px de media),
    # nao pela confianca — 0.55 passa o limiar de 0.40 desde 19/08/2026.
    caixas = [
        CaixaFalsa((0, 0, 50, 50), YOLO_CLASSE_PESSOA, 0.55),
        CaixaFalsa((10, 10, 30, 30), YOLO_CLASSE_CELULAR, 0.55),
    ]
    detector = _detector_com_deteccoes(caixas)

    pessoas, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert pessoas == [(0, 0, 50, 50)]
    assert celulares == []


def test_sem_deteccoes_devolve_listas_vazias():
    detector = _detector_com_deteccoes([])

    pessoas, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert pessoas == []
    assert celulares == []


# ---------------------------------------------------------------------------
# Tamanho minimo do celular (19/08/2026)
#
# Celular com a capinha virada pra camera nao mostra tela, e o YOLO (treinado
# no COCO, onde "cell phone" aparece quase sempre de frente) cai pra confianca
# 0.05-0.65 — mas ACERTA a caixa. Eram 176 de 506 amostras reais descartadas
# assim, com o usuario visivelmente segurando o celular.
#
# Baixar a confianca sozinho ligaria um falso positivo do cenario (caixa
# 39x19px, 142 amostras).
#
# REVISADO com 1841 amostras (19/08, quatro distancias): o corte seco de 80px
# tambem descartava celular REAL a distancia de sala — 125 frames de ~52x103px
# com confianca mediana 0.84. A exigencia de confianca agora escala com o
# tamanho, em tres faixas:
#
#   < 40px       -> sempre fora (confianca maxima observada ali: 0.33)
#   40px a 80px  -> exige confianca >= 0.60 (separa 147 reais de 143 ruidos)
#   >= 80px      -> exige confianca >= 0.40 (celular perto, YOLO acerta facil)
# ---------------------------------------------------------------------------


def test_celular_grande_com_confianca_media_e_aceito():
    """O caso da capinha virada: caixa certa (120x180), confianca 0.45."""
    caixas = [CaixaFalsa((0, 0, 120, 180), YOLO_CLASSE_CELULAR, 0.45)]
    detector = _detector_com_deteccoes(caixas)

    _, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert celulares == [(0, 0, 120, 180)]


def test_celular_pequeno_e_descartado_mesmo_com_confianca_alta():
    """O falso positivo medido: 39x19px (media 29px), abaixo do minimo de 80px.

    Confianca alta de proposito — o tamanho tem que barrar sozinho.
    """
    caixas = [CaixaFalsa((200, 200, 239, 219), YOLO_CLASSE_CELULAR, 0.95)]
    detector = _detector_com_deteccoes(caixas)

    _, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert celulares == []


def test_celular_grande_com_confianca_muito_baixa_e_descartado():
    """0.30 fica abaixo do limiar de 0.40, mesmo com a caixa no tamanho certo."""
    caixas = [CaixaFalsa((0, 0, 120, 180), YOLO_CLASSE_CELULAR, 0.30)]
    detector = _detector_com_deteccoes(caixas)

    _, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert celulares == []


def test_celular_medio_com_confianca_alta_e_aceito():
    """Celular a distancia de sala: 52x103px com confianca 0.84.

    O caso que o corte seco de 80px perdia — 125 frames medidos na camera real
    com o usuario visivelmente segurando o celular afastado.
    """
    caixas = [CaixaFalsa((10, 10, 62, 113), YOLO_CLASSE_CELULAR, 0.84)]
    detector = _detector_com_deteccoes(caixas)

    _, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert celulares == [(10, 10, 62, 113)]


def test_celular_medio_com_confianca_de_ruido_e_descartado():
    """Na faixa media a confianca tipica do fantasma nao basta.

    Medido de maos vazias: as caixas que o YOLO inventa tem confianca mediana
    0.105. Sem exigencia extra nessa faixa de tamanho elas entrariam como
    celular.
    """
    caixas = [CaixaFalsa((10, 10, 62, 113), YOLO_CLASSE_CELULAR, 0.11)]
    detector = _detector_com_deteccoes(caixas)

    _, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert celulares == []


def test_o_fantasma_mais_confiante_medido_continua_barrado():
    """O pior caso real: 35x40px com confianca 0.548, de maos vazias.

    A sessao sem celular nenhum (19/08, 1482 frames) produziu 223 caixas que o
    YOLO inventou. A mais confiante de todas e' esta — e quem a barra e' o PISO
    de tamanho, nao a confianca: 35px de lado menor fica abaixo dos 40px.

    E' por isso que os dois parametros andam juntos. Baixar o piso pra 35px
    deixaria justamente este frame entrar, e sem ganhar um unico frame de
    celular real em troca (medido: 511 aceitos com piso 40, 35 ou 30).
    """
    caixas = [CaixaFalsa((0, 0, 35, 40), YOLO_CLASSE_CELULAR, 0.548)]
    detector = _detector_com_deteccoes(caixas)

    _, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert celulares == []


def test_caixa_abaixo_do_piso_absoluto_e_descartada_com_qualquer_confianca():
    """35x35px (lado menor abaixo de 40) fica fora mesmo com confianca 0.99.

    E' o piso que segura o fantasma agora que a faixa media ficou permissiva:
    nenhuma amostra real abaixo de 40px passou de 0.33 de confianca.
    """
    caixas = [CaixaFalsa((0, 0, 35, 35), YOLO_CLASSE_CELULAR, 0.99)]
    detector = _detector_com_deteccoes(caixas)

    _, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert celulares == []


def test_o_tamanho_minimo_usa_a_media_das_duas_dimensoes():
    """Caixa comprida e fina: 200x20 tem media 110px, mas o lado curto reprova.

    O falso positivo do cenario e' exatamente esse formato (deitado, proporcao
    0,49), entao a media sozinha nao serve — o lado menor tambem tem que ter
    tamanho de celular.
    """
    caixas = [CaixaFalsa((0, 0, 200, 20), YOLO_CLASSE_CELULAR, 0.9)]
    detector = _detector_com_deteccoes(caixas)

    _, celulares = detector.detectar_pessoas_e_celulares(frame=None)

    assert celulares == []


# ---------------------------------------------------------------------------
# O "conf" da chamada ao YOLO (19/08/2026)
#
# O parametro corta na origem, antes da classe ser conhecida. Passar o limiar de
# pessoa (0.50) matava 7% do celular real medido antes de qualquer filtro nosso
# rodar — o limiar de celular (0.40) ficava inalcancavel.
# ---------------------------------------------------------------------------


class ModeloEspiao:
    """Registra com que "conf" o YOLO foi chamado."""

    def __init__(self, caixas):
        self.caixas = caixas
        self.conf_recebido = None

    def __call__(self, frame, classes, conf, verbose):
        self.conf_recebido = conf
        return [ResultadoFalso(self.caixas)]


def test_yolo_e_chamado_com_o_menor_dos_dois_limiares():
    from cupcam.config import YOLO_CONFIANCA_MINIMA_CELULAR

    detector = Detector.__new__(Detector)
    detector.modelo = ModeloEspiao([])

    detector.detectar_pessoas_e_celulares(frame=None, confianca_minima=0.5)

    assert detector.modelo.conf_recebido == YOLO_CONFIANCA_MINIMA_CELULAR
    assert detector.modelo.conf_recebido < 0.5


def test_pessoa_abaixo_do_proprio_limiar_e_descartada():
    """O "conf" mais baixo nao pode afrouxar a deteccao de PESSOA."""
    caixas = [
        CaixaFalsa((0, 0, 300, 400), YOLO_CLASSE_PESSOA, 0.45),  # < 0.5
        CaixaFalsa((10, 10, 110, 170), YOLO_CLASSE_PESSOA, 0.90),
    ]
    detector = _detector_com_deteccoes(caixas)

    pessoas, _ = detector.detectar_pessoas_e_celulares(frame=None, confianca_minima=0.5)

    assert pessoas == [(10, 10, 110, 170)]


def test_celular_entre_os_dois_limiares_e_aceito():
    """0.45 fica abaixo do limiar de pessoa e acima do de celular."""
    caixas = [CaixaFalsa((0, 0, 120, 180), YOLO_CLASSE_CELULAR, 0.45)]
    detector = _detector_com_deteccoes(caixas)

    _, celulares = detector.detectar_pessoas_e_celulares(frame=None, confianca_minima=0.5)

    assert celulares == [(0, 0, 120, 180)]
