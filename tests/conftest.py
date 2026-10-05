import time

import pytest

import cupcam.persistencia.banco as banco


@pytest.fixture
def relogio(monkeypatch):
    """Substitui time.monotonic() por um relogio controlavel manualmente no teste."""
    estado = {"agora": 0.0}
    monkeypatch.setattr(time, "monotonic", lambda: estado["agora"])
    return estado


@pytest.fixture(autouse=True)
def log_isolado(monkeypatch, tmp_path):
    """Isola qualquer teste que chame cupcam.main() do cupcam.log real do projeto,
    do log de comparacao da IA de visao e do Gemini real (a suite nunca chama a
    API: sem analisador, a tecla i fica "indisponivel")."""
    import cupcam.main as m

    monkeypatch.setattr(m, "LOG_PATH", str(tmp_path / "teste_cupcam.log"))
    if hasattr(m, "IA_VISAO_LOG_PATH"):
        monkeypatch.setattr(m, "IA_VISAO_LOG_PATH", str(tmp_path / "teste_ia_visao.jsonl"))
    if hasattr(m, "criar_analisador"):
        monkeypatch.setattr(m, "criar_analisador", lambda: None)


@pytest.fixture(autouse=True)
def nunca_o_banco_de_producao():
    """Nenhum teste toca no Turso: nem lendo, nem escrevendo, nem sincronizando.

    ⚠️ ISTO E' O QUE FALTAVA EM 04/09/2026. `get_connection()` decide o destino
    por `CUPCAM_TURSO_URL`, e essa variavel vive no ambiente da maquina de
    desenvolvimento. Sem esta trava a suite inteira roda contra o banco NA
    NUVEM: lenta, dependente de rede, capaz de ESCREVER em producao — e, pior,
    verde ou vermelha por motivos que nada tem a ver com o teste.

    E' o outro lado do bug do `PRAGMA user_version` (commit 5c69b02): la' a
    suite passou verde com producao quebrada porque rodava em SQLite local; aqui
    ela quebraria por rodar na nuvem. Nos dois casos a causa e' a mesma — o
    destino do banco no teste era um acidente do ambiente, nao uma decisao.

    Testar CONTRA o Turso continua valendo e continua necessario (ver
    [[validar-contra-api-real]]), mas isso e' verificacao manual contra o banco
    real, deliberada. Nao pode ser o que a suite faz por descuido.

    autouse: vale pra TODO teste, inclusive os que criam banco proprio.

    SAO DUAS COISAS, porque o projeto tem dois predicados diferentes e a trava
    de uma nao cobre a outra (ver o comentario deles no banco.py):

      - `_FORCAR_BANCO_LOCAL` desvia as LEITURAS/ESCRITAS correntes
        (`usando_turso`) pro arquivo local;
      - `TURSO_URL` vazia faz `ha_nuvem()` responder que nao ha destino, e e' o
        que a SINCRONIZACAO consulta. Ela nao olha a trava de proposito: a
        camera sobe a aula justamente COM a trava ligada.

    Sem a segunda, `test_sincronizar_sem_falhar_devolve_none_quando_nao_ha_nuvem`
    SINCRONIZAVA DE VERDADE com a producao nesta maquina — 44 conversas e 4
    materias subindo pro Turso num teste que deveria nao fazer nada. Falhava na
    main limpa, antes de qualquer mudanca, sempre que CUPCAM_TURSO_URL estivesse
    no ambiente.

    Um teste que PRECISE de nuvem continua podendo: e' so' fazer o proprio
    monkeypatch dos dois, e ai' e' uma decisao escrita no teste, nao um acidente
    do ambiente de quem roda.

    NAO usa monkeypatch de proposito: um `monkeypatch.undo()` no meio de um
    teste — legitimo, pra devolver outra coisa — desfaria esta trava junto e o
    resto do teste iria pra nuvem sem avisar. Aconteceu de verdade em
    05/09/2026, e o sintoma foi um assert lendo a marca de PRODUCAO. Guardar e
    restaurar a mao mantem a trava de pe' ate' o fim do teste, sempre.
    """
    trava_anterior = banco._FORCAR_BANCO_LOCAL
    url_anterior = banco.TURSO_URL
    banco._FORCAR_BANCO_LOCAL = True
    banco.TURSO_URL = ""
    yield
    banco._FORCAR_BANCO_LOCAL = trava_anterior
    banco.TURSO_URL = url_anterior


@pytest.fixture(autouse=True)
def nunca_o_banco_real_do_notebook(tmp_path):
    """Nenhum teste toca no cupcam.db real do notebook (27/09/2026).

    A trava de cima protege o TURSO; esta protege o ARQUIVO LOCAL, que nao e'
    rascunho: e' o banco que a camera sobe inteiro pra nuvem no fim de cada
    aula. Descoberto em 27/09/2026: os testes de link de tests/test_agenda.py
    nao pediam `banco_temporario` e cada rodada da suite gravava 14 eventos
    "trazer o projetor" no banco real -- 519 acumulados, e 240 ja' tinham
    subido pra producao pelo sync de agosto.

    Aponta o banco pra um caminho que NAO pode ser aberto (pasta inexistente),
    em vez de um arquivo temporario valido, de proposito: redirecionar em
    silencio esconderia o esquecimento. Assim, teste que precisa de banco e
    nao pediu `banco_temporario` quebra com "unable to open database file", e
    o conserto e' uma palavra na assinatura do teste. `banco_temporario` roda
    DEPOIS desta (fixture pedida vem depois das autouse) e sobrescreve o
    caminho normalmente.

    NAO usa monkeypatch pelo mesmo motivo da trava do Turso: um undo() no meio
    do teste desfaria a trava.
    """
    anterior = banco.DB_PATH
    banco.DB_PATH = str(tmp_path / "pasta-que-nao-existe" / "banco-real-bloqueado.db")
    yield
    banco.DB_PATH = anterior


@pytest.fixture(autouse=True)
def migracao_do_zero():
    """Cada teste comeca sem a marca de "ja' migrei nesta execucao".

    inicializar_banco() memoiza pra nao repetir 11 migracoes por requisicao
    contra o Turso (ver o docstring dela). Nos testes isso seria veneno: o
    segundo teste apontaria pra um banco novo e vazio, veria a marca do
    primeiro e pularia a criacao do schema, quebrando com "no such table".

    autouse: vale pra TODO teste, inclusive os que criam banco sem passar pela
    fixture banco_temporario (:memory:, tmp_path proprio). Depender de cada um
    lembrar de resetar seria uma armadilha esperando o proximo teste novo.
    """
    banco.esquecer_migracao_aplicada()
    yield
    banco.esquecer_migracao_aplicada()


@pytest.fixture
def banco_temporario(monkeypatch, tmp_path):
    """Aponta o banco pra um arquivo temporario isolado (limpo automaticamente pelo pytest)."""
    caminho = tmp_path / "teste_cupcam.db"
    monkeypatch.setattr(banco, "DB_PATH", str(caminho))
    banco.inicializar_banco()
    return caminho


def headers_de_admin():
    """{"X-Sessao": ...} de uma conta admin nova no banco do teste.

    Desde os papeis (03/10/2026) toda rota de dados exige a sessao de quem chama.
    Os testes de rota escritos antes disso falam como o dono do app -- e o admin
    ve tudo, entao o comportamento que eles provam nao muda. Pedir DEPOIS do
    banco_temporario: a conta nasce no banco do teste.
    """
    import uuid

    from cupcam.gestao import usuarios

    # Email unico: um teste pode pedir dois clientes no mesmo banco.
    email = f"admin-{uuid.uuid4().hex[:8]}@cupcam.test"
    uid = usuarios.criar_usuario(email, "senha-dos-testes", "admin")
    sessao = usuarios.trocar_token_por_sessao(usuarios.gerar_token_de_login(uid))["sessao"]
    return {"X-Sessao": sessao}


def conta_com_sessao(email, papel):
    """(id, headers com X-API-Key + X-Sessao) de uma conta nova. Usa API_KEY de teste."""
    from cupcam.gestao import usuarios

    uid = usuarios.criar_usuario(email, "senha1", papel)
    sessao = usuarios.trocar_token_por_sessao(usuarios.gerar_token_de_login(uid))["sessao"]
    return uid, {"X-API-Key": "chave-de-teste", "X-Sessao": sessao}


@pytest.fixture
def mundo(banco_temporario, monkeypatch):
    """Escola minima com os 3 papeis (subprojetos B+C).

    Contas admin, coordenacao, professor A e B; turma 1A com uma aula de cada
    professor e uma sessao encerrada de cada aula; mais uma sessao do modo
    automatico (sem aula, sem dono).
    """
    from fastapi.testclient import TestClient

    import cupcam.web.api as api

    monkeypatch.setattr(api, "API_KEY", "chave-de-teste")
    admin, h_admin = conta_com_sessao("adm@x.com", "admin")
    coord, h_coord = conta_com_sessao("coo@x.com", "coordenacao")
    a, h_a = conta_com_sessao("a@x.com", "professor")
    b, h_b = conta_com_sessao("b@x.com", "professor")
    with banco.get_connection() as conn:
        t1 = conn.execute("INSERT INTO turmas (nome, sala_id) VALUES ('1A','s1')").lastrowid
        aula_a = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim, professor_id) "
            "VALUES (?, 1, '07:00', '08:00', ?)",
            (t1, a),
        ).lastrowid
        aula_b = conn.execute(
            "INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim, professor_id) "
            "VALUES (?, 2, '07:00', '08:00', ?)",
            (t1, b),
        ).lastrowid
        s_a = conn.execute(
            "INSERT INTO sessoes (turma_id, aula_id, iniciada_em, encerrada_em) "
            "VALUES (?, ?, '2026-09-28 07:00:00', '2026-09-28 08:00:00')",
            (t1, aula_a),
        ).lastrowid
        s_b = conn.execute(
            "INSERT INTO sessoes (turma_id, aula_id, iniciada_em, encerrada_em) "
            "VALUES (?, ?, '2026-09-29 07:00:00', '2026-09-29 08:00:00')",
            (t1, aula_b),
        ).lastrowid
        s_auto = conn.execute(
            "INSERT INTO sessoes (turma_id, iniciada_em, encerrada_em) "
            "VALUES (?, '2026-09-30 07:00:00', '2026-09-30 08:00:00')",
            (t1,),
        ).lastrowid
    return dict(
        c=TestClient(api.app), admin=admin, coord=coord, a=a, b=b, t1=t1,
        aula_a=aula_a, aula_b=aula_b, s_a=s_a, s_b=s_b, s_auto=s_auto,
        h_admin=h_admin, h_coord=h_coord, h_a=h_a, h_b=h_b,
    )
