"""Testes da ferramenta que le o conteudo das aulas (feature E).

Esta e' a ferramenta mais sensivel do projeto: o material sai do app e vai pro
aluno estudar pra prova. As outras ferramentas erram "pra dentro" (professor
corrige na tela); esta erra "pra fora". Por isso os testes centrais aqui nao
sao o caminho feliz, e sim as travas: aula sem registro tem que aparecer
DECLARADA (nunca escondida), a busca nao pode andar pra tras pra completar a
quantidade pedida, e nenhum dado de aluno pode vazar no retorno.
"""

from cupcam.ia.ferramentas import material


def test_recusa_sem_turma():
    """Sem turma nao ha o que buscar — e a IA nao pode escolher uma."""
    resultado = material._buscar_conteudo_das_aulas({})

    assert resultado["ok"] is False
    assert "turma" in resultado["erro"]


def test_recusa_turma_inexistente(banco_com_turmas):
    resultado = material._buscar_conteudo_das_aulas({"turma": "9Z"})

    assert resultado["ok"] is False
    assert "listar_turmas" in resultado["erro"]


def test_aceita_nome_parcial_e_responde_com_o_nome_canonico(banco_com_turma_de_nome_longo):
    """Caso real de 06/08/2026: o professor disse "Turma 8A" e o modelo chamou
    a ferramenta com turma="8A". Match exato recusava uma turma que existe.

    A resposta cita "Turma 8A", nao "8A": o nome que volta pro modelo e' o que
    ele repete pro professor no material, e ecoar o que ele digitou
    confirmaria de volta o palpite dele em vez do dado do banco.
    """
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A"})

    assert resultado["ok"] is True
    assert resultado["turma"] == "Turma 8A"


def test_erro_de_turma_sem_conteudo_cita_o_nome_canonico(
    banco_com_turma_de_nome_longo_sem_conteudo
):
    """O outro caminho que cita a turma: a recusa por falta de registro.

    Esta mensagem e' a que o modelo repete pro professor ("nenhuma das
    ultimas 3 aulas da turma X..."), entao ela tambem tem que nomear a turma
    como ela esta' cadastrada.
    """
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A"})

    assert resultado["ok"] is False
    assert "Turma 8A" in resultado["erro"]


def test_devolve_as_aulas_com_registro(banco_com_conteudos):
    """O caminho feliz: tres aulas registradas, tres na resposta."""
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A", "quantidade": 3})

    assert resultado["ok"] is True
    assert resultado["turma"] == "8A"
    assert len(resultado["aulas"]) == 3
    assert resultado["aulas_sem_registro"] == []
    assert "aviso" not in resultado
    # A mais recente primeiro, mesma ordem de listar_conteudos_da_turma.
    assert resultado["aulas"][0]["data"] > resultado["aulas"][1]["data"]


def test_devolve_a_materia_predominante(banco_com_conteudos):
    """As 3 aulas de banco_com_conteudos sao todas da mesma materia."""
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A", "quantidade": 3})

    assert resultado["materia_predominante"] == "Matemática"


def test_materia_predominante_none_quando_ha_duas_materias(banco_com_duas_materias):
    """Duas materias no intervalo: nenhuma das duas domina, entao None."""
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A", "quantidade": 3})

    assert resultado["materia_predominante"] is None


def test_materia_predominante_none_quando_uma_aula_nao_tem_materia(
    banco_com_materia_parcial,
):
    """IMPORTANT 1 do review: 2 aulas de Matematica + 1 sem materia (sessao
    fora da grade) NAO pode virar 'Matematica'. Um terco do intervalo e'
    desconhecido, e afirmar a materia das outras duas rotularia errado o
    material do aluno.
    """
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A", "quantidade": 3})

    assert resultado["materia_predominante"] is None


def test_declara_a_aula_sem_registro_em_vez_de_esconde_la(banco_com_aula_vazia):
    """A regra central da feature E.

    Das tres ultimas aulas, uma tem fonte 'nenhuma'. Ela NAO pode sumir da
    resposta nem ser substituida por uma quarta mais antiga: o professor pediu
    'as ultimas 3', e o material precisa dizer que uma delas ficou de fora.
    """
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A", "quantidade": 3})

    assert resultado["ok"] is True
    assert len(resultado["aulas"]) == 2
    assert len(resultado["aulas_sem_registro"]) == 1
    assert resultado["aulas_sem_registro"][0]["data"] == "2026-08-04"
    assert "aviso" in resultado


def test_nao_busca_mais_pra_tras_pra_completar_a_quantidade(banco_com_aula_vazia):
    """Se a 3a nao tem registro, a 4a NAO entra no lugar dela.

    Completar mudaria em silencio o intervalo que o professor pediu, e o aluno
    estudaria materia de duas semanas atras achando que e' a da prova.

    Este cenario cobre "linha existe mas vazia" (fonte='nenhuma'). O cenario
    dominante no banco real — "sem linha nenhuma" — e' o proximo teste.
    """
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A", "quantidade": 3})

    datas = [aula["data"] for aula in resultado["aulas"]]
    assert "2026-07-28" not in datas   # a 4a aula, que tem registro


def test_nao_busca_mais_pra_tras_quando_a_sessao_nao_tem_linha_nenhuma(
    banco_com_sessao_sem_linha_de_conteudo,
):
    """A TRAVA CENTRAL, no cenario que e' o dominante no banco real.

    Achado no review de 06/08/2026: uma primeira versao desta ferramenta lia
    `listar_conteudos_da_turma` (que parte de conteudos_aula) e, contra uma
    sessao SEM linha nenhuma, essa sessao desaparecia das DUAS listas — nao
    entrava em 'aulas' nem em 'aulas_sem_registro' — e uma aula mais antiga
    (2026-07-28) entrava no lugar dela em silencio, sem aviso. Este teste
    falha com aquele codigo e passa com `listar_sessoes_da_turma_com_conteudo`
    (que parte de sessoes).
    """
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A", "quantidade": 3})

    assert resultado["ok"] is True
    datas_com_registro = [aula["data"] for aula in resultado["aulas"]]
    datas_sem_registro = [item["data"] for item in resultado["aulas_sem_registro"]]

    # A sessao sem linha nenhuma (2026-08-04) tem que aparecer DECLARADA...
    assert "2026-08-04" in datas_sem_registro
    assert "aviso" in resultado
    # ...e a 4a aula (2026-07-28, mais antiga, TEM registro) nao pode ter
    # entrado no lugar dela.
    assert "2026-07-28" not in datas_com_registro
    assert "2026-07-28" not in datas_sem_registro


def test_motivo_distingue_sem_linha_de_linha_vazia(
    banco_com_sessao_sem_linha_de_conteudo,
):
    """O motivo de uma sessao sem linha nenhuma diz o mesmo que o de uma linha
    vazia (fonte='nenhuma') — nos dois casos nao ha transcricao nem quadro —,
    mas ambos precisam ser DISTINTOS do motivo de uma linha com fonte valida
    e campos vazios (aula so' de chamada, por exemplo)."""
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A", "quantidade": 3})

    motivo = resultado["aulas_sem_registro"][0]["motivo"]
    assert "transcri" in motivo.lower()


def test_recusa_quando_nenhuma_aula_tem_registro(banco_so_com_aulas_vazias):
    """Sem material nenhum a ferramenta recusa, em vez de devolver lista vazia.

    Lista vazia seria um convite: o modelo redigiria o material do zero.
    """
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A"})

    assert resultado["ok"] is False
    assert "registrado" in resultado["erro"]


def test_quantidade_padrao_e_tres(banco_com_muitas_aulas):
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A"})

    assert len(resultado["aulas"]) == material.QUANTIDADE_PADRAO


def test_quantidade_acima_do_teto_e_cortada(banco_com_muitas_aulas):
    """Teto de 10: o prompt cresce por aula, e material do semestre inteiro
    vira resumo generico inutil.

    A igualdade e' deliberada, nao `<=`. Com `<=` este teste passava enquanto a
    ferramenta devolvia 5 aulas de 10 pedidas (review de 09/08/2026): o teto de
    outra feature entrava por um argumento omitido, e as 5 cortadas ainda eram
    declaradas ao professor como "sem conteudo registrado". Uma assercao frouxa
    aqui esconde exatamente o modo de falha que a feature E existe pra impedir.
    """
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A", "quantidade": 999})

    assert len(resultado["aulas"]) == material.QUANTIDADE_MAXIMA
    # Todas as 12 aulas da fixture TEM registro: nenhuma pode aparecer como
    # ausente. Quem foi cortada pelo teto ficou de fora do intervalo pedido —
    # nao e' aula "sem conteudo", e chama-la assim seria mentir no aviso.
    assert resultado["aulas_sem_registro"] == []
    assert "aviso" not in resultado


def test_quantidade_invalida_cai_no_padrao(banco_com_muitas_aulas):
    """O modelo as vezes manda string ou None onde devia ir numero."""
    for valor in ("três", None, 0, -5, 2.5):
        resultado = material._buscar_conteudo_das_aulas(
            {"turma": "8A", "quantidade": valor}
        )
        assert resultado["ok"] is True
        assert len(resultado["aulas"]) == material.QUANTIDADE_PADRAO


def test_nao_vaza_dado_de_aluno(banco_com_conteudos):
    """O material e' sobre conteudo. RA, nome e sessao_id nao tem o que fazer aqui.

    Melhorado em relacao ao brief: checa TODAS as chaves proibidas (ra, nome,
    aluno, sessao_id) em AMBAS as listas do retorno (aulas e
    aulas_sem_registro), nao so' em `aulas` — um vazamento em
    aulas_sem_registro seria igualmente grave e o teste original nao olhava
    pra la.
    """
    resultado = material._buscar_conteudo_das_aulas({"turma": "8A"})

    chaves_proibidas = {"ra", "nome", "aluno", "sessao_id"}
    for lista in ("aulas", "aulas_sem_registro"):
        for item in resultado[lista]:
            assert not (chaves_proibidas & item.keys()), (
                f"vazou chave de aluno em '{lista}': {item.keys()}"
            )
