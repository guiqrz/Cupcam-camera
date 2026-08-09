"""Testes do portao de confirmacao compartilhado."""

import pytest
from cupcam.gestao import turmas as gestao_turmas
from cupcam.ia.ferramentas import _comum
from cupcam.persistencia.banco import get_connection


def test_pedir_confirmacao_nunca_devolve_ok_verdadeiro():
    """ok=True significa "gravado". Uma proposta nao gravou nada."""
    resposta = _comum.pedir_confirmacao("Vou cadastrar 2 alunos", {"total": 2})

    assert resposta["ok"] is False
    assert resposta["precisa_confirmacao"] is True


def test_pedir_confirmacao_devolve_o_resumo_pronto_pro_modelo_copiar():
    resposta = _comum.pedir_confirmacao("Vou cadastrar 2 alunos", {"total": 2})

    assert resposta["resumo"] == "Vou cadastrar 2 alunos"
    assert "literalmente" in resposta["erro"]
    assert "confirmado=true" in resposta["erro"]


def test_pedir_confirmacao_preserva_a_proposta_para_a_segunda_chamada():
    resposta = _comum.pedir_confirmacao("resumo", {"ra": "10234"})

    assert resposta["proposta"] == {"ra": "10234"}


def test_formatar_tabela_alinha_as_colunas():
    texto = _comum.formatar_tabela(
        ["RA", "NOME"], [["10234", "Ana Souza"], ["9", "Bo"]]
    )

    linhas = texto.splitlines()
    assert linhas[0] == "RA     NOME"
    assert linhas[1] == "10234  Ana Souza"
    assert linhas[2] == "9      Bo"


def test_formatar_tabela_sem_linhas_devolve_vazio():
    """Tabela vazia viraria um cabecalho solto, que o modelo leria como lista de zero."""
    assert _comum.formatar_tabela(["RA"], []) == ""


def test_formatar_tabela_recusa_linha_com_colunas_a_menos():
    """Coluna cortada em silencio faria a tabela mentir sobre o que sera' gravado."""
    with pytest.raises(ValueError):
        _comum.formatar_tabela(["RA", "NOME"], [["10234"]])


def test_formatar_tabela_recusa_linha_com_colunas_a_mais():
    with pytest.raises(ValueError):
        _comum.formatar_tabela(["RA"], [["10234", "sobrando"]])


# --- _achar_anexo ------------------------------------------------------------


def _anexo(nome):
    return {"nome": nome, "tipo_mime": "image/jpeg", "dados": b"x"}


def test_acha_anexo_pelo_nome():
    anexos = [_anexo("ana.jpg"), _anexo("bruno.jpg")]

    assert _comum._achar_anexo("bruno.jpg", anexos)["nome"] == "bruno.jpg"


def test_acha_anexo_ignorando_maiuscula():
    """A IA copia o nome do jeito que leu; reprovar por caixa seria pedantismo."""
    anexos = [_anexo("ana.jpg"), _anexo("bruno.jpg")]

    assert _comum._achar_anexo("ANA.JPG", anexos)["nome"] == "ana.jpg"


def test_nome_errado_com_UM_anexo_devolve_a_unica_foto():
    """O modelo erra o nome do arquivo com frequencia.

    Em 03/08/2026 ele mandava "file_0.png"; em 04/08/2026, ja com o nome real
    escrito no prompt, mandou "input_file_0.png". Nos dois casos a foto certa
    era a unica anexada, e o cadastro falhava por causa do rotulo.

    Com uma foto so' nao ha ambiguidade: "a foto" e' aquela.
    """
    anexos = [_anexo("rosto-teste.jpg")]

    achado = _comum._achar_anexo("input_file_0.png", anexos)

    assert achado["nome"] == "rosto-teste.jpg"


def test_nome_errado_com_DOIS_anexos_recusa():
    """Com mais de uma foto o nome volta a ser exigido.

    Aqui um palpite gravaria a imagem de um aluno no cadastro de outro — o
    dano exato que esta funcao existe pra impedir.
    """
    anexos = [_anexo("ana.jpg"), _anexo("bruno.jpg")]

    assert _comum._achar_anexo("file_0.png", anexos) is None


def test_sem_anexo_nenhum_recusa():
    assert _comum._achar_anexo("ana.jpg", []) is None
    assert _comum._achar_anexo("ana.jpg", None) is None


# --- resolver_turma_por_nome (match parcial) ----------------------------------
#
# Reproduz o cenario real de 06/08/2026: banco com '12A', '21TC', '32TB -
# Biologia', '32TB - Teste' e 'Turma 8A'. O professor pediu "material da Turma
# 8A", o modelo chamou a ferramenta com turma="8A", e a busca EXATA de antes
# recusou uma turma que existia.


@pytest.fixture
def banco_com_turmas_reais(banco):
    """As 5 turmas do banco real que motivou esta correcao."""
    ids = {
        "12A": gestao_turmas.cadastrar_turma("12A", "sala-1"),
        "21TC": gestao_turmas.cadastrar_turma("21TC", "sala-2"),
        "32TB - Biologia": gestao_turmas.cadastrar_turma("32TB - Biologia", "sala-3"),
        "32TB - Teste": gestao_turmas.cadastrar_turma("32TB - Teste", "sala-4"),
        "Turma 8A": gestao_turmas.cadastrar_turma("Turma 8A", "sala-5"),
    }
    return ids


@pytest.fixture
def banco_com_colisao_exato_vs_parcial(banco):
    """'8A' e 'Turma 8A' coexistindo — o UNICO cenario onde a regra 1 (exato
    antes de parcial) tem efeito observavel: "8A" e' nome exato de uma turma
    E, ao mesmo tempo, substring do nome de outra. So' um teste que usa este
    cenario pode provar que a regra 1 existe (ver IMPORTANT 1 do review de
    06/08/2026 — o teste anterior usava "21TC", que nao colide com nada na
    fixture `banco_com_turmas_reais`, e passava mesmo com a regra 1 apagada
    do codigo).
    """
    return {
        "8A": gestao_turmas.cadastrar_turma("8A", "sala-1"),
        "Turma 8A": gestao_turmas.cadastrar_turma("Turma 8A", "sala-2"),
    }


def test_resolver_turma_nome_exato_resolve(banco_com_turmas_reais):
    """Caminho de sempre: nome EXATO (case-insensitive) resolve direto."""
    ids = banco_com_turmas_reais

    resultado = _comum.resolver_turma_por_nome("turma 8a")

    assert resultado.erro is None
    assert resultado.turma_id == ids["Turma 8A"]


def test_resolver_turma_parcial_unico_resolve(banco_com_turmas_reais):
    """O caso real: "8A" bate so' com 'Turma 8A' por substring — resolve."""
    ids = banco_com_turmas_reais

    resultado = _comum.resolver_turma_por_nome("8A")

    assert resultado.erro is None
    assert resultado.turma_id == ids["Turma 8A"]


def test_resolver_turma_parcial_devolve_o_nome_canonico_nao_o_digitado(banco_com_turmas_reais):
    """IMPORTANT 2 do review de 06/08/2026: quem chama precisa do nome REAL
    da turma pra tabela de confirmacao, nao do que o professor digitou —
    "8A" digitado, "Turma 8A" e' o que tem que aparecer pro professor
    confirmar (senao a tabela mente sobre o que vai ser gravado)."""
    resultado = _comum.resolver_turma_por_nome("8A")

    assert resultado.nome == "Turma 8A"


def test_resolver_turma_exato_tambem_devolve_o_nome_canonico(banco_com_turmas_reais):
    """Mesmo no caminho exato, `nome` vem do banco (maiuscula/acento corretos),
    nao do texto que o professor digitou — "turma 8a" (minusculo) devolve
    "Turma 8A"."""
    resultado = _comum.resolver_turma_por_nome("turma 8a")

    assert resultado.nome == "Turma 8A"


def test_resolver_turma_exato_ganha_mesmo_sendo_substring_de_outra(
    banco_com_colisao_exato_vs_parcial,
):
    """Regra 1 antes da regra 2, com colisao REAL: '8A' e 'Turma 8A' cadastradas
    juntas. "8A" e' nome exato de uma E substring da outra ao mesmo tempo — sem
    a regra 1, isso seria ambiguo (2 candidatas por substring) ou resolveria
    pra turma errada. Com a regra 1, resolve pra "8A" (a exata), nunca pra
    "Turma 8A" nem pra erro de ambiguidade.

    Validado por mutation test: apagando o loop de match exato em
    resolver_turma_por_nome (_comum.py), este teste falha (resultado.erro
    deixa de ser None). Com o loop no lugar, passa.
    """
    ids = banco_com_colisao_exato_vs_parcial

    resultado = _comum.resolver_turma_por_nome("8A")

    assert resultado.erro is None
    assert resultado.turma_id == ids["8A"]
    assert resultado.nome == "8A"


def test_resolver_turma_parcial_ambiguo_recusa_e_lista_candidatas(banco_com_turmas_reais):
    """'32TB' bate com DUAS turmas por substring — a busca tem que recusar.

    Escolher uma sozinha poria um aluno cadastrado na turma errada, e o erro
    so' apareceria semanas depois, na chamada (ver docstring da funcao).
    """
    resultado = _comum.resolver_turma_por_nome("32TB")

    assert resultado.turma_id is None
    assert resultado.erro["ok"] is False
    assert "32TB - Biologia" in resultado.erro["erro"]
    assert "32TB - Teste" in resultado.erro["erro"]
    assert "pergunte" in resultado.erro["erro"].lower()
    assert "não escolha" in resultado.erro["erro"].lower()


def _cadastrar_turmas_homonimas():
    """Duas turmas de mesmo nome, inseridas POR BAIXO do UNIQUE de turmas.nome.

    `cadastrar_turma` nao consegue mais criar este cenario: o indice UNIQUE
    entrou em 07/08/2026 justamente pra impedi-lo. Mas a regra de ambiguidade
    continua tendo que funcionar, porque banco ANTIGO ja tem a duplicata — o do
    professor tinha duas 'Turma 8A' ate' aquele dia, e o indice nao apaga o que
    ja' existe (nem poderia: escolher qual sobrevive e' decisao dele).

    Entao o INSERT aqui e' direto no SQL, com o indice desligado. Testar a
    ambiguidade via `cadastrar_turma` seria testar um caminho que o banco nao
    permite mais, e apagar estes testes deixaria a regra de ambiguidade sem
    prova nenhuma — exatamente a regra que segura o banco legado.
    """
    with get_connection() as conn:
        conn.execute("DROP INDEX IF EXISTS idx_turmas_nome_unico")
        conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('Turma 8A', 'sala_8A')"
        )
        conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES ('Turma 8A', 'sala-1')"
        )


def test_resolver_turma_com_DOIS_nomes_exatos_iguais_recusa(banco):
    """Duas turmas com o MESMO nome exato: recusa, nao devolve a primeira.

    O banco real do professor em 06/08/2026 tinha duas 'Turma 8A' (uma com 4
    sessoes, outra vazia). Antes deste fix o match exato devolvia a primeira em
    silencio — o mesmo dano que a regra de ambiguidade impede no caminho
    parcial, so' que pela porta do exato.
    """
    _cadastrar_turmas_homonimas()

    resultado = _comum.resolver_turma_por_nome("Turma 8A")

    assert resultado.turma_id is None
    assert resultado.erro["ok"] is False
    assert "não escolha" in resultado.erro["erro"].lower()


def test_erro_de_ambiguidade_cita_a_sala_de_cada_candidata(banco):
    """Com nomes iguais, so' a sala distingue — sem ela o professor nao tem
    como responder "qual delas e'?"."""
    _cadastrar_turmas_homonimas()

    resultado = _comum.resolver_turma_por_nome("Turma 8A")

    assert "sala_8A" in resultado.erro["erro"]
    assert "sala-1" in resultado.erro["erro"]


def test_ambiguidade_parcial_tambem_cita_a_sala(banco_com_turmas_reais):
    """A sala entra nas duas ambiguidades (exata e parcial), nao so' numa."""
    resultado = _comum.resolver_turma_por_nome("32TB")

    assert "sala-3" in resultado.erro["erro"]
    assert "sala-4" in resultado.erro["erro"]


def test_resolver_turma_inexistente_recusa(banco_com_turmas_reais):
    resultado = _comum.resolver_turma_por_nome("9Z")

    assert resultado.turma_id is None
    assert resultado.erro["ok"] is False
    assert "9Z" in resultado.erro["erro"]
    assert "não está cadastrada" in resultado.erro["erro"]


def test_resolver_turma_ignora_acento_e_maiuscula(banco_com_turmas_reais):
    """Mesma regra que ja existia pra maiuscula agora vale pra acento tambem."""
    ids = banco_com_turmas_reais

    resultado = _comum.resolver_turma_por_nome("TURMA 8A")

    assert resultado.erro is None
    assert resultado.turma_id == ids["Turma 8A"]


def test_resolver_turma_sem_nenhuma_turma_cadastrada_recusa(banco):
    resultado = _comum.resolver_turma_por_nome("qualquer coisa")

    assert resultado.turma_id is None
    assert resultado.erro["ok"] is False


def test_resolver_turma_com_sugestao_extra_anexa_a_mensagem(banco_com_turmas_reais):
    """MINOR 1 do review: adicionar_aulas tem uma acao de recuperacao propria
    ("crie a turma antes com criar_turma") que as outras 5 ferramentas nao
    tem — o parametro opcional preserva essa instrucao sem duplicar a
    montagem da mensagem toda."""
    resultado = _comum.resolver_turma_por_nome(
        "9Z", sugestao_extra="Ou crie a turma antes com criar_turma."
    )

    assert resultado.erro["ok"] is False
    assert "criar_turma" in resultado.erro["erro"]


def test_resolver_turma_sem_sugestao_extra_nao_menciona_criar_turma(banco_com_turmas_reais):
    """A sugestao extra e' so' pra quem pede — as outras 5 ferramentas nao
    devem ganhar uma mencao a `criar_turma` que nao faz sentido pra elas."""
    resultado = _comum.resolver_turma_por_nome("9Z")

    assert "criar_turma" not in resultado.erro["erro"]


# --- MINOR 2: piso minimo do parcial (2 caracteres) ---------------------------
#
# No banco real deste professor, "a" bate com 3 turmas por substring e "2"
# com 4 — seguro (recusa por ambiguidade), mas degrada a mensagem de erro sem
# necessidade, e numa escola com poucas turmas resolveria sozinho de menos.


def test_resolver_turma_parcial_de_1_caractere_nao_resolve_mesmo_com_1_so_candidata(banco):
    """Cenario onde o parcial de 1 char SERIA util (so' 1 turma no banco) e
    mesmo assim tem que recusar — o piso vale independente de quantas
    turmas existem."""
    gestao_turmas.cadastrar_turma("Turma 8A", "sala-1")

    resultado = _comum.resolver_turma_por_nome("8")

    assert resultado.turma_id is None
    assert resultado.erro["ok"] is False


def test_resolver_turma_parcial_de_1_caractere_nao_vira_lista_de_candidatas(banco_com_turmas_reais):
    """"a" bateria com '12A', '32TB - Biologia' e 'Turma 8A' por substring —
    o piso impede que a mensagem de erro vire essa lista inteira."""
    resultado = _comum.resolver_turma_por_nome("a")

    assert resultado.turma_id is None
    assert resultado.erro["ok"] is False
    assert "não está cadastrada" in resultado.erro["erro"]


def test_resolver_turma_exato_de_1_caractere_continua_valendo(banco):
    """O piso e' so' pro PARCIAL — nome exato de 1 caractere (regra 1) nao e'
    afetado, porque a regra 1 roda antes do piso."""
    turma_id = gestao_turmas.cadastrar_turma("A", "sala-1")

    resultado = _comum.resolver_turma_por_nome("a")

    assert resultado.erro is None
    assert resultado.turma_id == turma_id


def test_resolver_turma_parcial_de_2_caracteres_resolve_normalmente(banco):
    """O piso e' _TAMANHO_MINIMO_PARCIAL = 2 — no limite, ja funciona."""
    turma_id = gestao_turmas.cadastrar_turma("Turma 8A", "sala-1")

    resultado = _comum.resolver_turma_por_nome("8A")

    assert resultado.erro is None
    assert resultado.turma_id == turma_id


# --- _buscar_turma_por_nome continua EXATA (uso: checagem de duplicata) ------


def test_buscar_turma_por_nome_continua_exata_mesmo_sendo_substring(banco_com_turmas_reais):
    """_buscar_turma_por_nome NAO pode virar parcial: e' quem `_criar_turma`
    usa pra checar se o nome ja esta em uso. Se virasse parcial, tentar criar
    uma turma "8A" acharia "Turma 8A" e recusaria uma turma nova e diferente.
    """
    assert _comum._buscar_turma_por_nome("8A") is None


def test_buscar_turma_por_nome_exato_ainda_funciona(banco_com_turmas_reais):
    ids = banco_com_turmas_reais

    assert _comum._buscar_turma_por_nome("turma 8a") == ids["Turma 8A"]


def test_criar_turma_com_nome_substring_de_turma_existente_e_permitido(banco):
    """Prova de ponta a ponta: criar "8A" com "Turma 8A" ja cadastrada tem que
    dar certo — a checagem de duplicata em _criar_turma continua exata.
    """
    from cupcam.ia.ferramentas import turma as ferramenta_turma

    gestao_turmas.cadastrar_turma("Turma 8A", "sala-1")

    resposta = ferramenta_turma._criar_turma({
        "confirmado": True, "nome": "8A", "sala": "sala-2",
    })

    assert resposta["ok"] is True
    assert resposta["turma"] == "8A"


# --- desempate por sala ------------------------------------------------------
#
# Achado contra o Gemini REAL em 07/08/2026, rodando o portao da feature E.
# A recusa por ambiguidade funcionava e citava a sala de cada candidata, mas o
# professor nao tinha como USAR essa informacao: `resolver_turma_por_nome` so'
# aceitava o nome, e as duas turmas do banco real se chamam 'Turma 8A'. Ele
# respondia a pergunta do sistema ("qual delas?") citando a sala e recebia a
# MESMA pergunta de volta — beco sem saida. Nenhum teste pegaria: so' aparece
# quando ha' duas turmas de nome identico E alguem tenta sair da ambiguidade.


@pytest.fixture
def banco_com_duas_turmas_de_nome_identico(banco):
    """O caso do banco real: duas 'Turma 8A' em salas diferentes.

    Inserido por baixo do UNIQUE (ver _cadastrar_turmas_homonimas): o desempate
    por sala existe justamente pra destravar o banco LEGADO, que ja tem a
    duplicata que o indice agora impede de nascer.
    """
    _cadastrar_turmas_homonimas()
    with get_connection() as conn:
        return {
            linha["sala_id"]: linha["id"]
            for linha in conn.execute(
                "SELECT id, sala_id FROM turmas WHERE nome = 'Turma 8A'"
            )
        }


def test_sala_desempata_nomes_exatamente_iguais(banco_com_duas_turmas_de_nome_identico):
    """O furo que motivou esta funcionalidade: sem isto nao ha saida nenhuma."""
    ids = banco_com_duas_turmas_de_nome_identico

    resultado = _comum.resolver_turma_por_nome("Turma 8A", sala="sala_8A")

    assert resultado.erro is None
    assert resultado.turma_id == ids["sala_8A"]


def test_sala_desempata_a_outra_turma_de_nome_igual(
    banco_com_duas_turmas_de_nome_identico,
):
    """Prova que a sala ESCOLHE, e nao que a primeira linha ganhou por acaso."""
    ids = banco_com_duas_turmas_de_nome_identico

    resultado = _comum.resolver_turma_por_nome("Turma 8A", sala="sala-1")

    assert resultado.erro is None
    assert resultado.turma_id == ids["sala-1"]


def test_sala_desempata_tambem_no_caminho_parcial(
    banco_com_duas_turmas_de_nome_identico,
):
    """E' o caminho REAL: o modelo chama com "8A", nao com o nome completo."""
    ids = banco_com_duas_turmas_de_nome_identico

    resultado = _comum.resolver_turma_por_nome("8A", sala="sala_8A")

    assert resultado.erro is None
    assert resultado.turma_id == ids["sala_8A"]


def test_sala_ignora_maiuscula_e_acento(banco_com_duas_turmas_de_nome_identico):
    """Mesmo tratamento do nome: o modelo copia a sala do jeito que leu."""
    ids = banco_com_duas_turmas_de_nome_identico

    resultado = _comum.resolver_turma_por_nome("Turma 8A", sala="SALA_8A")

    assert resultado.erro is None
    assert resultado.turma_id == ids["sala_8A"]


def test_sala_que_nao_existe_recusa_sem_escolher_sozinho(
    banco_com_duas_turmas_de_nome_identico,
):
    """Sala errada nao pode virar "entao ignoro a sala e escolho uma": isso
    reabriria o furo que a regra de ambiguidade existe pra fechar.
    """
    resultado = _comum.resolver_turma_por_nome("Turma 8A", sala="sala-99")

    assert resultado.turma_id is None
    assert resultado.erro["ok"] is False
    assert "sala-99" in resultado.erro["erro"]


def test_sala_vazia_se_comporta_como_sala_nao_informada(
    banco_com_duas_turmas_de_nome_identico,
):
    """O modelo manda "" no lugar de omitir o parametro com frequencia."""
    resultado = _comum.resolver_turma_por_nome("Turma 8A", sala="")

    assert resultado.turma_id is None
    assert "mais de uma turma" in resultado.erro["erro"]


def test_sala_nao_atrapalha_quando_o_nome_ja_e_unico(banco_com_turmas_reais):
    """Turma sem homonima continua resolvendo com a sala junto."""
    ids = banco_com_turmas_reais

    resultado = _comum.resolver_turma_por_nome("21TC", sala="sala-2")

    assert resultado.erro is None
    assert resultado.turma_id == ids["21TC"]


def test_sala_errada_recusa_mesmo_com_nome_unico(banco_com_turmas_reais):
    """Nome bate, sala nao: recusar e' o certo — o professor pode estar
    pensando em outra turma, e gravar na que "sobrou" seria escolher sozinho.
    """
    resultado = _comum.resolver_turma_por_nome("21TC", sala="sala-99")

    assert resultado.turma_id is None
    assert resultado.erro["ok"] is False


def test_erro_de_ambiguidade_ensina_o_modelo_a_usar_a_sala(
    banco_com_duas_turmas_de_nome_identico,
):
    """A mensagem de ambiguidade tem que dizer COMO sair dela.

    Sem esta instrucao o modelo vê a sala na lista de candidatas mas nao sabe
    que pode devolve-la como argumento — foi exatamente o que aconteceu contra
    o Gemini real em 07/08/2026.
    """
    resultado = _comum.resolver_turma_por_nome("Turma 8A")

    assert "sala" in resultado.erro["erro"].lower()
