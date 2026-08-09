"""Fixtures compartilhadas pelos testes de tests/ferramentas/.

`banco` e' o mesmo padrao de tests/conftest.py (banco_temporario): aponta
banco.DB_PATH pra um arquivo isolado em tmp_path e inicializa o schema. Fica
com nome mais curto aqui porque estes testes usam a fixture em quase toda
funcao — reproduz o padrao existente, nao inventa um novo.

O modulo de persistencia e' importado como `_banco` (nao `banco`) porque a
fixture abaixo se chama `banco`: no mesmo nome, a fixture sobrescreveria o
modulo no namespace do arquivo.

As fixtures `banco_com_*` abaixo (feature E, material do aluno) sao montadas
EM CIMA de `banco` — nao reinventam o setup do banco, so' povoam cenarios de
turma/aula/conteudo especificos que test_material.py precisa.
"""

import pytest

import cupcam.gestao.aulas as gestao_aulas
import cupcam.gestao.materias as gestao_materias
import cupcam.gestao.turmas as gestao_turmas
import cupcam.persistencia.banco as _banco


@pytest.fixture
def banco(monkeypatch, tmp_path):
    caminho = tmp_path / "teste_cupcam.db"
    monkeypatch.setattr(_banco, "DB_PATH", str(caminho))
    _banco.inicializar_banco()
    return caminho


def _criar_sessao_com_data(turma_id, aula_id, data):
    """Sessao da turma com `iniciada_em` fixo, pra controlar ordem/data nos testes.

    `banco.iniciar_sessao` nao aceita `iniciada_em` (sempre usa "agora") — o
    padrao do projeto pra fixar data em teste (ver tests/test_consultas.py) e'
    criar a sessao normal e depois sobrescrever a coluna direto, o que preserva
    o resto do comportamento de iniciar_sessao (popular a `chamada`).
    """
    sessao_id = _banco.iniciar_sessao(turma_id, aula_id=aula_id)
    with _banco.get_connection() as conn:
        conn.execute(
            "UPDATE sessoes SET iniciada_em = ? WHERE id = ?",
            (f"{data} 08:00:00", sessao_id),
        )
    return sessao_id


def _registrar_aula_com_conteudo(turma_id, aula_id, data, materia_nome=None):
    """Uma aula completa: sessao na data dada + conteudo valido registrado."""
    sessao_id = _criar_sessao_com_data(turma_id, aula_id, data)
    _banco.registrar_conteudo(
        sessao_id,
        topicos=[f"Topico de {data}"],
        resumo=f"Resumo da aula de {data}.",
        ate_onde=f"Parou em {data}.",
        fonte="transcricao",
        modelo="gemini-3.5-flash-lite",
    )
    return sessao_id


def _registrar_aula_sem_conteudo(turma_id, aula_id, data):
    """Uma aula processada, mas sem transcricao nem quadro capturado.

    A linha em conteudos_aula EXISTE (fonte='nenhuma') — e' o caso "foi
    processada e nao achou material", diferente de nunca ter sido processada.
    Ver `_criar_sessao_sem_linha_de_conteudo` pro outro caso.
    """
    sessao_id = _criar_sessao_com_data(turma_id, aula_id, data)
    _banco.registrar_conteudo(
        sessao_id, topicos=[], resumo="", ate_onde="", fonte="nenhuma",
    )
    return sessao_id


def _criar_sessao_sem_linha_de_conteudo(turma_id, aula_id, data):
    """Uma aula que aconteceu mas NUNCA foi processada: zero linha em
    conteudos_aula.

    E' o caso dominante no banco real (27 de 34 sessoes em 06/08/2026, achado
    no review que reprovou o primeiro fix desta task) — `registrar_conteudo_
    da_sessao` so' grava mesmo a linha vazia quando a leitura da sessao da'
    certo, e sessoes de antes da feature C nunca tiveram linha nenhuma.
    Distinto de `_registrar_aula_sem_conteudo` (que TEM linha, so' vazia):
    aqui nao ha nada no banco alem da sessao em si.
    """
    return _criar_sessao_com_data(turma_id, aula_id, data)


@pytest.fixture
def banco_com_turmas(banco):
    """So' a turma 8A cadastrada, sem nenhuma aula nem conteudo."""
    gestao_turmas.cadastrar_turma("8A", "sala-8a")
    return banco


@pytest.fixture
def banco_com_conteudos(banco):
    """8A com 3 aulas recentes, todas com registro valido de conteudo.

    E' o caminho feliz da ferramenta: quantidade=3 pedida, 3 devolvidas.
    """
    turma_id = gestao_turmas.cadastrar_turma("8A", "sala-8a")
    materia_id = gestao_materias.cadastrar_materia("Matemática")
    aula_id = gestao_aulas.cadastrar_aula(turma_id, 1, "07:00", "07:50", materia_id=materia_id)

    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-08-06")
    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-08-05")
    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-08-04")
    return banco


@pytest.fixture
def banco_com_turma_de_nome_longo(banco):
    """Igual a banco_com_conteudos, mas a turma se chama "Turma 8A".

    Reproduz o banco real do usuario, onde o professor diz "Turma 8A" e o
    modelo chama a ferramenta com turma="8A" — o caso que motivou o match
    parcial (Task 5a). Serve pra provar que a resposta cita o nome CANONICO,
    nao o que o modelo digitou.
    """
    turma_id = gestao_turmas.cadastrar_turma("Turma 8A", "sala-8a")
    materia_id = gestao_materias.cadastrar_materia("Matemática")
    aula_id = gestao_aulas.cadastrar_aula(turma_id, 1, "07:00", "07:50", materia_id=materia_id)

    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-08-06")
    return banco


@pytest.fixture
def banco_com_turma_de_nome_longo_sem_conteudo(banco):
    """"Turma 8A" com uma aula SEM conteudo aproveitavel.

    Mesma turma de nome longo da fixture acima, mas leva a ferramenta pelo
    caminho de ERRO ("nenhuma das ultimas N aulas tem conteudo registrado") —
    essa mensagem tambem cita o nome da turma e precisa citar o canonico.
    """
    turma_id = gestao_turmas.cadastrar_turma("Turma 8A", "sala-8a")
    materia_id = gestao_materias.cadastrar_materia("Matemática")
    aula_id = gestao_aulas.cadastrar_aula(turma_id, 1, "07:00", "07:50", materia_id=materia_id)

    _registrar_aula_sem_conteudo(turma_id, aula_id, "2026-08-06")
    return banco


@pytest.fixture
def banco_com_duas_materias(banco):
    """8A com 3 aulas com registro valido, mas DUAS materias diferentes.

    Cobre materia_predominante == None por materia dividida (2 Matematica, 1
    Fisica) — nenhuma das duas domina o intervalo inteiro.
    """
    turma_id = gestao_turmas.cadastrar_turma("8A", "sala-8a")
    materia_mat_id = gestao_materias.cadastrar_materia("Matemática")
    materia_fis_id = gestao_materias.cadastrar_materia("Física")
    aula_mat_id = gestao_aulas.cadastrar_aula(turma_id, 1, "07:00", "07:50", materia_id=materia_mat_id)
    aula_fis_id = gestao_aulas.cadastrar_aula(turma_id, 2, "07:00", "07:50", materia_id=materia_fis_id)

    _registrar_aula_com_conteudo(turma_id, aula_mat_id, "2026-08-06")
    _registrar_aula_com_conteudo(turma_id, aula_mat_id, "2026-08-05")
    _registrar_aula_com_conteudo(turma_id, aula_fis_id, "2026-08-04")
    return banco


@pytest.fixture
def banco_com_materia_parcial(banco):
    """8A com 3 aulas com registro valido: 2 de Matematica + 1 sem materia
    (sessao fora da grade, aula_id=None).

    Cobre o bug do IMPORTANT 1 do review: materia_predominante nao pode
    afirmar "Matematica" quando 1/3 das aulas aproveitadas nao tem materia
    conhecida — mesmo as outras duas sendo unanimes entre si.
    """
    turma_id = gestao_turmas.cadastrar_turma("8A", "sala-8a")
    materia_id = gestao_materias.cadastrar_materia("Matemática")
    aula_id = gestao_aulas.cadastrar_aula(turma_id, 1, "07:00", "07:50", materia_id=materia_id)

    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-08-06")
    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-08-05")
    # Sessao SEM aula_id: camera ligada fora da grade, materia vem None.
    sessao_id = _banco.iniciar_sessao(turma_id)
    with _banco.get_connection() as conn:
        conn.execute(
            "UPDATE sessoes SET iniciada_em = ? WHERE id = ?",
            ("2026-08-04 08:00:00", sessao_id),
        )
    _banco.registrar_conteudo(
        sessao_id, topicos=["Revisão"], resumo="Revisão geral.",
        ate_onde="", fonte="lousa", modelo="gemini-3.5-flash-lite",
    )
    return banco


@pytest.fixture
def banco_com_aula_vazia(banco):
    """8A com 4 aulas: as 3 mais recentes (uma vazia, linha existe) + 1 antiga
    com registro.

    A 2a mais recente (2026-08-04) tem fonte='nenhuma' — e' a aula sem
    registro que test_declara_a_aula_sem_registro_em_vez_de_esconde_la espera.
    A mais antiga (2026-07-28) TEM registro valido, mas fica de fora da
    resposta com quantidade=3: prova que a busca nao anda pra tras pra
    completar a conta (test_nao_busca_mais_pra_tras_pra_completar_a_quantidade).

    Este cenario cobre "linha existe mas vazia" (fonte='nenhuma'). O caso
    dominante no banco real — "sem linha nenhuma" — esta' em
    `banco_com_sessao_sem_linha_de_conteudo`, que e' o que efetivamente prova
    a trava contra o bug achado no review (a consulta anterior partia de
    conteudos_aula e essa sessao seria invisivel pra ela).
    """
    turma_id = gestao_turmas.cadastrar_turma("8A", "sala-8a")
    materia_id = gestao_materias.cadastrar_materia("Matemática")
    aula_id = gestao_aulas.cadastrar_aula(turma_id, 1, "07:00", "07:50", materia_id=materia_id)

    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-08-06")
    _registrar_aula_sem_conteudo(turma_id, aula_id, "2026-08-04")
    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-08-03")
    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-07-28")
    return banco


@pytest.fixture
def banco_com_sessao_sem_linha_de_conteudo(banco):
    """8A com 4 aulas: as 3 mais recentes (uma SEM NENHUMA linha em
    conteudos_aula) + 1 antiga com registro.

    Reproduz o cenario do banco real que o review de 06/08/2026 achou (27 de
    34 sessoes sem linha): a sessao de 2026-08-04 nunca foi processada — nao
    ha fonte='nenhuma', nao ha NADA em conteudos_aula pra ela. Contra a
    consulta antiga (`listar_conteudos_da_turma`, que parte de
    conteudos_aula), essa sessao seria invisivel e o LIMIT 3 puxaria a de
    2026-07-28 pro lugar dela, em silencio. Contra a consulta corrigida
    (`listar_sessoes_da_turma_com_conteudo`, que parte de sessoes), ela
    aparece com `id=None` e cai em aulas_sem_registro.

    E' o cenario que prova a trava central da feature E: sem ele, o teste
    "nao busca mais pra tras" so' exercitava o caso que nunca foi o risco
    (linha vazia), nao o caso dominante (linha ausente).
    """
    turma_id = gestao_turmas.cadastrar_turma("8A", "sala-8a")
    materia_id = gestao_materias.cadastrar_materia("Matemática")
    aula_id = gestao_aulas.cadastrar_aula(turma_id, 1, "07:00", "07:50", materia_id=materia_id)

    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-08-06")
    _criar_sessao_sem_linha_de_conteudo(turma_id, aula_id, "2026-08-04")
    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-08-03")
    _registrar_aula_com_conteudo(turma_id, aula_id, "2026-07-28")
    return banco


@pytest.fixture
def banco_so_com_aulas_vazias(banco):
    """8A com aulas dadas, mas nenhuma com conteudo aproveitavel.

    Todas fonte='nenhuma': nao houve transcricao nem quadro capturado em
    nenhuma das ultimas aulas.
    """
    turma_id = gestao_turmas.cadastrar_turma("8A", "sala-8a")
    aula_id = gestao_aulas.cadastrar_aula(turma_id, 1, "07:00", "07:50")

    _registrar_aula_sem_conteudo(turma_id, aula_id, "2026-08-06")
    _registrar_aula_sem_conteudo(turma_id, aula_id, "2026-08-05")
    _registrar_aula_sem_conteudo(turma_id, aula_id, "2026-08-04")
    return banco


@pytest.fixture
def banco_com_muitas_aulas(banco):
    """8A com mais aulas do que QUANTIDADE_MAXIMA, todas com registro valido.

    Cobre tanto o padrao (sem quantidade, espera QUANTIDADE_PADRAO) quanto o
    teto (quantidade=999, espera cortar em QUANTIDADE_MAXIMA).
    """
    turma_id = gestao_turmas.cadastrar_turma("8A", "sala-8a")
    aula_id = gestao_aulas.cadastrar_aula(turma_id, 1, "07:00", "07:50")

    datas = [
        "2026-08-06", "2026-08-05", "2026-08-04", "2026-08-03", "2026-07-31",
        "2026-07-30", "2026-07-29", "2026-07-28", "2026-07-27", "2026-07-24",
        "2026-07-23", "2026-07-22",
    ]
    for data in datas:
        _registrar_aula_com_conteudo(turma_id, aula_id, data)
    return banco
