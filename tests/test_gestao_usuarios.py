"""Testes de cupcam/gestao/usuarios.py — contas, hash, tokens, sessao, rate limit."""

import hashlib
import threading
from datetime import datetime, timedelta

import bcrypt
import pytest

import cupcam.persistencia.banco as banco
from cupcam.gestao import usuarios as gestao_usuarios


def _sha256(valor):
    return hashlib.sha256(valor.encode("utf-8")).hexdigest()


def _sessao_de(email, senha="senha1", papel="professor"):
    """Cria a conta e devolve (usuario_id, sessao) pelo fluxo real de troca."""
    usuario_id = gestao_usuarios.criar_usuario(email, senha, papel)
    token = gestao_usuarios.gerar_token_de_login(usuario_id)
    return usuario_id, gestao_usuarios.trocar_token_por_sessao(token)["sessao"]


def _envelhecer_sessao(sessao, dias):
    passado = datetime.now() - timedelta(days=dias)
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE sessoes_login SET criado_em = ? WHERE token = ?",
            (passado.isoformat(timespec="seconds"), _sha256(sessao)),
        )


def test_schema_cria_tabelas_de_usuarios(banco_temporario):
    with banco.get_connection() as conn:
        tabelas = {
            linha["name"]
            for linha in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    assert "usuarios" in tabelas
    assert "tokens_login" in tabelas
    assert "sessoes_login" in tabelas
    assert "tentativas_login_falhas" in tabelas


def test_criar_usuario_e_autenticar(banco_temporario):
    usuario_id = gestao_usuarios.criar_usuario(
        "prof@escola.com", "senha-forte-123", "professor"
    )
    assert usuario_id > 0

    resultado = gestao_usuarios.autenticar("prof@escola.com", "senha-forte-123")
    assert resultado["id"] == usuario_id
    assert resultado["email"] == "prof@escola.com"
    assert resultado["papel"] == "professor"


def test_autenticar_senha_errada_recusa(banco_temporario):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha-certa", "professor")
    with pytest.raises(gestao_usuarios.CredenciaisInvalidasError):
        gestao_usuarios.autenticar("prof@escola.com", "senha-errada")


def test_autenticar_email_inexistente_recusa(banco_temporario):
    with pytest.raises(gestao_usuarios.CredenciaisInvalidasError):
        gestao_usuarios.autenticar("ninguem@escola.com", "qualquer")


def test_email_duplicado_recusa(banco_temporario):
    gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    with pytest.raises(gestao_usuarios.EmailDuplicadoError):
        gestao_usuarios.criar_usuario("prof@escola.com", "senha2", "coordenacao")


def test_papel_invalido_recusa(banco_temporario):
    with pytest.raises(gestao_usuarios.PapelInvalidoError):
        gestao_usuarios.criar_usuario("x@escola.com", "senha1", "diretor")


def test_aluno_nasce_bloqueado(banco_temporario):
    usuario_id = gestao_usuarios.criar_usuario("aluno@escola.com", "senha1", "aluno")
    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT ativo FROM usuarios WHERE id = ?", (usuario_id,)
        ).fetchone()
    assert linha["ativo"] == 0


def test_autenticar_conta_bloqueada_recusa(banco_temporario):
    gestao_usuarios.criar_usuario("aluno@escola.com", "senha1", "aluno")
    with pytest.raises(gestao_usuarios.CredenciaisInvalidasError):
        gestao_usuarios.autenticar("aluno@escola.com", "senha1")


# --- enumeracao de usuario e o limite de 72 bytes do bcrypt -------------------


def _contar_checkpw(monkeypatch):
    """Troca bcrypt.checkpw por um espiao que conta as chamadas."""
    chamadas = []
    original = bcrypt.checkpw

    def espiao(senha, senha_hash):
        chamadas.append(senha_hash)
        return original(senha, senha_hash)

    monkeypatch.setattr(gestao_usuarios.bcrypt, "checkpw", espiao)
    return chamadas


def test_email_inexistente_ainda_paga_o_bcrypt(banco_temporario, monkeypatch):
    """Sem o bcrypt falso, email inexistente responde em ~0ms e senha errada em
    ~250ms: a diferenca de tempo entrega quais emails tem conta."""
    chamadas = _contar_checkpw(monkeypatch)
    with pytest.raises(gestao_usuarios.CredenciaisInvalidasError):
        gestao_usuarios.autenticar("ninguem@escola.com", "qualquer")
    assert chamadas == [gestao_usuarios._HASH_PARA_GASTAR_TEMPO]


def test_conta_bloqueada_ainda_paga_o_bcrypt(banco_temporario, monkeypatch):
    gestao_usuarios.criar_usuario("aluno@escola.com", "senha1", "aluno")
    chamadas = _contar_checkpw(monkeypatch)
    with pytest.raises(gestao_usuarios.CredenciaisInvalidasError):
        gestao_usuarios.autenticar("aluno@escola.com", "senha1")
    assert chamadas == [gestao_usuarios._HASH_PARA_GASTAR_TEMPO]


def test_hash_falso_tem_o_mesmo_custo_dos_hashes_reais():
    """Custo diferente = tempo diferente = a enumeracao volta pela porta do lado."""
    custo_real = bcrypt.gensalt().decode("ascii")[:7]  # "$2b$12$"
    assert gestao_usuarios._HASH_PARA_GASTAR_TEMPO.decode("ascii")[:7] == custo_real


def test_senha_acima_de_72_bytes_no_login_e_credencial_invalida(banco_temporario):
    """bcrypt 5.x levanta ValueError acima de 72 bytes — virava 500 so' pra
    email EXISTENTE, outra forma de enumerar conta."""
    gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    with pytest.raises(gestao_usuarios.CredenciaisInvalidasError):
        gestao_usuarios.autenticar("prof@escola.com", "a" * 73)
    with pytest.raises(gestao_usuarios.CredenciaisInvalidasError):
        gestao_usuarios.autenticar("ninguem@escola.com", "a" * 73)


def test_limite_de_72_bytes_conta_bytes_nao_caracteres(banco_temporario):
    """'e' com acento ocupa 2 bytes em UTF-8: 37 dele = 74 bytes, acima do teto."""
    with pytest.raises(gestao_usuarios.SenhaInvalidaError):
        gestao_usuarios.criar_usuario("prof@escola.com", "é" * 37, "professor")


def test_criar_usuario_recusa_senha_acima_de_72_bytes(banco_temporario):
    with pytest.raises(gestao_usuarios.SenhaInvalidaError):
        gestao_usuarios.criar_usuario("prof@escola.com", "a" * 73, "professor")


def test_criar_usuario_aceita_senha_de_exatos_72_bytes(banco_temporario):
    gestao_usuarios.criar_usuario("prof@escola.com", "a" * 72, "professor")
    assert gestao_usuarios.autenticar("prof@escola.com", "a" * 72)["papel"] == "professor"


# --- token de troca -------------------------------------------------------------


def test_gerar_e_trocar_token(banco_temporario):
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)

    resultado = gestao_usuarios.trocar_token_por_sessao(token)
    assert resultado["usuario"]["id"] == usuario_id
    assert resultado["usuario"]["papel"] == "professor"
    assert len(resultado["sessao"]) > 20


def test_banco_guarda_so_o_hash_dos_tokens(banco_temporario):
    """Um vazamento do banco (backup, painel do Turso) nao pode virar login."""
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)
    sessao = gestao_usuarios.trocar_token_por_sessao(token)["sessao"]

    with banco.get_connection() as conn:
        tokens = [l["token"] for l in conn.execute("SELECT token FROM tokens_login")]
        sessoes = [l["token"] for l in conn.execute("SELECT token FROM sessoes_login")]
    assert tokens == [_sha256(token)]
    assert sessoes == [_sha256(sessao)]


def test_trocar_token_usado_2x_falha_na_segunda(banco_temporario):
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)

    gestao_usuarios.trocar_token_por_sessao(token)
    with pytest.raises(gestao_usuarios.TokenInvalidoError):
        gestao_usuarios.trocar_token_por_sessao(token)


def test_trocar_token_inexistente_falha(banco_temporario):
    with pytest.raises(gestao_usuarios.TokenInvalidoError):
        gestao_usuarios.trocar_token_por_sessao("token-que-nao-existe")


def _expirar_token(token):
    # Reescreve criado_em pra 61s atras -- expira sem precisar de sleep real.
    passado = datetime.now() - timedelta(seconds=61)
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE tokens_login SET criado_em = ? WHERE token = ?",
            (passado.isoformat(timespec="seconds"), _sha256(token)),
        )


def test_trocar_token_expirado_falha(banco_temporario):
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)
    _expirar_token(token)

    with pytest.raises(gestao_usuarios.TokenInvalidoError):
        gestao_usuarios.trocar_token_por_sessao(token)


def test_token_expirado_fica_marcado_usado(banco_temporario):
    """Regressao: o `raise` dentro do `with get_connection()` fazia ROLLBACK e
    desfazia o usado=1, contra o que a docstring prometia."""
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)
    _expirar_token(token)

    with pytest.raises(gestao_usuarios.TokenInvalidoError):
        gestao_usuarios.trocar_token_por_sessao(token)

    with banco.get_connection() as conn:
        usado = conn.execute(
            "SELECT usado FROM tokens_login WHERE token = ?", (_sha256(token),)
        ).fetchone()["usado"]
    assert usado == 1


def test_trocar_token_de_conta_desativada_falha(banco_temporario):
    """Conta desativada entre o login e a troca nao ganha sessao."""
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)
    with banco.get_connection() as conn:
        conn.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (usuario_id,))

    with pytest.raises(gestao_usuarios.TokenInvalidoError):
        gestao_usuarios.trocar_token_por_sessao(token)
    with banco.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM sessoes_login").fetchone()["n"] == 0


def test_duas_trocas_simultaneas_do_mesmo_token_geram_uma_sessao(banco_temporario):
    """Uso unico de verdade: SELECT-depois-UPDATE deixava as duas passarem."""
    usuario_id = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)

    largada = threading.Barrier(2)
    sucessos, falhas = [], []

    def trocar():
        largada.wait()
        try:
            sucessos.append(gestao_usuarios.trocar_token_por_sessao(token))
        except gestao_usuarios.TokenInvalidoError as erro:
            falhas.append(erro)

    threads = [threading.Thread(target=trocar) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(sucessos) == 1
    assert len(falhas) == 1
    with banco.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM sessoes_login").fetchone()["n"] == 1


# --- sessao ---------------------------------------------------------------------


def test_usuario_da_sessao_valida(banco_temporario):
    usuario_id, sessao = _sessao_de("prof@escola.com")
    usuario = gestao_usuarios.usuario_da_sessao(sessao)
    assert usuario == {
        "id": usuario_id,
        "email": "prof@escola.com",
        "papel": "professor",
        "nome": "",
    }


def test_usuario_da_sessao_invalida_devolve_none(banco_temporario):
    assert gestao_usuarios.usuario_da_sessao("sessao-que-nao-existe") is None


def test_usuario_da_sessao_vazia_devolve_none(banco_temporario):
    assert gestao_usuarios.usuario_da_sessao("") is None
    assert gestao_usuarios.usuario_da_sessao(None) is None


def test_sessao_expira_depois_de_7_dias(banco_temporario):
    _, sessao = _sessao_de("prof@escola.com")
    _envelhecer_sessao(sessao, dias=gestao_usuarios.DIAS_DE_VIDA_DA_SESSAO + 1)
    assert gestao_usuarios.usuario_da_sessao(sessao) is None


def test_sessao_ainda_vale_perto_do_fim_do_prazo(banco_temporario):
    _, sessao = _sessao_de("prof@escola.com")
    _envelhecer_sessao(sessao, dias=gestao_usuarios.DIAS_DE_VIDA_DA_SESSAO - 1)
    assert gestao_usuarios.usuario_da_sessao(sessao) is not None


def test_sessao_de_conta_desativada_nao_vale(banco_temporario):
    usuario_id, sessao = _sessao_de("prof@escola.com")
    with banco.get_connection() as conn:
        conn.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (usuario_id,))
    assert gestao_usuarios.usuario_da_sessao(sessao) is None


def test_encerrar_sessao_invalida_a_sessao(banco_temporario):
    _, sessao = _sessao_de("prof@escola.com")
    gestao_usuarios.encerrar_sessao(sessao)
    assert gestao_usuarios.usuario_da_sessao(sessao) is None


def test_encerrar_sessao_e_idempotente(banco_temporario):
    _, sessao = _sessao_de("prof@escola.com")
    gestao_usuarios.encerrar_sessao(sessao)
    gestao_usuarios.encerrar_sessao(sessao)
    gestao_usuarios.encerrar_sessao("sessao-que-nunca-existiu")
    gestao_usuarios.encerrar_sessao("")


def test_encerrar_sessao_nao_derruba_as_outras_da_conta(banco_temporario):
    usuario_id, sessao_1 = _sessao_de("prof@escola.com")
    token = gestao_usuarios.gerar_token_de_login(usuario_id)
    sessao_2 = gestao_usuarios.trocar_token_por_sessao(token)["sessao"]

    gestao_usuarios.encerrar_sessao(sessao_1)
    assert gestao_usuarios.usuario_da_sessao(sessao_2) is not None


# --- rate limit -----------------------------------------------------------------


def _reservar_varias(quantidade, ip="10.0.0.1", email="prof@escola.com"):
    for _ in range(quantidade):
        gestao_usuarios.reservar_tentativa_de_login(ip, email)


def _contar_tentativas():
    with banco.get_connection() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM tentativas_login_falhas"
        ).fetchone()["n"]


def test_limite_por_ip_deixa_passar_ate_5(banco_temporario):
    # Emails diferentes: isola o limite por IP do limite por conta.
    for indice in range(5):
        gestao_usuarios.reservar_tentativa_de_login("10.0.0.1", f"p{indice}@escola.com")


def test_limite_por_ip_barra_a_6a(banco_temporario):
    for indice in range(5):
        gestao_usuarios.reservar_tentativa_de_login("10.0.0.1", f"p{indice}@escola.com")
    with pytest.raises(gestao_usuarios.LimiteDeTentativasError):
        gestao_usuarios.reservar_tentativa_de_login("10.0.0.1", "outro@escola.com")


def test_limite_e_por_ip_nao_global(banco_temporario):
    for indice in range(5):
        gestao_usuarios.reservar_tentativa_de_login("10.0.0.1", f"p{indice}@escola.com")
    gestao_usuarios.reservar_tentativa_de_login("10.0.0.2", "outro@escola.com")


def test_limite_por_conta_barra_a_11a_vinda_de_ips_diferentes(banco_temporario):
    """Rotacionar IP (botnet, VPN) nao pode dar tentativas infinitas numa conta."""
    for indice in range(10):
        gestao_usuarios.reservar_tentativa_de_login(f"10.0.0.{indice}", "prof@escola.com")
    with pytest.raises(gestao_usuarios.LimiteDeTentativasError):
        gestao_usuarios.reservar_tentativa_de_login("10.0.1.99", "prof@escola.com")


def test_limite_por_conta_ignora_caixa_e_espacos(banco_temporario):
    for indice in range(10):
        gestao_usuarios.reservar_tentativa_de_login(f"10.0.0.{indice}", "prof@escola.com")
    with pytest.raises(gestao_usuarios.LimiteDeTentativasError):
        gestao_usuarios.reservar_tentativa_de_login("10.0.1.99", "  PROF@Escola.com ")


def test_tentativa_barrada_nao_fica_registrada(banco_temporario):
    """Senao quem insiste depois do 429 empurra o desbloqueio pra frente sozinho."""
    _reservar_varias(5)
    with pytest.raises(gestao_usuarios.LimiteDeTentativasError):
        gestao_usuarios.reservar_tentativa_de_login("10.0.0.1", "prof@escola.com")
    assert _contar_tentativas() == 5


def test_liberar_tentativa_apaga_a_reserva(banco_temporario):
    """Login certo nao conta como falha."""
    tentativa_id = gestao_usuarios.reservar_tentativa_de_login("10.0.0.1", "prof@escola.com")
    assert _contar_tentativas() == 1
    gestao_usuarios.liberar_tentativa_de_login(tentativa_id)
    assert _contar_tentativas() == 0


def test_reserva_guarda_o_email_normalizado(banco_temporario):
    gestao_usuarios.reservar_tentativa_de_login("10.0.0.1", " Prof@Escola.COM ")
    with banco.get_connection() as conn:
        email = conn.execute("SELECT email FROM tentativas_login_falhas").fetchone()["email"]
    assert email == "prof@escola.com"


def test_rajada_paralela_nao_passa_inteira_pelo_limite(banco_temporario):
    """Checar-depois-registrar deixava N requisicoes simultaneas passarem todas
    pela contagem antes de qualquer uma gravar a falha."""
    total = 12
    largada = threading.Barrier(total)
    liberadas, barradas, erros = [], [], []

    def tentar(indice):
        largada.wait()
        try:
            gestao_usuarios.reservar_tentativa_de_login("10.0.0.1", f"p{indice}@escola.com")
            liberadas.append(indice)
        except gestao_usuarios.LimiteDeTentativasError:
            barradas.append(indice)
        except Exception as erro:  # "database is locked" e afins nao podem sumir
            erros.append(erro)

    threads = [threading.Thread(target=tentar, args=(i,)) for i in range(total)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert erros == []
    # Exatamente o limite: o SQLite serializa as escritas, entao cada reserva
    # enxerga as anteriores — nem uma a mais passa, nem uma legitima e' perdida.
    assert len(liberadas) == gestao_usuarios.LIMITE_DE_TENTATIVAS
    assert len(barradas) == total - gestao_usuarios.LIMITE_DE_TENTATIVAS


def _inserir_tentativa_antiga(minutos_atras, ip="10.0.0.1", email="prof@escola.com"):
    passado = datetime.now() - timedelta(minutes=minutos_atras)
    with banco.get_connection() as conn:
        conn.execute(
            "INSERT INTO tentativas_login_falhas (ip, email, ocorrido_em) VALUES (?, ?, ?)",
            (ip, email, passado.isoformat(timespec="seconds")),
        )


def test_tentativa_fora_da_janela_do_ip_nao_conta(banco_temporario):
    for indice in range(5):
        _inserir_tentativa_antiga(6, email=f"p{indice}@escola.com")
    gestao_usuarios.reservar_tentativa_de_login("10.0.0.1", "outro@escola.com")


def test_falhas_de_10_minutos_atras_ainda_contam_pra_conta(banco_temporario):
    """Janela da conta (15 min) e' maior que a do IP (5 min)."""
    for indice in range(10):
        _inserir_tentativa_antiga(10, ip=f"10.0.0.{indice}")
    with pytest.raises(gestao_usuarios.LimiteDeTentativasError):
        gestao_usuarios.reservar_tentativa_de_login("10.0.1.99", "prof@escola.com")


def test_reservar_apaga_linhas_mais_velhas_que_a_maior_janela(banco_temporario):
    _inserir_tentativa_antiga(16)
    _inserir_tentativa_antiga(14)
    gestao_usuarios.reservar_tentativa_de_login("10.0.0.9", "outro@escola.com")
    # A de 16 min saiu; a de 14 (ainda dentro da janela da conta) e a nova ficam.
    assert _contar_tentativas() == 2


# --- nome da conta (27/09/2026) -----------------------------------------------


def test_sessao_e_troca_de_token_devolvem_o_nome(banco_temporario):
    usuario_id = gestao_usuarios.criar_usuario("admin@escola.com", "senha1", "admin")
    with banco.get_connection() as conn:
        conn.execute("UPDATE usuarios SET nome = 'Strix' WHERE id = ?", (usuario_id,))

    token = gestao_usuarios.gerar_token_de_login(usuario_id)
    troca = gestao_usuarios.trocar_token_por_sessao(token)
    assert troca["usuario"]["nome"] == "Strix"
    assert gestao_usuarios.usuario_da_sessao(troca["sessao"])["nome"] == "Strix"


# --- subprojeto A: conta, senha, sessoes, pessoas (27/09/2026) ---------------


def _nova_sessao_de(usuario_id):
    token = gestao_usuarios.gerar_token_de_login(usuario_id)
    return gestao_usuarios.trocar_token_por_sessao(token)["sessao"]


def test_validar_senha_nova_exige_6_caracteres_e_ate_72_bytes():
    gestao_usuarios.validar_senha_nova("123456")
    with pytest.raises(gestao_usuarios.SenhaInvalidaError):
        gestao_usuarios.validar_senha_nova("12345")
    with pytest.raises(gestao_usuarios.SenhaInvalidaError):
        gestao_usuarios.validar_senha_nova("é" * 37)  # 74 bytes


def test_validar_nome_tira_espacos_e_exige_2_a_120():
    assert gestao_usuarios.validar_nome("  Ana Prado ") == "Ana Prado"
    for ruim in ["", " ", "A", "x" * 121]:
        with pytest.raises(gestao_usuarios.NomeInvalidoError):
            gestao_usuarios.validar_nome(ruim)


def test_dados_da_conta_e_alterar_nome(banco_temporario):
    uid = gestao_usuarios.criar_usuario("ana@escola.com", "senha1", "professor")
    assert gestao_usuarios.alterar_nome(uid, "  Ana  ") == "Ana"
    dados = gestao_usuarios.dados_da_conta(uid)
    assert dados["nome"] == "Ana"
    assert dados["email"] == "ana@escola.com"
    assert dados["papel"] == "professor"
    assert dados["ativo"] is True
    assert gestao_usuarios.dados_da_conta(9999) is None


def test_trocar_senha_confere_a_atual_e_derruba_so_as_outras_sessoes(banco_temporario):
    uid = gestao_usuarios.criar_usuario("ana@escola.com", "senha-velha", "professor")
    esta = _nova_sessao_de(uid)
    outra = _nova_sessao_de(uid)

    with pytest.raises(gestao_usuarios.SenhaAtualIncorretaError):
        gestao_usuarios.trocar_senha(uid, "errada", "senha-nova", esta)

    gestao_usuarios.trocar_senha(uid, "senha-velha", "senha-nova", esta)
    assert gestao_usuarios.usuario_da_sessao(esta) is not None
    assert gestao_usuarios.usuario_da_sessao(outra) is None
    assert gestao_usuarios.autenticar("ana@escola.com", "senha-nova")["id"] == uid


def test_trocar_senha_valida_a_nova(banco_temporario):
    uid = gestao_usuarios.criar_usuario("ana@escola.com", "senha-velha", "professor")
    with pytest.raises(gestao_usuarios.SenhaInvalidaError):
        gestao_usuarios.trocar_senha(uid, "senha-velha", "123", _nova_sessao_de(uid))


def test_encerrar_todas_as_sessoes(banco_temporario):
    uid = gestao_usuarios.criar_usuario("ana@escola.com", "senha1", "professor")
    a, b = _nova_sessao_de(uid), _nova_sessao_de(uid)
    gestao_usuarios.encerrar_todas_as_sessoes(uid)
    assert gestao_usuarios.usuario_da_sessao(a) is None
    assert gestao_usuarios.usuario_da_sessao(b) is None


def test_desativar_derruba_sessoes_e_reativar_volta_o_login(banco_temporario):
    uid = gestao_usuarios.criar_usuario("ana@escola.com", "senha1", "professor")
    sessao = _nova_sessao_de(uid)
    gestao_usuarios.definir_ativo(uid, False)
    assert gestao_usuarios.usuario_da_sessao(sessao) is None
    with pytest.raises(gestao_usuarios.CredenciaisInvalidasError):
        gestao_usuarios.autenticar("ana@escola.com", "senha1")
    gestao_usuarios.definir_ativo(uid, True)
    assert gestao_usuarios.autenticar("ana@escola.com", "senha1")["id"] == uid


def test_listar_pessoas_e_contar_admins(banco_temporario):
    admin = gestao_usuarios.criar_usuario("admin@escola.com", "senha1", "admin")
    prof = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    gestao_usuarios.definir_ativo(prof, False)
    pessoas = {p["id"]: p for p in gestao_usuarios.listar_pessoas()}
    assert pessoas[admin]["ativo"] is True and pessoas[prof]["ativo"] is False
    assert "senha_hash" not in pessoas[admin]
    assert gestao_usuarios.contar_admins_ativos() == 1


def test_reservar_tentativa_sem_email_conta_so_por_ip(banco_temporario):
    for _ in range(gestao_usuarios.LIMITE_DE_TENTATIVAS):
        gestao_usuarios.reservar_tentativa_de_login("10.0.0.9", None)
    with pytest.raises(gestao_usuarios.LimiteDeTentativasError):
        gestao_usuarios.reservar_tentativa_de_login("10.0.0.9", None)
    # Outro IP nao herda o bloqueio: sem email, nao ha' contador "por conta".
    gestao_usuarios.reservar_tentativa_de_login("10.0.0.10", None)
