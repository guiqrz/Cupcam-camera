from cupcam.ia.prompt import LIMITE_CARACTERES_CONTEXTO, montar_prompt_da_aula


def test_prompt_traz_pergunta_e_transcricao():
    prompt = montar_prompt_da_aula(
        "do que eu falei?", "Hoje vimos mitose e meiose.", turma="12A", materia="Biologia"
    )

    assert "do que eu falei?" in prompt
    assert "Hoje vimos mitose e meiose." in prompt
    assert "12A" in prompt
    assert "Biologia" in prompt


def test_prompt_instrui_a_nao_inventar():
    """A transcricao pode ter erro de reconhecimento, e o professor vai agir com
    base na resposta. Chutar e' pior que dizer que nao sabe."""
    prompt = montar_prompt_da_aula("resume", "aula curta")

    assert "não" in prompt.lower()


def test_prompt_sem_turma_e_materia_nao_quebra():
    prompt = montar_prompt_da_aula("resume", "aula curta")

    assert "resume" in prompt
    assert "None" not in prompt


def test_transcricao_gigante_e_truncada():
    """Aula longa demais nao pode estourar o limite da API. Truncar com aviso e'
    melhor que a requisicao falhar inteira."""
    enorme = "palavra " * 100000

    prompt = montar_prompt_da_aula("resume", enorme)

    assert len(prompt) < LIMITE_CARACTERES_CONTEXTO + 2000
    assert "trecho final" in prompt.lower() or "truncad" in prompt.lower()
