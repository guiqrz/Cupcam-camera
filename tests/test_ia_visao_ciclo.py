import json

from cupcam.concorrencia import TrabalhadorEmSegundoPlano
from cupcam.ia_visao import log_comparacao
from cupcam.ia_visao.ciclo import rodar_ciclo
from cupcam.ia_visao.estado import EstadoIaVisao
from cupcam.ia_visao.veredito import ERRO_TIMEOUT, Veredito

ESCREVENDO = {"acao": "escrevendo", "atento": True, "motivo": "caneta no caderno"}
LENDO = {"acao": "lendo", "atento": True, "motivo": "folha"}


def _estado_ligado():
    estado = EstadoIaVisao(disponivel=True, intervalo_s=3, validade_s=15, pausa_limite_s=60)
    estado.alternar()
    return estado


def _trabalhador(itens_por_caixa, erro=None):
    """Trabalhador sincrono com uma analise falsa que responde `itens_por_caixa`."""
    chamadas = []

    def analisar(frame, caixas, hora_da_foto):
        chamadas.append((frame, list(caixas), hora_da_foto))
        itens = () if erro else tuple(itens_por_caixa[: len(caixas)])
        return Veredito(hora_da_foto, tuple(caixas), itens, 1.5, 1300, 60, erro)

    return TrabalhadorEmSegundoPlano(analisar, "ia-visao", em_thread=False), chamadas


def test_desligada_nao_envia_nem_copia_o_frame(tmp_path):
    estado = EstadoIaVisao(disponivel=True)
    trabalhador, chamadas = _trabalhador([ESCREVENDO])
    copias = []
    acoes = rodar_ciclo(
        estado, trabalhador, lambda: copias.append(1), [(0, 0, 100, 100)], True, ([], []), tmp_path / "l.jsonl"
    )
    assert chamadas == [] and copias == [] and acoes == [None]


def test_ligada_envia_e_devolve_acao_na_caixa_certa_depois_de_mexer(tmp_path):
    estado = _estado_ligado()
    trabalhador, chamadas = _trabalhador([ESCREVENDO, LENDO])
    rodar_ciclo(
        estado, trabalhador, lambda: "frame", [(0, 0, 100, 200), (300, 0, 400, 200)], True, ([], []),
        tmp_path / "l.jsonl",
    )
    assert chamadas[0][0] == "frame"
    # Proximo frame: as duas pessoas se mexeram um pouco e o YOLO inverteu a ordem.
    acoes = rodar_ciclo(
        estado, trabalhador, lambda: "frame", [(305, 0, 405, 200), (5, 0, 105, 200)], True, ([], []),
        tmp_path / "l.jsonl",
    )
    assert acoes == [LENDO, ESCREVENDO]


def test_sem_pessoa_nao_envia(tmp_path):
    trabalhador, chamadas = _trabalhador([ESCREVENDO])
    assert rodar_ciclo(_estado_ligado(), trabalhador, lambda: "f", [], True, ([], []), tmp_path / "l") == []
    assert chamadas == []


def test_sem_trabalhador_so_devolve_vazio(tmp_path):
    estado = EstadoIaVisao(disponivel=False)
    assert rodar_ciclo(estado, None, lambda: "f", [(0, 0, 9, 9)], True, ([], []), tmp_path / "l") == [None]


def test_log_tem_rotulo_local_e_da_ia_sem_imagem_nem_motivo(tmp_path):
    caminho = tmp_path / "comparacao.jsonl"
    trabalhador, _ = _trabalhador([ESCREVENDO])
    leitura_local = ([(2, 0, 102, 200)], ["desatento"])
    rodar_ciclo(_estado_ligado(), trabalhador, lambda: "f", [(0, 0, 100, 200)], True, leitura_local, caminho)

    linhas = caminho.read_text(encoding="utf-8").splitlines()
    assert len(linhas) == 1
    linha = json.loads(linhas[0])
    assert set(linha) == {
        "hora_da_foto", "hora", "modelo", "latencia_s", "tokens_entrada", "tokens_saida", "erro", "pessoas",
    }
    assert linha["pessoas"] == [{"indice": 0, "local": "desatento", "ia": "escrevendo", "atento": True}]
    assert "motivo" not in linhas[0] and "caneta" not in linhas[0]


def test_falha_tambem_vai_pro_log_e_nao_mostra_nada(tmp_path):
    caminho = tmp_path / "comparacao.jsonl"
    trabalhador, _ = _trabalhador([ESCREVENDO], erro=ERRO_TIMEOUT)
    acoes = rodar_ciclo(_estado_ligado(), trabalhador, lambda: "f", [(0, 0, 100, 200)], True, ([], []), caminho)
    linha = json.loads(caminho.read_text(encoding="utf-8"))
    assert linha["erro"] == "timeout" and linha["pessoas"][0]["ia"] is None
    assert acoes == [None]


def test_log_sem_permissao_nao_derruba_a_camera(tmp_path, monkeypatch):
    # Captura direto no logger: o main desliga `propagate` do logger "cupcam"
    # (cupcam/main.py:_configurar_logging), entao o caplog nao veria o aviso
    # quando este teste roda depois de um teste do main.
    avisos = []
    monkeypatch.setattr(log_comparacao.logger, "warning", avisos.append)
    pasta_no_lugar_do_arquivo = tmp_path / "e_uma_pasta"
    pasta_no_lugar_do_arquivo.mkdir()
    trabalhador, _ = _trabalhador([ESCREVENDO])
    acoes = rodar_ciclo(
        _estado_ligado(), trabalhador, lambda: "f", [(0, 0, 100, 200)], True, ([], []), pasta_no_lugar_do_arquivo
    )
    assert acoes == [ESCREVENDO]
    assert len(avisos) == 1 and "[ia-visao] nao consegui gravar o log" in avisos[0]


def test_montar_linha_com_menos_rotulos_locais_que_caixas():
    veredito = Veredito(10.0, ((0, 0, 1, 1), (5, 5, 6, 6)), (LENDO, None))
    linha = log_comparacao.montar_linha(veredito, ["atento"])
    assert linha["pessoas"][1] == {"indice": 1, "local": None, "ia": None, "atento": None}


class _TrabalhadorLento:
    """Aceita o envio mas so' entrega o veredito numa coleta posterior (como a thread real)."""

    def __init__(self):
        self.ocupado = False
        self._pedido = None
        self._pronto = None

    def enviar(self, frame, caixas, hora_da_foto):
        self._pedido = (caixas, hora_da_foto)
        self.ocupado = True
        return True

    def terminar(self):
        caixas, hora = self._pedido
        self._pronto = Veredito(hora, tuple(caixas), tuple(ESCREVENDO for _ in caixas), 2.0, 1300, 60, None)
        self.ocupado = False

    def coletar(self):
        pronto, self._pronto = self._pronto, None
        return pronto


def test_log_usa_o_rotulo_local_do_momento_do_envio(tmp_path):
    caminho = tmp_path / "comparacao.jsonl"
    estado = _estado_ligado()
    trabalhador = _TrabalhadorLento()
    caixas = [(0, 0, 100, 200)]
    # Na hora da foto a pessoa estava "atento"...
    rodar_ciclo(estado, trabalhador, lambda: "f", caixas, True, (caixas, ["atento"]), caminho)
    trabalhador.terminar()
    # ...e quando a resposta chega, segundos depois, o local ja' diz "desatento".
    rodar_ciclo(estado, trabalhador, lambda: "f", caixas, True, (caixas, ["desatento"]), caminho)

    linha = json.loads(caminho.read_text(encoding="utf-8"))
    assert linha["pessoas"][0]["local"] == "atento"


def test_sair_do_modo_aula_tira_a_acao_da_tela(tmp_path):
    estado = _estado_ligado()
    trabalhador, _ = _trabalhador([ESCREVENDO])
    caixas = [(0, 0, 100, 200)]
    caminho = tmp_path / "l.jsonl"
    rodar_ciclo(estado, trabalhador, lambda: "f", caixas, True, ([], []), caminho)
    assert rodar_ciclo(estado, trabalhador, lambda: "f", caixas, True, ([], []), caminho) == [ESCREVENDO]
    assert rodar_ciclo(estado, trabalhador, lambda: "f", caixas, False, ([], []), caminho) == [None]


class _GrupoFalso:
    """Varias chamadas no ar; o teste decide a ordem em que voltam."""

    def __init__(self):
        self.ocupado = False
        self.pedidos = []
        self._prontos = []

    def enviar(self, frame, caixas, hora_da_foto):
        self.pedidos.append((tuple(caixas), hora_da_foto))
        return True

    def terminar(self, indice, item):
        caixas, hora = self.pedidos[indice]
        self._prontos.append(Veredito(hora, caixas, (item,), 2.0, 1300, 60, None))

    def coletar(self):
        return self._prontos.pop(0) if self._prontos else None


def test_envia_de_novo_sem_esperar_a_resposta_anterior(tmp_path, relogio):
    estado = _estado_ligado()
    grupo = _GrupoFalso()
    caixas = [(0, 0, 100, 200)]
    caminho = tmp_path / "l.jsonl"
    rodar_ciclo(estado, grupo, lambda: "f", caixas, True, ([], []), caminho)
    relogio["agora"] = 3.0
    rodar_ciclo(estado, grupo, lambda: "f", caixas, True, ([], []), caminho)
    assert len(grupo.pedidos) == 2


def test_colhe_todas_as_respostas_do_ciclo_e_mostra_a_da_foto_mais_nova(tmp_path, relogio, monkeypatch):
    horas = iter([100.0, 103.0])
    monkeypatch.setattr("cupcam.ia_visao.ciclo.time.time", lambda: next(horas))
    estado = _estado_ligado()
    grupo = _GrupoFalso()
    caixas = [(0, 0, 100, 200)]
    caminho = tmp_path / "l.jsonl"
    rodar_ciclo(estado, grupo, lambda: "f", caixas, True, (caixas, ["atento"]), caminho)
    relogio["agora"] = 3.0
    rodar_ciclo(estado, grupo, lambda: "f", caixas, True, (caixas, ["desatento"]), caminho)
    # As duas voltam no mesmo ciclo, a mais nova primeiro.
    grupo.terminar(1, LENDO)
    grupo.terminar(0, ESCREVENDO)
    grupo.ocupado = True  # nao envia de novo neste ciclo
    acoes = rodar_ciclo(estado, grupo, lambda: "f", caixas, True, ([], []), caminho)
    assert acoes == [LENDO]
    linhas = [json.loads(l) for l in caminho.read_text(encoding="utf-8").splitlines()]
    # As duas vao pro log, cada uma com o rotulo local da SUA foto.
    assert [(l["hora_da_foto"], l["pessoas"][0]["local"]) for l in linhas] == [(103.0, "desatento"), (100.0, "atento")]
