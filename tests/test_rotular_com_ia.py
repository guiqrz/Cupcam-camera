"""Testes da rotulagem por IA (tools/rotular_com_ia.py).

A IA e' substituida por dubles: o valor a testar aqui e' a ORQUESTRACAO — o que
acontece quando a resposta vem torta, quando a imagem sumiu, e o que e' gravado
no CSV final. A qualidade do rotulo em si so' se mede contra a API real, com
--limite pequeno.

O teste mais importante do arquivo e' o da trava de consentimento: sem ela, o
script poderia ser apontado por descuido pra uma pasta com imagem de sala real.
"""

import csv

import pytest

import tools.rotular_com_ia as rot


class RespostaFalsa:
    def __init__(self, texto):
        self.text = texto


class ModelosFalsos:
    """Devolve as respostas na ordem, e registra o que recebeu."""

    def __init__(self, respostas):
        self.respostas = list(respostas)
        self.chamadas = []

    def generate_content(self, model, contents, config=None):
        self.chamadas.append({"model": model, "contents": contents})
        return RespostaFalsa(self.respostas.pop(0) if self.respostas else "")


class ClienteFalso:
    def __init__(self, respostas):
        self.models = ModelosFalsos(respostas)


def montar_coleta(tmp_path, classes, com_imagem=True):
    """Um CSV no formato da coleta + os JPEGs correspondentes."""
    csv_path = tmp_path / "coords_pose_teste.csv"
    pasta = tmp_path / "coords_pose_teste_imagens"
    pasta.mkdir()

    campos = ["imagem", "classe", "pose_x0", "pose_y0"]
    with open(csv_path, "w", newline="", encoding="utf-8") as arquivo:
        escritor = csv.DictWriter(arquivo, fieldnames=campos)
        escritor.writeheader()
        for indice, classe in enumerate(classes):
            nome = f"{indice:06d}.jpg"
            if com_imagem:
                (pasta / nome).write_bytes(b"jpeg-falso")
            escritor.writerow(
                {
                    "imagem": nome if com_imagem else "",
                    "classe": classe,
                    "pose_x0": "0.5",
                    "pose_y0": "0.5",
                }
            )
    return csv_path


def ligar_ia(monkeypatch, respostas):
    """Substitui o SDK do Google e a chave, sem tocar na rede."""
    cliente = ClienteFalso(respostas)
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")

    import types as tipos_py

    genai_falso = tipos_py.ModuleType("google.genai")
    genai_falso.Client = lambda api_key: cliente
    types_falso = tipos_py.ModuleType("google.genai.types")
    types_falso.Part = tipos_py.SimpleNamespace(
        from_bytes=lambda data, mime_type: {"dados": data, "tipo": mime_type}
    )
    google = tipos_py.ModuleType("google")
    google.genai = genai_falso
    genai_falso.types = types_falso

    monkeypatch.setitem(__import__("sys").modules, "google", google)
    monkeypatch.setitem(__import__("sys").modules, "google.genai", genai_falso)
    monkeypatch.setitem(__import__("sys").modules, "google.genai.types", types_falso)
    return cliente


def ler(csv_path):
    with open(csv_path, newline="", encoding="utf-8") as arquivo:
        return list(csv.DictReader(arquivo))


# --- A trava de privacidade --------------------------------------------------


def test_sem_confirmacao_explicita_nada_e_enviado(tmp_path, monkeypatch):
    """O teste mais importante do arquivo.

    Sem esta trava, apontar o script pra pasta errada manda imagem de sala de
    aula real pra uma API de terceiro — e nao ha como desfazer um envio.
    """
    csv_path = montar_coleta(tmp_path, ["atento"])
    cliente = ligar_ia(monkeypatch, ['{"rotulo": "desatento"}'])
    monkeypatch.setattr("builtins.input", lambda _: "sim")  # qualquer coisa != confirmo

    with pytest.raises(SystemExit, match="Cancelado"):
        rot.rotular(csv_path)

    assert cliente.models.chamadas == [], "nao pode ter chamado a API"
    assert not (tmp_path / "coords_pose_teste_ia.csv").exists()


def test_confirmar_exige_a_palavra_exata(tmp_path, monkeypatch):
    csv_path = montar_coleta(tmp_path, ["atento"])
    ligar_ia(monkeypatch, ['{"rotulo": "atento"}'])
    monkeypatch.setattr("builtins.input", lambda _: "  CONFIRMO  ")

    rot.rotular(csv_path)  # nao levanta: aceita espaco e maiuscula


# --- O CSV de saida ----------------------------------------------------------


def test_o_csv_original_nunca_e_alterado(tmp_path, monkeypatch):
    """Se a rotulagem sair ruim, o dado humano precisa continuar la' pra
    comparar — a comparacao e' o que diz se valeu a pena."""
    csv_path = montar_coleta(tmp_path, ["atento", "atento"])
    antes = csv_path.read_text(encoding="utf-8")
    ligar_ia(monkeypatch, ['{"rotulo": "desatento"}'] * 2)

    saida = rot.rotular(csv_path, confirmar=False)

    assert csv_path.read_text(encoding="utf-8") == antes
    assert saida.name == "coords_pose_teste_ia.csv"
    assert [linha["classe"] for linha in ler(saida)] == ["desatento", "desatento"]


def test_as_features_da_pose_atravessam_intactas(tmp_path, monkeypatch):
    """So' a coluna `classe` muda. Mexer numa coordenada faria o modelo treinar
    em cima de dado corrompido, sem nenhum sinal de que algo saiu errado."""
    csv_path = montar_coleta(tmp_path, ["atento"])
    ligar_ia(monkeypatch, ['{"rotulo": "desatento"}'])

    saida = rot.rotular(csv_path, confirmar=False)

    linha = ler(saida)[0]
    assert linha["pose_x0"] == "0.5"
    assert linha["pose_y0"] == "0.5"
    assert linha["imagem"] == "000000.jpg"


# --- Resposta ruim da IA -----------------------------------------------------


def test_rotulo_fora_da_lista_e_descartado(tmp_path, monkeypatch):
    """"indefinido", "talvez atento" ou prosa nao viram rotulo.

    Inventar o que o modelo quis dizer e' como dado ruim entra sem ninguem ver.
    """
    csv_path = montar_coleta(tmp_path, ["atento", "atento", "atento"])
    ligar_ia(
        monkeypatch,
        ['{"rotulo": "indefinido"}', '{"rotulo": "sonolento"}', "nao sei dizer"],
    )

    saida = rot.rotular(csv_path, confirmar=False)

    # Todas mantiveram o rotulo humano: nenhuma resposta era valida.
    assert [linha["classe"] for linha in ler(saida)] == ["atento"] * 3


def test_json_quebrado_nao_derruba_a_rodada(tmp_path, monkeypatch):
    """Uma resposta ruim no meio de 4.500 nao pode abortar a rotulagem toda."""
    csv_path = montar_coleta(tmp_path, ["atento", "atento"])
    ligar_ia(monkeypatch, ["{isso nao e json", '{"rotulo": "desatento"}'])

    saida = rot.rotular(csv_path, confirmar=False)

    assert [linha["classe"] for linha in ler(saida)] == ["atento", "desatento"]


def test_imagem_que_sumiu_nao_perde_a_linha(tmp_path, monkeypatch):
    """A pose ja' foi lida e continua valendo — perder a amostra por causa de um
    arquivo faltando seria trocar dado bom por nenhum."""
    csv_path = montar_coleta(tmp_path, ["atento", "desatento"])
    (tmp_path / "coords_pose_teste_imagens" / "000000.jpg").unlink()
    cliente = ligar_ia(monkeypatch, ['{"rotulo": "atento"}'])

    saida = rot.rotular(csv_path, confirmar=False)

    assert len(ler(saida)) == 2
    assert len(cliente.models.chamadas) == 1, "so' a imagem existente vai pra API"


# --- Recusas de entrada ------------------------------------------------------


def test_csv_sem_coluna_de_imagem_avisa_o_que_fazer(tmp_path, monkeypatch):
    """CSV antigo (anterior a 06/09/2026) nao tem imagem pra IA olhar."""
    csv_path = tmp_path / "coords_pose_antigo.csv"
    csv_path.write_text("classe,pose_x0\natento,0.5\n", encoding="utf-8")
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")

    with pytest.raises(SystemExit, match="Colete de novo"):
        rot.rotular(csv_path, confirmar=False)


def test_sem_chave_em_lugar_nenhum_recusa_antes_de_qualquer_coisa(tmp_path, monkeypatch):
    csv_path = montar_coleta(tmp_path, ["atento"])
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    # Neutraliza o .env da raiz: sem isto o teste passaria pela chave REAL do
    # desenvolvedor e nunca exercitaria a recusa.
    monkeypatch.setattr(rot, "_obter_chave", lambda: "")

    with pytest.raises(SystemExit, match="GEMINI_API_KEY"):
        rot.rotular(csv_path, confirmar=False)


def test_o_ambiente_vence_o_env(monkeypatch):
    """Mesma regra do cupcam/config.py: variavel do ambiente real (producao, CI)
    vence o arquivo, que e' conveniencia de desenvolvimento."""
    monkeypatch.setenv("GEMINI_API_KEY", "chave-do-ambiente")

    assert rot._obter_chave() == "chave-do-ambiente"


def test_limite_corta_o_envio(tmp_path, monkeypatch):
    """O teste barato antes de gastar a rodada inteira."""
    csv_path = montar_coleta(tmp_path, ["atento"] * 5)
    cliente = ligar_ia(monkeypatch, ['{"rotulo": "desatento"}'] * 5)

    rot.rotular(csv_path, limite=2, confirmar=False)

    assert len(cliente.models.chamadas) == 2


def test_usa_o_modelo_verificado_por_padrao(tmp_path, monkeypatch):
    """gemini-2.5-flash esta morto (404) e o 3.5-flash deu 503 em 05/09/2026."""
    csv_path = montar_coleta(tmp_path, ["atento"])
    cliente = ligar_ia(monkeypatch, ['{"rotulo": "atento"}'])

    rot.rotular(csv_path, confirmar=False)

    assert cliente.models.chamadas[0]["model"] == "gemini-3.5-flash-lite"


# --- Falha da API (503 real, medido em 06/09/2026) ---------------------------


class ModelosQueFalham:
    """Estoura N vezes e depois responde — imita o 503 'high demand'."""

    def __init__(self, falhas, resposta='{"rotulo": "desatento"}'):
        self.falhas_restantes = falhas
        self.resposta = resposta
        self.chamadas = 0

    def generate_content(self, model, contents, config=None):
        self.chamadas += 1
        if self.falhas_restantes > 0:
            self.falhas_restantes -= 1
            raise RuntimeError("503 UNAVAILABLE. high demand")
        return RespostaFalsa(self.resposta)


def test_falha_temporaria_da_api_e_retentada(tmp_path, monkeypatch):
    """503 por demanda alta costuma passar sozinho. Aconteceu de verdade na
    primeira chamada do teste contra a API, em 06/09/2026."""
    csv_path = montar_coleta(tmp_path, ["atento"])
    cliente = ligar_ia(monkeypatch, [])
    cliente.models = ModelosQueFalham(falhas=2)
    monkeypatch.setattr(rot.time, "sleep", lambda _: None)  # sem espera no teste

    saida = rot.rotular(csv_path, confirmar=False)

    assert cliente.models.chamadas == 3
    assert [linha["classe"] for linha in ler(saida)] == ["desatento"]


def test_api_fora_do_ar_nao_derruba_a_rodada_inteira(tmp_path, monkeypatch):
    """O trabalho caro e' a rodada de 4.500 imagens, nao a chamada.

    Antes desta protecao, uma excecao do SDK no meio abortava tudo e jogava fora
    o que ja tinha sido rotulado.
    """
    csv_path = montar_coleta(tmp_path, ["atento", "desatento"])
    cliente = ligar_ia(monkeypatch, [])
    cliente.models = ModelosQueFalham(falhas=99)
    monkeypatch.setattr(rot.time, "sleep", lambda _: None)

    saida = rot.rotular(csv_path, confirmar=False)

    # O CSV sai completo, com os rotulos humanos preservados.
    assert [linha["classe"] for linha in ler(saida)] == ["atento", "desatento"]
    # Desistiu depois do teto por imagem, nao ficou tentando pra sempre.
    assert cliente.models.chamadas == 2 * rot.TENTATIVAS_POR_IMAGEM
