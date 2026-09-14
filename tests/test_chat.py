import pytest

from cupcam.ia import chat


def test_responder_usa_o_prompt_e_devolve_texto(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    enviados = {}

    def enviar_falso(prompt, modelo, chave):
        enviados["prompt"] = prompt
        enviados["modelo"] = modelo
        return "Você falou de mitose."

    resultado = chat.responder(
        "do que eu falei?", "Hoje vimos mitose.", enviar=enviar_falso
    )

    assert resultado["resposta"] == "Você falou de mitose."
    assert "Hoje vimos mitose." in enviados["prompt"]
    assert resultado["modelo"] == chat.MODELO_PADRAO


def test_modelo_padrao_e_um_id_versionado_e_nao_um_alias_latest():
    """A API do Gemini NAO tem alias "-latest" pros Flash-Lite (conferido em
    30/07/2026): so' existem IDs versionados. Um alias inventado passaria por
    todos os testes com duble e so' quebraria na primeira chamada real."""
    assert chat.MODELO_PADRAO == "gemini-3.5-flash-lite"
    assert "latest" not in chat.MODELO_PADRAO


def test_sem_chave_configurada_nao_chama_a_api(monkeypatch):
    """Sem chave, responde "nao configurado" em vez de quebrar: o resto do app
    (chamada, relatorio) nao pode depender de o professor ter uma chave."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    chamou = []

    with pytest.raises(chat.ErroDeChat, match="não configurad"):
        chat.responder("x", "y", enviar=lambda *a, **k: chamou.append(a))

    assert chamou == []


def test_chave_configurada_reflete_o_ambiente(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert chat.chave_configurada() is False

    monkeypatch.setenv("GEMINI_API_KEY", "abc")
    assert chat.chave_configurada() is True


def test_chave_vazia_conta_como_nao_configurada(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "   ")

    assert chat.chave_configurada() is False


def test_falha_na_api_vira_erro_de_chat(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave")

    def enviar_quebrado(prompt, modelo, chave):
        raise RuntimeError("429 quota excedida")

    with pytest.raises(chat.ErroDeChat) as capturado:
        chat.responder("x", "y", enviar=enviar_quebrado)

    # A mensagem que sobe NAO pode repetir o erro da API. Ela atravessa a rota
    # e chega ao navegador do professor (detail=str(erro) em web/api.py), e o
    # erro cru do SDK carrega o response_json inteiro do Google junto.
    #
    # Este teste ja' afirmou match="quota" — ou seja, exigia o vazamento. A
    # assercao foi invertida em 24/08/2026 junto com a correcao do A10:2025.
    assert "quota" not in str(capturado.value)
    assert "429" not in str(capturado.value)
    # E a cadeia original fica preservada pra quem for depurar.
    assert isinstance(capturado.value.__cause__, RuntimeError)


def test_transcricao_vazia_e_rejeitada_antes_da_api(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave")
    chamou = []

    with pytest.raises(chat.ErroDeChat, match="sem transcri"):
        chat.responder("x", "   ", enviar=lambda *a, **k: chamou.append(a))

    assert chamou == []


def test_responder_na_conversa_usa_o_modelo_da_preferencia(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    monkeypatch.setattr(
        "cupcam.ia.chat.preferencias.ler_modelo", lambda: "gemini-3.5-flash"
    )
    capturado = {}

    def enviar_falso(prompt, modelo, chave, arquivos=None):
        capturado["modelo"] = modelo
        capturado["prompt"] = prompt
        return "resposta do modelo"

    resultado = chat.responder_na_conversa(
        "e aí?", enviar=enviar_falso
    )

    assert resultado["resposta"] == "resposta do modelo"
    assert resultado["modelo"] == "gemini-3.5-flash"
    assert capturado["modelo"] == "gemini-3.5-flash"


def test_responder_na_conversa_sem_chave_levanta(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(chat.ErroDeChat):
        chat.responder_na_conversa("e aí?")


def test_responder_na_conversa_aceita_pergunta_sem_anexo(monkeypatch):
    """Diferente do chat de aula unica, aqui pergunta solta e' valida."""
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    resultado = chat.responder_na_conversa(
        "quanto é 2+2?", enviar=lambda *a, **k: "4"
    )
    assert resultado["resposta"] == "4"


def test_pergunta_vazia_e_recusada(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    with pytest.raises(chat.ErroDeChat):
        chat.responder_na_conversa("   ", enviar=lambda *a, **k: "nunca chega")


# --- Tool calling (cadastro por voz) -----------------------------------------

class _ChamadaFalsa:
    """Imita types.FunctionCall: o que o SDK devolve em response.function_calls."""

    def __init__(self, name, args):
        self.name = name
        self.args = args


class _RespostaFalsa:
    """Imita a resposta do generate_content, com ou sem pedido de ferramenta."""

    def __init__(self, texto=None, chamadas=None):
        self.text = texto
        self.function_calls = chamadas or []
        self.candidates = [type("C", (), {"content": f"fala do modelo: {texto}"})()]


def test_loop_de_ferramenta_devolve_o_texto_final_e_as_acoes(monkeypatch):
    """O modelo pede a ferramenta, ve o resultado e SO' ENTAO escreve a resposta.

    E' o desenho que impede a alucinacao de 02/08: a frase final e' escrita
    depois do retorno real da ferramenta, nao no lugar dele.
    """
    from cupcam.ia import chat as modulo_chat

    respostas = [
        _RespostaFalsa(chamadas=[_ChamadaFalsa("cadastrar_aluno", {"ra": "1"})]),
        _RespostaFalsa(texto="Cadastrei a Ana."),
    ]
    executadas = []

    def _executar(nome, argumentos, **kwargs):
        executadas.append((nome, argumentos))
        return {"ok": True, "ra": "1"}

    monkeypatch.setattr(
        modulo_chat, "_criar_resposta_do_gemini", lambda *a, **k: respostas.pop(0)
    )

    texto, acoes = modulo_chat._enviar_com_ferramentas(
        "cadastre a Ana", "modelo-x", "chave", executar=_executar
    )

    assert texto == "Cadastrei a Ana."
    assert executadas == [("cadastrar_aluno", {"ra": "1"})]
    assert acoes == [{"ferramenta": "cadastrar_aluno", "resultado": {"ok": True, "ra": "1"}}]


def test_resposta_sem_ferramenta_nao_executa_nada(monkeypatch):
    """Pergunta normal continua sendo uma unica ida ao modelo."""
    from cupcam.ia import chat as modulo_chat

    monkeypatch.setattr(
        modulo_chat,
        "_criar_resposta_do_gemini",
        lambda *a, **k: _RespostaFalsa(texto="a fotossintese ocorre..."),
    )

    texto, acoes = modulo_chat._enviar_com_ferramentas(
        "o que e fotossintese?", "modelo-x", "chave",
        executar=lambda *a, **k: pytest.fail("nao devia executar ferramenta"),
    )

    assert texto == "a fotossintese ocorre..."
    assert acoes == []


def test_modelo_em_loop_de_ferramenta_para_no_teto(monkeypatch):
    """Modelo que so' pede ferramenta e nunca conclui nao pode rodar pra sempre."""
    from cupcam.ia import chat as modulo_chat

    monkeypatch.setattr(
        modulo_chat,
        "_criar_resposta_do_gemini",
        lambda *a, **k: _RespostaFalsa(chamadas=[_ChamadaFalsa("listar_turmas", {})]),
    )

    with pytest.raises(chat.ErroDeChat, match="não concluiu"):
        modulo_chat._enviar_com_ferramentas(
            "cadastre", "modelo-x", "chave", executar=lambda *a, **k: {"ok": True}
        )


def test_ferramenta_que_falha_continua_a_conversa(monkeypatch):
    """ok=false volta pro modelo explicar ao professor, nao derruba o chat."""
    from cupcam.ia import chat as modulo_chat

    respostas = [
        _RespostaFalsa(chamadas=[_ChamadaFalsa("cadastrar_aluno", {})]),
        _RespostaFalsa(texto="Faltou o RA da aluna."),
    ]
    monkeypatch.setattr(
        modulo_chat, "_criar_resposta_do_gemini", lambda *a, **k: respostas.pop(0)
    )

    texto, acoes = modulo_chat._enviar_com_ferramentas(
        "cadastre a Ana", "modelo-x", "chave",
        executar=lambda *a, **k: {"ok": False, "faltando": ["ra"]},
    )

    assert texto == "Faltou o RA da aluna."
    assert acoes[0]["resultado"]["ok"] is False


def test_responder_na_conversa_devolve_acoes(monkeypatch):
    """A API precisa das acoes pra tela saber que o banco mudou."""
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")

    resultado = chat.responder_na_conversa(
        "cadastre a Ana",
        enviar=lambda *a, **k: ("Cadastrei.", [{"ferramenta": "cadastrar_aluno"}]),
    )

    assert resultado["resposta"] == "Cadastrei."
    assert resultado["acoes"] == [{"ferramenta": "cadastrar_aluno"}]


def test_enviar_que_devolve_so_texto_continua_valendo(monkeypatch):
    """Compatibilidade: duble antigo (so' texto) nao pode quebrar."""
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")

    resultado = chat.responder_na_conversa("oi", enviar=lambda *a, **k: "resposta")

    assert resultado["resposta"] == "resposta"
    assert resultado["acoes"] == []


def test_retorno_de_ferramenta_vai_com_role_aceito_pela_api(monkeypatch):
    """A API do Gemini REJEITA role="tool" com 400 INVALID_ARGUMENT.

    A doc do SDK mostra role="tool", mas a chamada real devolve "Role 'tool' is
    not supported. Please use a valid role: SYSTEM, ..., MODEL, USER" — visto em
    03/08/2026, so' na primeira chamada de verdade. Este teste existe porque o
    duble nao valida papel: sem ele, o bug volta silencioso.
    """
    from cupcam.ia import chat as modulo_chat

    conversas_enviadas = []
    respostas = [
        _RespostaFalsa(chamadas=[_ChamadaFalsa("listar_turmas", {})]),
        _RespostaFalsa(texto="pronto"),
    ]

    def _espiar(cliente, modelo, conversa, configuracao):
        # Copia rasa: o loop segue mutando a lista depois desta chamada.
        conversas_enviadas.append(list(conversa))
        return respostas.pop(0)

    monkeypatch.setattr(modulo_chat, "_criar_resposta_do_gemini", _espiar)

    modulo_chat._enviar_com_ferramentas(
        "quais turmas existem?", "modelo-x", "chave", executar=lambda *a, **k: {"ok": True}
    )

    papeis = [conteudo.role for conteudo in conversas_enviadas[-1] if hasattr(conteudo, "role")]
    assert "tool" not in papeis
    assert papeis[-1] == "user"


def test_anexos_da_mensagem_chegam_na_ferramenta(monkeypatch):
    """A foto anexada no chat precisa alcancar a ferramenta de cadastro.

    Sem esta costura a IA cita "ana.jpg", a ferramenta nao ve anexo nenhum e o
    cadastro com foto nunca funciona — falha que os testes de ferramenta
    isolados nao pegariam.
    """
    from cupcam.ia import chat as modulo_chat

    recebidos = {}
    respostas = [
        _RespostaFalsa(chamadas=[_ChamadaFalsa("cadastrar_aluno", {"foto": "ana.jpg"})]),
        _RespostaFalsa(texto="pronto"),
    ]

    def _executar(nome, argumentos, anexos=None, **kwargs):
        recebidos["anexos"] = anexos
        return {"ok": True}

    monkeypatch.setattr(
        modulo_chat, "_criar_resposta_do_gemini", lambda *a, **k: respostas.pop(0)
    )

    fotos = [{"nome": "ana.jpg", "tipo_mime": "image/jpeg", "dados": b"x"}]
    modulo_chat._enviar_com_ferramentas(
        "cadastre a Ana", "modelo-x", "chave", arquivos=fotos, executar=_executar
    )

    assert recebidos["anexos"] == fotos


# --- A trava do material adaptado (06/09/2026) -------------------------------
#
# Esta e' a verificacao que sustenta a autorizacao do dono pra ficha de apoio
# chegar ao Gemini. Ele decidiu em 05/09: uma retentativa com instrucao
# reforcada e, se falhar de novo, AVISA — nunca editar a saida, porque trocar a
# palavra por "[removido]" deixa o contexto entregando o que foi tirado, e o
# aluno le a frase em volta.


def _acao_de_material_adaptado():
    return [{"ferramenta": "gerar_material_adaptado", "resultado": {"ok": True}}]


def test_texto_limpo_do_material_adaptado_passa_sem_retentativa(monkeypatch):
    """Falso positivo aqui custaria uma chamada a mais em toda resposta boa."""
    from cupcam.ia import chat as modulo_chat

    chamadas = []
    monkeypatch.setattr(
        modulo_chat,
        "_criar_resposta_do_gemini",
        lambda *a, **k: chamadas.append(1) or _RespostaFalsa(texto="ignorado"),
    )

    texto, acoes = modulo_chat._garantir_que_o_laudo_nao_vazou(
        "Resumo de fotossíntese em cinco passos curtos.",
        _acao_de_material_adaptado(),
        cliente=None,
        modelo="modelo-x",
        conversa=[],
        configuracao=None,
    )

    assert texto.startswith("Resumo de fotossíntese")
    assert chamadas == [], "não pode ter pedido de novo"


def test_o_diagnostico_no_texto_dispara_UMA_retentativa(monkeypatch):
    from cupcam.ia import chat as modulo_chat

    monkeypatch.setattr(
        modulo_chat,
        "_criar_resposta_do_gemini",
        lambda *a, **k: _RespostaFalsa(texto="Resumo em passos curtos."),
    )

    texto, _ = modulo_chat._garantir_que_o_laudo_nao_vazou(
        "Material para alunos com TDAH: leia devagar.",
        _acao_de_material_adaptado(),
        cliente=None,
        modelo="modelo-x",
        conversa=[],
        configuracao=None,
    )

    assert texto == "Resumo em passos curtos."


def test_se_a_retentativa_tambem_citar_o_laudo_NADA_do_texto_sai(monkeypatch):
    """O teste mais importante do arquivo.

    Devolver "parte do material" seria devolver justamente a parte que o modelo
    escolheu escrever citando o laudo.
    """
    from cupcam.ia import chat as modulo_chat

    monkeypatch.setattr(
        modulo_chat,
        "_criar_resposta_do_gemini",
        lambda *a, **k: _RespostaFalsa(texto="De novo: material para TDAH."),
    )

    texto, _ = modulo_chat._garantir_que_o_laudo_nao_vazou(
        "Material para alunos com TDAH: leia devagar.",
        _acao_de_material_adaptado(),
        cliente=None,
        modelo="modelo-x",
        conversa=[],
        configuracao=None,
    )

    assert "TDAH" not in texto
    assert "leia devagar" not in texto
    assert "não vou entregá-lo" in texto


def test_a_verificacao_nao_roda_quando_a_ficha_nao_foi_usada(monkeypatch):
    """Procurar "tea" em qualquer resposta daria falso positivo em portugues.

    A trava so' vale pro material adaptado, que e' onde o laudo entra.
    """
    from cupcam.ia import chat as modulo_chat

    chamadas = []
    monkeypatch.setattr(
        modulo_chat,
        "_criar_resposta_do_gemini",
        lambda *a, **k: chamadas.append(1) or _RespostaFalsa(texto="x"),
    )

    texto, _ = modulo_chat._garantir_que_o_laudo_nao_vazou(
        "A prova de dislexia foi remarcada.",  # citaria um tipo, mas sem a ferramenta
        [{"ferramenta": "gerenciar_agenda", "resultado": {"ok": True}}],
        cliente=None,
        modelo="modelo-x",
        conversa=[],
        configuracao=None,
    )

    assert texto == "A prova de dislexia foi remarcada."
    assert chamadas == []
