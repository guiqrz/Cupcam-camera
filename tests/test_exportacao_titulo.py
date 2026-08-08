"""Testes da derivacao do titulo do slide.

O professor viu em 08/08/2026 que os slides saiam com "Aula de 2026-08-05" no
titulo. Data nao diz ao aluno o que ele vai estudar.
"""

from cupcam.exportacao.markdown import Item, Paragrafo, Titulo
from cupcam.exportacao.titulo import derivar_titulo


def test_titulo_com_tema_e_mantido():
    blocos = [Titulo(2, "Herança genética"), Item("dominância completa")]
    assert derivar_titulo(blocos) == "Herança genética"


def test_titulo_que_e_so_data_vira_o_primeiro_topico():
    blocos = [Titulo(2, "Aula de 2026-08-06"), Item("tipos de herança")]
    assert derivar_titulo(blocos) == "tipos de herança"


def test_varios_formatos_de_data_sao_reconhecidos():
    for texto in ["Aula de 2026-08-06", "Aula de 06/08", "06/08/2026", "2026-08-06"]:
        blocos = [Titulo(2, texto), Item("fotossíntese")]
        assert derivar_titulo(blocos) == "fotossíntese", texto


def test_sem_item_usa_o_paragrafo_cortado_na_palavra():
    blocos = [
        Titulo(2, "Aula de 06/08"),
        Paragrafo(
            "A aula abordou os tipos de herança genética, passando por "
            "dominância completa e codominância"
        ),
    ]
    resultado = derivar_titulo(blocos)
    assert resultado.startswith("A aula abordou os tipos")
    assert len(resultado) <= 48
    # Nao corta no meio da palavra
    assert not resultado.rstrip("…").endswith(("her", "gen", "domin"))


def test_sem_nada_aproveitavel_mantem_o_original():
    """Nunca inventa tema: material do aluno nao pode ganhar texto do nada."""
    blocos = [Titulo(2, "Aula de 06/08")]
    assert derivar_titulo(blocos) == "Aula de 06/08"


def test_sem_titulo_nenhum_devolve_o_padrao():
    assert derivar_titulo([Item("x")], padrao="Material") == "Material"
    assert derivar_titulo([]) == ""


def test_titulos_iguais_nao_herdam_tema_um_do_outro():
    """Regressao: list.index() em dataclass frozen acha o PRIMEIRO igual,
    nao o titulo que o next() realmente encontrou. Duas aulas com o mesmo
    cabecalho de data faziam a segunda secao herdar o tema da primeira.
    """
    blocos = [
        Titulo(2, "Aula de 06/08"),
        Item("fotossíntese"),
        Titulo(2, "Aula de 06/08"),
        Paragrafo("   "),
    ]
    assert derivar_titulo(blocos) == "Aula de 06/08"
