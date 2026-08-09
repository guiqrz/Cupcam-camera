from dataclasses import FrozenInstanceError
import pytest

from cupcam.exportacao.estilos import MODELO_1, MODELO_2, escolher_estilo


def test_paletas_batem_com_os_templates_reais():
    """Cores extraidas dos .pptx que o professor escolheu em 08/08/2026."""
    assert MODELO_1.fundo == (245, 245, 239)      # F5F5EF
    assert MODELO_1.destaque == (29, 113, 68)     # 1D7144
    assert MODELO_2.fundo == (243, 240, 224)      # F3F0E0
    assert MODELO_2.titulo_cor == (47, 71, 175)   # 2F47AF


def test_mesmo_material_sempre_da_o_mesmo_estilo():
    """Semente no texto: regerar o mesmo material nao muda a cara dele."""
    texto = "# Herança genética\n- dominância"
    assert escolher_estilo(texto).nome == escolher_estilo(texto).nome


def test_materiais_diferentes_variam_de_estilo():
    """Com material variado, os dois modelos aparecem."""
    nomes = {escolher_estilo(f"# Aula {n}\n- tópico {n}").nome for n in range(40)}
    assert len(nomes) == 2, f"esperava os 2 modelos, veio {nomes}"


def test_texto_vazio_nao_quebra_o_sorteio():
    assert escolher_estilo("").nome in {MODELO_1.nome, MODELO_2.nome}


def test_estilo_e_imutavel():
    """Tentar atribuir a um campo deve levantar FrozenInstanceError."""
    with pytest.raises(FrozenInstanceError):
        MODELO_1.tamanho_corpo = 99
