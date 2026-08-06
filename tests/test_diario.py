"""Testes do texto do diario de classe (cupcam/persistencia/diario.py).

Funcoes puras: nao sobem banco, nao chamam rede. E' o modulo que mais merece
teste linha a linha do projeto, porque o texto que sai daqui e' COPIADO PELO
PROFESSOR pro diario oficial da escola — um campo vazio impresso como "None" ou
uma contagem errada de presenca vira um erro no registro da escola, nao um bug
de tela.
"""

from cupcam.persistencia import diario


def _sessao(**campos):
    base = {
        "id": 1,
        "turma": "Turma 8A",
        "materia": "Biologia",
        "iniciada_em": "2026-08-05 10:15:11",
        "encerrada_em": "2026-08-05 11:45:00",
    }
    base.update(campos)
    return base


def _conteudo(**campos):
    base = {
        "topicos": ["mitose", "meiose"],
        "resumo": "Explicou as fases da divisão celular.",
        "ate_onde": "Parou na anáfase.",
        "fonte": "transcricao",
    }
    base.update(campos)
    return base


def _aluno(nome, ra, presente):
    return {
        "ra": ra,
        "nome": nome,
        "presente": presente,
        "detectado_automaticamente": 0,
        "confirmado_professor": 0,
    }


# --- Caminho completo --------------------------------------------------------

def test_diario_completo_traz_identificacao_conteudo_e_presenca():
    texto = diario.montar_texto_do_diario(
        _sessao(),
        _conteudo(),
        [_aluno("Ana", "1", 1), _aluno("Bruno", "2", 0)],
    )

    assert "Turma 8A · Biologia · 05/08/2026" in texto
    assert "Explicou as fases da divisão celular." in texto
    assert "Tópicos: mitose, meiose" in texto
    assert "Onde a aula parou: Parou na anáfase." in texto
    assert "1 de 2 alunos presentes (50%)." in texto
    assert "Ausentes: Bruno." in texto


def test_presentes_saem_so_como_numero():
    """A lista nominal e' dos AUSENTES. Listar a turma inteira encheria o texto."""
    texto = diario.montar_texto_do_diario(
        _sessao(), _conteudo(), [_aluno("Ana", "1", 1), _aluno("Bruno", "2", 0)]
    )

    assert "Ana" not in texto
    assert "Bruno" in texto


def test_turma_inteira_presente_nao_imprime_bloco_de_ausentes():
    texto = diario.montar_texto_do_diario(
        _sessao(), _conteudo(), [_aluno("Ana", "1", 1), _aluno("Bruno", "2", 1)]
    )

    assert "2 de 2 alunos presentes (100%)." in texto
    assert "Ausentes" not in texto


def test_varios_ausentes_saem_separados_por_virgula():
    texto = diario.montar_texto_do_diario(
        _sessao(),
        _conteudo(),
        [_aluno("Ana", "1", 0), _aluno("Bruno", "2", 0), _aluno("Caio", "3", 1)],
    )

    assert "Ausentes: Ana, Bruno." in texto


# --- Aula sem conteudo registrado --------------------------------------------

def test_sem_conteudo_o_diario_ainda_sai_com_a_presenca():
    """A presenca sozinha ja e' o que a escola cobra todo dia."""
    texto = diario.montar_texto_do_diario(
        _sessao(), None, [_aluno("Ana", "1", 1), _aluno("Bruno", "2", 0)]
    )

    assert "Não há registro do conteúdo desta aula." in texto
    assert "1 de 2 alunos presentes (50%)." in texto
    assert "Ausentes: Bruno." in texto


def test_conteudo_que_nasceu_vazio_e_tratado_como_sem_registro():
    """Caso real do banco: fonte 'nenhuma', ou aula sem conteudo pedagogico.

    Imprimir tres titulos vazios seria pior que dizer que nao ha registro.
    """
    vazio = _conteudo(topicos=[], resumo="", ate_onde="", fonte="nenhuma")

    texto = diario.montar_texto_do_diario(_sessao(), vazio, [_aluno("Ana", "1", 1)])

    assert "Não há registro do conteúdo desta aula." in texto
    assert "Tópicos" not in texto
    assert "Onde a aula parou" not in texto


def test_topicos_so_com_strings_vazias_nao_viram_bloco():
    vazio = _conteudo(topicos=["", "   "], resumo="", ate_onde="")

    texto = diario.montar_texto_do_diario(_sessao(), vazio, [_aluno("Ana", "1", 1)])

    assert "Não há registro do conteúdo desta aula." in texto


def test_conteudo_parcial_imprime_so_o_que_existe():
    """Resumo bom e ate_onde vazio e' legitimo (a feature C deixa vazio quando
    nao da' pra saber onde a aula parou)."""
    parcial = _conteudo(topicos=[], ate_onde="")

    texto = diario.montar_texto_do_diario(_sessao(), parcial, [_aluno("Ana", "1", 1)])

    assert "Explicou as fases da divisão celular." in texto
    assert "Tópicos" not in texto
    assert "Onde a aula parou" not in texto


# --- Chamada vazia -----------------------------------------------------------

def test_turma_sem_aluno_diz_isso_em_vez_de_zero_de_zero():
    """"0 de 0 alunos presentes (0%)" seria uma afirmacao errada — e uma divisao
    por zero antes disso."""
    texto = diario.montar_texto_do_diario(_sessao(), _conteudo(), [])

    assert "Nenhum aluno cadastrado nesta turma." in texto
    assert "0 de 0" not in texto


def test_turma_inteira_ausente():
    texto = diario.montar_texto_do_diario(
        _sessao(), _conteudo(), [_aluno("Ana", "1", 0), _aluno("Bruno", "2", 0)]
    )

    assert "0 de 2 alunos presentes (0%)." in texto
    assert "Ausentes: Ana, Bruno." in texto


# --- Identificacao -----------------------------------------------------------

def test_sessao_sem_materia_nao_imprime_none():
    """Sessao sem aula vinculada (professor ligou a camera na mao) tem materia
    None. "None" no meio do diario oficial seria constrangedor."""
    texto = diario.montar_texto_do_diario(
        _sessao(materia=None), _conteudo(), [_aluno("Ana", "1", 1)]
    )

    assert "None" not in texto
    assert "Turma 8A · 05/08/2026" in texto


def test_data_sem_hora_e_formatada_igual():
    texto = diario.montar_texto_do_diario(
        _sessao(iniciada_em="2026-08-05"), _conteudo(), [_aluno("Ana", "1", 1)]
    )

    assert "05/08/2026" in texto


def test_data_em_formato_inesperado_nao_quebra():
    """Linha editada na mao no banco: sai como veio, sem estourar."""
    texto = diario.montar_texto_do_diario(
        _sessao(iniciada_em="formato estranho"), _conteudo(), [_aluno("Ana", "1", 1)]
    )

    assert "Turma 8A" in texto


def test_sessao_sem_data_nao_quebra():
    texto = diario.montar_texto_do_diario(
        _sessao(iniciada_em=None), _conteudo(), [_aluno("Ana", "1", 1)]
    )

    assert "None" not in texto
    assert "Turma 8A" in texto


# --- Privacidade -------------------------------------------------------------

def test_o_diario_nao_carrega_ra_dos_alunos():
    """RA e' identificador interno da escola. O diario leva nome, nao matricula —
    e nada de engajamento ou transcricao (ver o cabecalho do modulo).

    O RA so' aparece como ULTIMO recurso, quando o aluno esta cadastrado sem
    nome (ver o teste seguinte): um ausente sumir do diario seria pior que
    imprimir a matricula dele.
    """
    texto = diario.montar_texto_do_diario(
        _sessao(),
        _conteudo(),
        [_aluno("Ana", "202601", 0), _aluno("Bruno", "202602", 1)],
    )

    assert "202601" not in texto
    assert "202602" not in texto
    assert "Ana" in texto


def test_aluno_sem_nome_cai_no_ra_em_vez_de_sumir():
    """Cadastro incompleto nao pode fazer um ausente desaparecer do diario."""
    texto = diario.montar_texto_do_diario(
        _sessao(), _conteudo(), [_aluno("", "202601", 0)]
    )

    assert "202601" in texto
