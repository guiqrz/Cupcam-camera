"""Convites e links de nova senha (subprojeto A, 27/09/2026)."""

import threading
from datetime import datetime, timedelta

import pytest

import cupcam.persistencia.banco as banco
from cupcam.gestao import convites
from cupcam.gestao import usuarios as gestao_usuarios


@pytest.fixture
def admin_id(banco_temporario):
    return gestao_usuarios.criar_usuario("admin@escola.com", "senha1", "admin")


def _vencer(token):
    passado = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    with banco.get_connection() as conn:
        conn.execute(
            "UPDATE convites SET expira_em = ? WHERE token = ?",
            (passado, gestao_usuarios._impressao_digital(token)),
        )


def test_convite_vale_7_dias_e_guarda_so_o_hash(admin_id):
    gerado = convites.gerar_convite("Ana@Escola.com ", "professor", admin_id)
    assert convites.ler_link(gerado["token"]) == {"tipo": "convite", "email": "ana@escola.com"}
    with banco.get_connection() as conn:
        linha = conn.execute("SELECT token, expira_em FROM convites").fetchone()
    assert linha["token"] != gerado["token"]
    prazo = datetime.fromisoformat(linha["expira_em"]) - datetime.now()
    assert timedelta(days=6, hours=23) < prazo <= timedelta(days=7)


def test_aceitar_convite_cria_a_conta_com_nome_e_papel(admin_id):
    gerado = convites.gerar_convite("ana@escola.com", "coordenacao", admin_id)
    uid = convites.aceitar_convite(gerado["token"], "  Ana Prado ", "senha-nova")
    conta = gestao_usuarios.dados_da_conta(uid)
    assert (conta["nome"], conta["email"], conta["papel"]) == (
        "Ana Prado", "ana@escola.com", "coordenacao",
    )
    assert gestao_usuarios.autenticar("ana@escola.com", "senha-nova")["id"] == uid


def test_convite_vale_uma_vez_so(admin_id):
    gerado = convites.gerar_convite("ana@escola.com", "professor", admin_id)
    convites.aceitar_convite(gerado["token"], "Ana", "senha-nova")
    with pytest.raises(convites.LinkInvalidoError):
        convites.aceitar_convite(gerado["token"], "Ana", "senha-nova")
    with pytest.raises(convites.LinkInvalidoError):
        convites.ler_link(gerado["token"])


def test_clique_duplo_cria_uma_conta_so(admin_id):
    gerado = convites.gerar_convite("ana@escola.com", "professor", admin_id)
    resultados = []

    def aceitar():
        try:
            resultados.append(convites.aceitar_convite(gerado["token"], "Ana", "senha-nova"))
        except (convites.LinkInvalidoError, gestao_usuarios.EmailDuplicadoError) as erro:
            resultados.append(erro)

    fios = [threading.Thread(target=aceitar) for _ in range(2)]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join()

    assert sum(isinstance(r, int) for r in resultados) == 1
    with banco.get_connection() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS t FROM usuarios WHERE email = 'ana@escola.com'"
        ).fetchone()["t"]
    assert total == 1


def test_convite_vencido_e_cancelado_nao_valem(admin_id):
    vencido = convites.gerar_convite("a@escola.com", "professor", admin_id)
    _vencer(vencido["token"])
    with pytest.raises(convites.LinkInvalidoError):
        convites.ler_link(vencido["token"])

    cancelado = convites.gerar_convite("b@escola.com", "professor", admin_id)
    assert convites.cancelar_convite(cancelado["id"]) is True
    with pytest.raises(convites.LinkInvalidoError):
        convites.aceitar_convite(cancelado["token"], "Bia", "senha-nova")


def test_token_inexistente_e_link_invalido(admin_id):
    with pytest.raises(convites.LinkInvalidoError):
        convites.ler_link("nao-existe")


def test_convite_novo_pro_mesmo_email_cancela_o_antigo(admin_id):
    antigo = convites.gerar_convite("ana@escola.com", "professor", admin_id)
    novo = convites.gerar_convite("ANA@escola.com", "coordenacao", admin_id)
    with pytest.raises(convites.LinkInvalidoError):
        convites.ler_link(antigo["token"])
    assert convites.ler_link(novo["token"])["email"] == "ana@escola.com"
    assert [c["id"] for c in convites.listar_convites_pendentes()] == [novo["id"]]


def test_convidar_email_que_ja_tem_conta_e_recusado(admin_id):
    with pytest.raises(gestao_usuarios.EmailDuplicadoError):
        convites.gerar_convite("Admin@Escola.com", "professor", admin_id)


def test_convite_valida_email_e_papel(admin_id):
    with pytest.raises(convites.EmailInvalidoError):
        convites.gerar_convite("sem-arroba", "professor", admin_id)
    with pytest.raises(gestao_usuarios.PapelInvalidoError):
        convites.gerar_convite("a@escola.com", "aluno", admin_id)


def test_dados_invalidos_nao_queimam_o_convite(admin_id):
    gerado = convites.gerar_convite("ana@escola.com", "professor", admin_id)
    with pytest.raises(gestao_usuarios.SenhaInvalidaError):
        convites.aceitar_convite(gerado["token"], "Ana", "123")
    with pytest.raises(gestao_usuarios.NomeInvalidoError):
        convites.aceitar_convite(gerado["token"], "A", "senha-nova")
    assert convites.ler_link(gerado["token"])["tipo"] == "convite"


def test_nova_senha_vale_24h_troca_a_senha_e_derruba_sessoes(admin_id):
    prof = gestao_usuarios.criar_usuario("prof@escola.com", "senha-velha", "professor")
    sessao = gestao_usuarios.trocar_token_por_sessao(
        gestao_usuarios.gerar_token_de_login(prof)
    )["sessao"]

    gerado = convites.gerar_link_nova_senha(prof, admin_id)
    prazo = datetime.fromisoformat(gerado["expira_em"]) - datetime.now()
    assert timedelta(hours=23, minutes=59) < prazo <= timedelta(hours=24)
    assert convites.ler_link(gerado["token"]) == {"tipo": "nova_senha", "email": "prof@escola.com"}

    assert convites.definir_nova_senha(gerado["token"], "senha-nova") == prof
    assert gestao_usuarios.usuario_da_sessao(sessao) is None
    assert gestao_usuarios.autenticar("prof@escola.com", "senha-nova")["id"] == prof
    with pytest.raises(convites.LinkInvalidoError):
        convites.definir_nova_senha(gerado["token"], "outra-senha")


def test_link_de_nova_senha_de_conta_desativada_nao_vale(admin_id):
    prof = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    gerado = convites.gerar_link_nova_senha(prof, admin_id)
    gestao_usuarios.definir_ativo(prof, False)
    with pytest.raises(convites.LinkInvalidoError):
        convites.ler_link(gerado["token"])
    with pytest.raises(convites.LinkInvalidoError):
        convites.definir_nova_senha(gerado["token"], "senha-nova")


def test_convite_nao_serve_como_nova_senha_e_vice_versa(admin_id):
    convite = convites.gerar_convite("ana@escola.com", "professor", admin_id)
    with pytest.raises(convites.LinkInvalidoError):
        convites.definir_nova_senha(convite["token"], "senha-nova")
    prof = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    link = convites.gerar_link_nova_senha(prof, admin_id)
    with pytest.raises(convites.LinkInvalidoError):
        convites.aceitar_convite(link["token"], "Prof", "senha-nova")


def test_buscar_e_listar_pendentes_ignoram_nova_senha(admin_id):
    prof = gestao_usuarios.criar_usuario("prof@escola.com", "senha1", "professor")
    convites.gerar_link_nova_senha(prof, admin_id)
    convite = convites.gerar_convite("ana@escola.com", "professor", admin_id)
    pendentes = convites.listar_convites_pendentes()
    assert [c["email"] for c in pendentes] == ["ana@escola.com"]
    assert set(pendentes[0]) == {"id", "email", "papel", "criado_em", "expira_em"}
    assert convites.buscar_convite(convite["id"])["papel"] == "professor"
    assert convites.buscar_convite(9999) is None
