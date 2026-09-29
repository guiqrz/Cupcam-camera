from cupcam.questoes import assuntos


def test_toda_materia_tem_de_15_a_40_assuntos_sem_repeticao():
    for materia, lista in assuntos.ASSUNTOS.items():
        assert 15 <= len(lista) <= 40, materia
        assert len({assuntos.normalizar(a) for a in lista}) == len(lista), materia


def test_nomes_sao_reconhecidos_sem_acento_nem_caixa():
    assert assuntos.materia_valida("matematica") == "Matemática"
    assert assuntos.materia_valida("  QUÍMICA ") == "Química"
    assert assuntos.materia_valida("Astrologia") is None
    assert assuntos.assunto_valido("Matemática", "funcao do 2o grau") == "Função do 2º grau"
    assert assuntos.assunto_valido("Matemática", "Genética") is None


def test_rotulos_do_bluex_viram_materias_oficiais():
    for rotulo, materia in assuntos.MATERIA_BLUEX.items():
        assert materia in assuntos.MATERIAS, rotulo
