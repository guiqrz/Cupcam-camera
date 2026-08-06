"""Testes do "onde parei nesta turma?" (cupcam/ia/continuidade.py).

O `enviar` e' injetado em todos os testes: eles rodam sem rede e sem chave.
ATENCAO — duble NAO valida contrato de API. Este modulo precisa ser exercitado
contra o Gemini real antes de a feature ser dada por pronta; o projeto ja perdeu
um dia com bugs que so' apareceram contra a API real, em 03/08 e 04/08/2026.

Boa parte dos casos aqui saiu da LEITURA DO BANCO REAL em 06/08/2026, nao da
imaginacao: metade dos registros de `conteudos_aula` tinha `fonte = 'nenhuma'`, e
um tinha fonte valida com todos os campos de conteudo vazios. Sao esses os
formatos que a trava precisa segurar.
"""

import pytest

from cupcam.ia import continuidade as modulo
from cupcam.ia.prompt import montar_prompt_da_continuidade


@pytest.fixture(autouse=True)
def chave_no_ambiente(monkeypatch):
    """Chave falsa: o modulo checa que existe antes de montar o prompt."""
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")


def _enviar_devolvendo(texto):
    """Duble de _enviar_ao_gemini que devolve sempre o mesmo texto."""
    def enviar(prompt, modelo, chave, arquivos=None):
        return texto
    return enviar


def _enviar_que_falha(erro=RuntimeError("sem rede")):
    def enviar(prompt, modelo, chave, arquivos=None):
        raise erro
    return enviar


def _aula(**campos):
    """Registro de conteudo no formato que listar_conteudos_da_turma devolve."""
    base = {
        "sessao_id": 1,
        "topicos": ["mitose"],
        "resumo": "Explicou as fases.",
        "ate_onde": "Parou na anáfase.",
        "fonte": "transcricao",
        "sessao_iniciada_em": "2026-08-05 10:00:00",
    }
    base.update(campos)
    return base


# --- A trava: quando o modelo NAO pode ser chamado ---------------------------

def test_sem_nenhuma_aula_levanta_sem_chamar_o_modelo():
    chamou = []

    def enviar(prompt, modelo, chave, arquivos=None):
        chamou.append(prompt)
        return "nao deveria chegar aqui"

    with pytest.raises(modulo.ErroDeContinuidade):
        modulo.gerar_continuidade([], enviar=enviar)

    assert chamou == [], "o modelo foi chamado sem material nenhum"


def test_so_aulas_sem_material_levanta_sem_chamar_o_modelo():
    """Caso do banco real: tres linhas com fonte 'nenhuma' e campos vazios."""
    chamou = []

    def enviar(prompt, modelo, chave, arquivos=None):
        chamou.append(prompt)
        return "nao deveria chegar aqui"

    conteudos = [
        _aula(fonte="nenhuma", topicos=[], resumo="", ate_onde=""),
        _aula(fonte="nenhuma", topicos=[], resumo="", ate_onde=""),
    ]

    with pytest.raises(modulo.ErroDeContinuidade):
        modulo.gerar_continuidade(conteudos, enviar=enviar)

    assert chamou == [], "o modelo foi chamado so' com aulas sem material"


def test_aula_com_fonte_valida_mas_vazia_nao_conta():
    """O registro 6 do banco real: fonte 'transcricao', todos os campos vazios.

    A aula so' falou de chamada e a feature C corretamente nao inventou conteudo.
    Checar so' a `fonte` deixaria essa linha passar.
    """
    conteudos = [_aula(fonte="transcricao", topicos=[], resumo="", ate_onde="")]

    assert modulo.aulas_uteis(conteudos) == []

    with pytest.raises(modulo.ErroDeContinuidade):
        modulo.gerar_continuidade(conteudos, enviar=_enviar_devolvendo("texto"))


def test_topicos_so_com_strings_vazias_nao_contam():
    """["", "  "] tem tamanho 2 mas nao diz nada sobre a aula."""
    conteudos = [_aula(topicos=["", "   "], resumo="", ate_onde="")]

    assert modulo.aulas_uteis(conteudos) == []


def test_aula_so_com_resumo_conta():
    """Resumo bom e ate_onde vazio e' legitimo: a regra 2 do prompt do conteudo
    manda deixar vazio quando nao da' pra saber onde parou."""
    conteudos = [_aula(topicos=[], resumo="Falou sobre a prova.", ate_onde="")]

    assert len(modulo.aulas_uteis(conteudos)) == 1


def test_aula_so_com_ate_onde_conta():
    conteudos = [_aula(topicos=[], resumo="", ate_onde="Parou no exercício 4.")]

    assert len(modulo.aulas_uteis(conteudos)) == 1


# --- O filtro ----------------------------------------------------------------

def test_mistura_do_banco_real_mantem_so_as_uteis():
    """Os seis registros lidos em 06/08/2026, na mesma proporcao."""
    conteudos = [
        _aula(sessao_id=35, fonte="transcricao+lousa"),
        _aula(sessao_id=36, fonte="nenhuma", topicos=[], resumo="", ate_onde=""),
        _aula(sessao_id=7, fonte="nenhuma", topicos=[], resumo="", ate_onde=""),
        _aula(sessao_id=1, fonte="nenhuma", topicos=[], resumo="", ate_onde=""),
        _aula(sessao_id=37, fonte="transcricao"),
        _aula(sessao_id=38, fonte="transcricao", topicos=[], resumo="", ate_onde=""),
    ]

    uteis = modulo.aulas_uteis(conteudos)

    assert [a["sessao_id"] for a in uteis] == [35, 37]


def test_filtro_preserva_a_ordem_recebida():
    """Mais recente primeiro — o prompt declara essa ordem ao modelo."""
    conteudos = [
        _aula(sessao_id=10, ate_onde="mais recente"),
        _aula(sessao_id=9, fonte="nenhuma", topicos=[], resumo="", ate_onde=""),
        _aula(sessao_id=8, ate_onde="mais antiga"),
    ]

    assert [a["sessao_id"] for a in modulo.aulas_uteis(conteudos)] == [10, 8]


def test_respeita_o_limite_de_aulas():
    conteudos = [_aula(sessao_id=n) for n in range(20)]

    assert len(modulo.aulas_uteis(conteudos)) == modulo.LIMITE_DE_AULAS


def test_aulas_uteis_aceita_none():
    assert modulo.aulas_uteis(None) == []


# --- O caminho feliz ---------------------------------------------------------

def test_gerar_continuidade_devolve_paragrafo_e_modelo():
    enviar = _enviar_devolvendo("Você parou na anáfase com a Turma 8A.")

    resultado = modulo.gerar_continuidade([_aula()], turma="8A", enviar=enviar)

    assert resultado["paragrafo"] == "Você parou na anáfase com a Turma 8A."
    assert resultado["modelo"]
    assert resultado["aulas_consideradas"] == 1


def test_o_prompt_recebe_so_as_aulas_uteis():
    """A linha sem material nao pode aparecer no texto mandado ao modelo."""
    capturado = {}

    def enviar(prompt, modelo, chave, arquivos=None):
        capturado["prompt"] = prompt
        return "ok"

    conteudos = [
        _aula(ate_onde="ponto que deve aparecer"),
        _aula(fonte="nenhuma", topicos=[], resumo="", ate_onde="lixo"),
    ]

    modulo.gerar_continuidade(conteudos, enviar=enviar)

    assert "ponto que deve aparecer" in capturado["prompt"]
    assert "lixo" not in capturado["prompt"]


def test_paragrafo_e_cortado_no_limite():
    enviar = _enviar_devolvendo("x" * (modulo.LIMITE_DE_TEXTO + 5_000))

    resultado = modulo.gerar_continuidade([_aula()], enviar=enviar)

    assert len(resultado["paragrafo"]) == modulo.LIMITE_DE_TEXTO


# --- Falhas ------------------------------------------------------------------

def test_resposta_vazia_levanta():
    """Vazio nao vira paragrafo em branco na tela: quem chama precisa saber."""
    with pytest.raises(modulo.ErroDeContinuidade):
        modulo.gerar_continuidade([_aula()], enviar=_enviar_devolvendo("   "))


def test_resposta_que_nao_e_texto_levanta():
    with pytest.raises(modulo.ErroDeContinuidade):
        modulo.gerar_continuidade([_aula()], enviar=_enviar_devolvendo({"a": 1}))


def test_falha_de_rede_vira_erro_de_continuidade():
    with pytest.raises(modulo.ErroDeContinuidade):
        modulo.gerar_continuidade([_aula()], enviar=_enviar_que_falha())


def test_sem_chave_levanta(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(modulo.ErroDeContinuidade):
        modulo.gerar_continuidade([_aula()], enviar=_enviar_devolvendo("ok"))


# --- O prompt ----------------------------------------------------------------
# Estes casos nasceram da validacao contra o Gemini REAL em 06/08/2026, nao da
# imaginacao: na primeira rodada ele copiou o timestamp inteiro pro paragrafo
# ("as 17:11:44"). O duble nunca teria mostrado isso.

def test_prompt_mostra_a_data_sem_horario():
    prompt = montar_prompt_da_continuidade(
        [_aula(sessao_iniciada_em="2026-08-05 17:11:44",
               data="2026-08-05 17:11:44")]
    )

    assert "05/08/2026" in prompt
    assert "17:11" not in prompt


def test_prompt_aguenta_data_em_formato_inesperado():
    """Linha editada na mao no banco nao pode sumir do prompt."""
    prompt = montar_prompt_da_continuidade([_aula(data="formato estranho")])

    assert "Parou na anáfase." in prompt


def test_prompt_sem_data_nao_inventa_uma():
    prompt = montar_prompt_da_continuidade([_aula(data=None)])

    assert "data não registrada" in prompt


def test_prompt_declara_a_ordem_das_aulas():
    """Sem a ordem declarada o modelo inverte a historia da turma."""
    prompt = montar_prompt_da_continuidade([_aula()])

    assert "MAIS RECENTE" in prompt


def test_prompt_proibe_sugerir_o_proximo_passo():
    prompt = montar_prompt_da_continuidade([_aula()])

    assert "NÃO sugira o próximo passo" in prompt
