from types import SimpleNamespace

from cupcam.analytics.celular import aplicar_deteccao_celular


def ponto(x, y):
    return SimpleNamespace(x=x, y=y, z=0.0)


def pessoa_com_pulsos(x_pulso_esq=0.5, y_pulso_esq=0.5, x_pulso_dir=0.5, y_pulso_dir=0.5):
    pontos = [ponto(0.0, 0.0) for _ in range(33)]
    pontos[15] = ponto(x_pulso_esq, y_pulso_esq)  # pulso esquerdo
    pontos[16] = ponto(x_pulso_dir, y_pulso_dir)  # pulso direito
    return SimpleNamespace(pose_landmarks=pontos)


def pessoa_sem_pose():
    return SimpleNamespace(pose_landmarks=[])


def test_celular_perto_do_pulso_sobrescreve_para_usando_celular():
    # Pessoa numa caixa 100x100; pulso no meio (pixel 50,50); celular exatamente ali.
    caixa_pessoa = (0, 0, 100, 100)
    caixa_celular = (40, 40, 60, 60)
    pessoa = pessoa_com_pulsos()

    rotulos = aplicar_deteccao_celular(["atento"], [caixa_pessoa], [pessoa], [caixa_celular])

    assert rotulos == ["usando_celular"]


def test_celular_longe_do_pulso_nao_altera_o_rotulo():
    # Celular na "mesa", longe de onde estao os pulsos da pessoa.
    caixa_pessoa = (0, 0, 100, 100)
    caixa_celular = (500, 500, 540, 540)
    pessoa = pessoa_com_pulsos()

    rotulos = aplicar_deteccao_celular(["atento"], [caixa_pessoa], [pessoa], [caixa_celular])

    assert rotulos == ["atento"]


def test_pessoa_sem_pose_nao_e_afetada_por_celular_proximo():
    caixa_pessoa = (0, 0, 100, 100)
    caixa_celular = (40, 40, 60, 60)

    rotulos = aplicar_deteccao_celular(
        ["indeterminado"], [caixa_pessoa], [pessoa_sem_pose()], [caixa_celular]
    )

    assert rotulos == ["indeterminado"]


def test_sem_celulares_detectados_mantem_rotulos_originais():
    caixa_pessoa = (0, 0, 100, 100)
    pessoa = pessoa_com_pulsos()

    rotulos = aplicar_deteccao_celular(["desatento"], [caixa_pessoa], [pessoa], [])

    assert rotulos == ["desatento"]


def test_apenas_a_pessoa_com_celular_no_pulso_e_alterada():
    caixa_pessoa_1 = (0, 0, 100, 100)
    caixa_pessoa_2 = (200, 0, 300, 100)
    pessoa_1 = pessoa_com_pulsos()  # pulso em pixel (50, 50), dentro da caixa 1
    pessoa_2 = pessoa_com_pulsos()  # pulso normalizado 0.5 -> pixel (250, 50) na caixa 2
    caixa_celular = (40, 40, 60, 60)  # perto do pulso da pessoa 1 apenas

    rotulos = aplicar_deteccao_celular(
        ["atento", "atento"],
        [caixa_pessoa_1, caixa_pessoa_2],
        [pessoa_1, pessoa_2],
        [caixa_celular],
    )

    assert rotulos == ["usando_celular", "atento"]
