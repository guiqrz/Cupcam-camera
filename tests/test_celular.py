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


# ---------------------------------------------------------------------------
# Distancia RELATIVA ao tamanho do celular (19/08/2026)
#
# A margem fixa de 40px nao escalava: medido em 506 amostras reais de camera,
# pegava so 64% dos frames com celular na mao e ainda arrastava 30% de um
# falso positivo do cenario. Mao perto da camera da celular grande E distancia
# grande em pixels — dividir uma pela outra cancela a escala.
#
# Medido: distancia <= 1.0x o tamanho medio do celular pega 89% do celular
# real e 3% do falso positivo.
# ---------------------------------------------------------------------------


def test_celular_grande_com_pulso_afastado_ainda_conta_como_uso():
    """Caso real medido: celular 160x200px com pulso a 105px do canto.

    A margem fixa de 40px descartava (105 > 40) mesmo com o celular sendo
    obviamente da pessoa — era o gargalo principal, 3 frames em cada 10.
    """
    caixa_pessoa = (0, 0, 400, 400)
    # Celular 160x200 (tamanho medio 180); pulso a ~105px = razao 0.58
    caixa_celular = (200, 100, 360, 300)
    # Pulso normalizado 0.2375 -> pixel 95 em x, dentro da faixa vertical do celular
    pessoa = pessoa_com_pulsos(x_pulso_esq=0.2375, y_pulso_esq=0.5, x_pulso_dir=0.2375, y_pulso_dir=0.5)

    rotulos = aplicar_deteccao_celular(["atento"], [caixa_pessoa], [pessoa], [caixa_celular])

    assert rotulos == ["usando_celular"]


def test_celular_pequeno_e_distante_nao_conta_mesmo_com_poucos_pixels():
    """O falso positivo medido: caixa 39x19px (tamanho medio 29) a 44px.

    Em pixels absolutos 44px e' "quase perto" e uma margem generosa pegaria.
    Relativo ao tamanho, 44/29 = 1.5x — longe demais pro objeto que e'.
    """
    caixa_pessoa = (0, 0, 400, 400)
    caixa_celular = (200, 200, 239, 219)  # 39x19px
    # Pulso em pixel 156 -> 44px a esquerda da caixa do celular
    pessoa = pessoa_com_pulsos(x_pulso_esq=0.39, y_pulso_esq=0.525, x_pulso_dir=0.39, y_pulso_dir=0.525)

    rotulos = aplicar_deteccao_celular(["atento"], [caixa_pessoa], [pessoa], [caixa_celular])

    assert rotulos == ["atento"]


def test_pulso_dentro_da_caixa_do_celular_sempre_conta():
    """Distancia zero: passa em qualquer criterio, o mais obvio dos casos."""
    caixa_pessoa = (0, 0, 400, 400)
    caixa_celular = (150, 150, 250, 250)
    pessoa = pessoa_com_pulsos(x_pulso_esq=0.5, y_pulso_esq=0.5, x_pulso_dir=0.5, y_pulso_dir=0.5)

    rotulos = aplicar_deteccao_celular(["desatento"], [caixa_pessoa], [pessoa], [caixa_celular])

    assert rotulos == ["usando_celular"]


def test_celular_minusculo_exige_pulso_mais_perto_que_celular_grande():
    """O ponto todo da metrica relativa: o mesmo 60px decide diferente.

    Celular grande (200px): 60px = 0.3x -> conta.
    Celular pequeno (30px): 60px = 2.0x -> nao conta.
    """
    caixa_pessoa = (0, 0, 400, 400)
    # Pulso em pixel (100, 200) nos dois casos
    pessoa = pessoa_com_pulsos(x_pulso_esq=0.25, y_pulso_esq=0.5, x_pulso_dir=0.25, y_pulso_dir=0.5)

    celular_grande = (160, 100, 360, 300)  # 200x200, borda a 60px do pulso
    celular_pequeno = (160, 185, 190, 215)  # 30x30, borda tambem a 60px

    assert aplicar_deteccao_celular(["atento"], [caixa_pessoa], [pessoa], [celular_grande]) == ["usando_celular"]
    assert aplicar_deteccao_celular(["atento"], [caixa_pessoa], [pessoa], [celular_pequeno]) == ["atento"]
