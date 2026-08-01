from cupcam.ia.prompt import (
    LIMITE_CARACTERES_CONTEXTO,
    montar_prompt_da_aula,
    montar_prompt_do_assistente,
)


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


def test_prompt_sem_anexo_nem_historico_tem_a_pergunta():
    texto = montar_prompt_do_assistente("o que é mitose?")
    assert "o que é mitose?" in texto


def test_prompt_avisa_quando_nao_ha_aula_anexada():
    """Sem anexo o modelo precisa saber que nao ha transcricao pra consultar."""
    texto = montar_prompt_do_assistente("resuma a aula")
    assert "nenhuma aula anexada" in texto.lower()


def test_prompt_inclui_a_aula_anexada():
    aulas = [
        {
            "texto": "hoje falamos sobre fotossintese",
            "turma": "3A",
            "materia": "Biologia",
            "data": "28/07/2026",
        }
    ]
    texto = montar_prompt_do_assistente("resuma", aulas=aulas)
    assert "fotossintese" in texto
    assert "3A" in texto
    assert "Biologia" in texto


def test_prompt_numera_varias_aulas():
    aulas = [
        {"texto": "aula um", "turma": "3A", "materia": "Bio", "data": "01/07"},
        {"texto": "aula dois", "turma": "3A", "materia": "Bio", "data": "08/07"},
    ]
    texto = montar_prompt_do_assistente("compare as duas", aulas=aulas)
    assert "aula um" in texto
    assert "aula dois" in texto
    assert "AULA 1" in texto
    assert "AULA 2" in texto


def test_prompt_inclui_o_historico_com_os_papeis():
    historico = [
        {"papel": "professor", "texto": "quantos temas?"},
        {"papel": "assistente", "texto": "três temas"},
    ]
    texto = montar_prompt_do_assistente("quais?", historico=historico)
    assert "quantos temas?" in texto
    assert "três temas" in texto
    assert "Professor:" in texto
    assert "Assistente:" in texto


def test_aula_gigante_e_cortada_pelo_fim():
    """Mesma regra do prompt de aula unica: o fim importa mais que o comeco."""
    aulas = [
        {
            "texto": "COMECO" + ("x" * 200000) + "FINAL",
            "turma": None,
            "materia": None,
            "data": None,
        }
    ]
    texto = montar_prompt_do_assistente("resuma", aulas=aulas)
    assert "FINAL" in texto
    assert "COMECO" not in texto
