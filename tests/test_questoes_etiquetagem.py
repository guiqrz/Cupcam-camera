from cupcam.questoes import etiquetagem

LOTE = [
    {"id": 1, "materia": None, "area": "matematica", "enunciado": "Uma urna tem 3 bolas...", "alternativas": []},
    {"id": 2, "materia": "Inglês", "area": None, "enunciado": "Read the text...", "alternativas": []},
]


def test_prompt_traz_a_lista_fixa_e_os_ids():
    prompt = etiquetagem.montar_prompt(LOTE)
    assert "Probabilidade" in prompt and "Função do 2º grau" in prompt
    assert '"1"' in prompt and '"2"' in prompt
    assert "APENAS" in prompt


def test_interpreta_json_e_traduz_pro_nome_oficial():
    resposta = '```json\n{"1": {"materia": "matematica", "assuntos": ["probabilidade"]}, ' \
               '"2": {"materia": "Inglês", "assuntos": ["Inferência", "Vocabulário em contexto"]}}\n```'
    assert etiquetagem.interpretar_resposta(resposta, LOTE) == {
        1: {"materia": "Matemática", "assuntos": ["Probabilidade"]},
        2: {"materia": "Inglês", "assuntos": ["Inferência", "Vocabulário em contexto"]},
    }


def test_recusa_assunto_fora_da_lista_id_de_fora_e_lixo():
    resposta = '{"1": {"materia": "Matemática", "assuntos": ["Astrologia"]}, ' \
               '"99": {"materia": "Matemática", "assuntos": ["Probabilidade"]}}'
    assert etiquetagem.interpretar_resposta(resposta, LOTE) == {}
    assert etiquetagem.interpretar_resposta("não sei", LOTE) == {}


def test_mais_de_tres_assuntos_fica_nos_tres_primeiros_validos():
    resposta = '{"1": {"materia": "Matemática", "assuntos": ["Probabilidade", "Estatística", ' \
               '"Porcentagem", "Conjuntos"]}}'
    assert etiquetagem.interpretar_resposta(resposta, LOTE)[1]["assuntos"] == [
        "Probabilidade", "Estatística", "Porcentagem"]
