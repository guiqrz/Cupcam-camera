"""Material do aluno a partir de aulas ANEXADAS (sessao_ids).

Contexto (09/08/2026): o professor pediu pra poder usar o botao "anexar aula"
tambem pro material do aluno. Ate' aqui, `buscar_conteudo_das_aulas` so' sabia
"as ultimas N da turma X" — anexar uma aula mandava a TRANSCRICAO CRUA pro
modelo, um caminho que pula a trava anti-alucinacao da feature E.

Ele escolheu (09/08): o material sai do CONTEUDO REGISTRADO da aula anexada,
nao da transcricao, e varias aulas podem ser anexadas de uma vez.

O que estes testes travam, alem do caminho feliz:
- a aula anexada SEM registro tem que ser DECLARADA, igual ao caminho por
  quantidade — e' a trava mais dura do projeto (CLAUDE.md);
- `sessao_ids` e `quantidade` sao caminhos EXCLUSIVOS: misturar os dois deixaria
  ambiguo qual intervalo o professor pediu;
- sessao de OUTRA turma nao pode entrar no material de uma turma.
"""

import pytest

from cupcam.ia.ferramentas.material import _buscar_conteudo_das_aulas
from cupcam.persistencia import banco as _banco


def _ids_das_sessoes():
    """Todas as sessoes do banco de teste, da mais nova pra mais antiga."""
    with _banco.get_connection() as conn:
        return [
            linha["id"]
            for linha in conn.execute(
                "SELECT id FROM sessoes ORDER BY iniciada_em DESC, id DESC"
            )
        ]


def test_aulas_anexadas_viram_o_material(banco_com_conteudos):
    """Caminho feliz: duas aulas anexadas, duas aulas no retorno."""
    ids = _ids_das_sessoes()[:2]
    resposta = _buscar_conteudo_das_aulas({"turma": "8A", "sessao_ids": ids})

    assert resposta["ok"] is True
    assert len(resposta["aulas"]) == 2
    assert resposta["aulas_sem_registro"] == []


def test_mais_de_cinco_anexadas_nao_some_nenhuma(banco_com_muitas_aulas):
    """Anexar mais de 5 aulas devolve TODAS, e nenhuma vira "sem registro".

    O numero 5 nao e' arbitrario: e' `continuidade.LIMITE_DE_AULAS`, o teto do
    card "onde parei" da feature D. `aulas_uteis` o aplica por PADRAO, entao
    omitir o argumento aqui truncava o material em 5 aulas (review de
    09/08/2026) — e as cortadas ainda apareciam em `aulas_sem_registro`, com o
    aviso afirmando ao professor que elas nao tinham conteudo. Ele anexa 8
    aulas, recebe 5, e le' que 3 estavam vazias: material a menos e uma
    afirmacao falsa, num caminho que ele nao tem como auditar.

    Por isso o teste anexa 8 (> 5) e cobra as duas coisas: o tamanho certo E a
    lista de ausentes vazia.
    """
    ids = _ids_das_sessoes()[:8]
    resposta = _buscar_conteudo_das_aulas({"turma": "8A", "sessao_ids": ids})

    assert resposta["ok"] is True
    assert len(resposta["aulas"]) == 8
    assert resposta["aulas_sem_registro"] == []
    assert "aviso" not in resposta


def test_ordem_e_cronologica_e_nao_a_da_lista_recebida(banco_com_conteudos):
    """A ordem do material e' a das aulas no tempo, nao a ordem em que o
    professor clicou nos chips — ele anexa numa ordem qualquer e o aluno le'
    a materia na sequencia em que foi dada."""
    ids = _ids_das_sessoes()[:3]
    # Embaralha de proposito: manda a mais antiga primeiro.
    resposta = _buscar_conteudo_das_aulas(
        {"turma": "8A", "sessao_ids": [ids[2], ids[0], ids[1]]}
    )

    datas = [aula["data"] for aula in resposta["aulas"]]
    assert datas == sorted(datas, reverse=True)


def test_aula_anexada_sem_registro_e_declarada(banco_com_aula_vazia):
    """A trava da feature E vale igual no caminho por anexo: aula sem conteudo
    aproveitavel aparece em `aulas_sem_registro` e dispara o aviso, nunca some
    em silencio."""
    ids = _ids_das_sessoes()
    resposta = _buscar_conteudo_das_aulas({"turma": "8A", "sessao_ids": ids})

    assert resposta["ok"] is True
    assert resposta["aulas_sem_registro"], "a aula vazia sumiu do retorno"
    assert "aviso" in resposta


def test_todas_as_anexadas_sem_registro_recusa(banco_com_aula_vazia):
    """Nenhuma aula aproveitavel: recusa em vez de devolver material vazio,
    mesmo comportamento do caminho por quantidade."""
    with _banco.get_connection() as conn:
        vazias = [
            linha["sessao_id"]
            for linha in conn.execute(
                "SELECT sessao_id FROM conteudos_aula WHERE fonte = 'nenhuma'"
            )
        ]
    assert vazias, "a fixture deveria ter ao menos uma aula sem conteudo"

    resposta = _buscar_conteudo_das_aulas({"turma": "8A", "sessao_ids": vazias})
    assert resposta["ok"] is False
    assert "registr" in resposta["erro"].lower()


def test_sessao_de_outra_turma_e_recusada(banco_com_conteudos):
    """Anexar aula da turma B e pedir material da turma A tem que RECUSAR.

    Nao e' paranoia: o material sai com o nome de uma turma no topo, e uma
    aula estranha dentro dele viraria materia que aquela turma nunca teve.
    """
    from cupcam.gestao import turmas as gestao_turmas

    outra_id = gestao_turmas.cadastrar_turma("9B", "sala-9b")
    sessao_de_outra = _banco.iniciar_sessao(outra_id)

    resposta = _buscar_conteudo_das_aulas(
        {"turma": "8A", "sessao_ids": [sessao_de_outra]}
    )
    assert resposta["ok"] is False
    assert "8A" in resposta["erro"] or "turma" in resposta["erro"].lower()


def test_sessao_inexistente_e_recusada(banco_com_conteudos):
    """Id que nao existe recusa, em vez de devolver material a menos em
    silencio — o professor tem que saber que a aula que ele anexou nao entrou."""
    resposta = _buscar_conteudo_das_aulas({"turma": "8A", "sessao_ids": [999999]})
    assert resposta["ok"] is False


def test_sessao_ids_e_quantidade_juntos_recusa(banco_com_conteudos):
    """Os dois caminhos sao exclusivos: com os dois preenchidos, nao da' pra
    saber se o professor quer as aulas que anexou ou as ultimas N."""
    ids = _ids_das_sessoes()[:1]
    resposta = _buscar_conteudo_das_aulas(
        {"turma": "8A", "sessao_ids": ids, "quantidade": 3}
    )
    assert resposta["ok"] is False


def test_sessao_ids_vazio_cai_no_caminho_por_quantidade(banco_com_conteudos):
    """Lista vazia e' ausencia, nao pedido: o modelo as vezes manda [] quando o
    professor nao anexou nada, e isso nao pode virar erro."""
    resposta = _buscar_conteudo_das_aulas(
        {"turma": "8A", "sessao_ids": [], "quantidade": 2}
    )
    assert resposta["ok"] is True
    assert len(resposta["aulas"]) == 2


@pytest.mark.parametrize("valor", ["12", ["12"], [12.0], [None], "abc", [True]])
def test_sessao_ids_com_lixo_recusa_sem_estourar(banco_com_conteudos, valor):
    """O modelo erra o tipo com frequencia (manda string, float, bool). Recusa
    com mensagem, nunca TypeError — excecao aqui derruba o turno inteiro do
    chat, e o professor ve o assistente 'travar' sem saber por que."""
    resposta = _buscar_conteudo_das_aulas({"turma": "8A", "sessao_ids": valor})
    assert resposta["ok"] is False
    assert isinstance(resposta["erro"], str)
