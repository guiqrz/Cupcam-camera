"""Convites e links de nova senha (subprojeto A, 27/09/2026).

Uma conta nova so' nasce por convite: a coordenacao (ou o admin) gera um link
preso a um email e a um papel, e a pessoa escolhe nome e senha na pagina
"Crie sua conta" do app (/convite/<token>). "Esqueci a senha" usa o mesmo mecanismo: um
link de nova senha que a coordenacao gera pra uma conta existente.

Regras que valem pros dois tipos:
  - o banco guarda so' o SHA-256 do token (usuarios._impressao_digital);
  - vale UMA vez: a queima e' um UPDATE condicional + rowcount, igual a
    trocar_token_por_sessao, entao dois cliques ao mesmo tempo nao passam;
  - a recusa sobe FORA do `with get_connection()`, pra o rollback nao
    desfazer a queima;
  - vencido, usado, cancelado ou inexistente: o MESMO erro (LinkInvalidoError).
    Quem tem o link na mao nao precisa saber qual foi o motivo.

Quem pode gerar, cancelar ou agir sobre quem NAO e' decidido aqui: isso e'
gestao/equipe.py, consultado pelas rotas da API.
"""

import secrets
from datetime import datetime, timedelta

from cupcam.gestao import usuarios
from cupcam.persistencia.banco import get_connection, inicializar_banco

DIAS_DE_VIDA_DO_CONVITE = 7
HORAS_DE_VIDA_DA_NOVA_SENHA = 24

# Papel de convite: nunca `aluno` (conta de aluno nasce bloqueada e nao e'
# convidada nesta fase).
PAPEIS_CONVIDAVEIS = ("admin", "coordenacao", "professor")

TAMANHO_MAXIMO_DO_EMAIL = 254


class LinkInvalidoError(ValueError):
    """Link vencido, usado, cancelado, inexistente ou de conta desativada. 404."""


class EmailInvalidoError(ValueError):
    """Email sem @ ou comprido demais. 422 na camada web."""


def _prazo(delta):
    return (datetime.now() + delta).isoformat(timespec="seconds")


def _validar_email(email):
    normalizado = usuarios._normalizar_email(email)
    local, arroba, dominio = normalizado.partition("@")
    if not (local and arroba and dominio) or len(normalizado) > TAMANHO_MAXIMO_DO_EMAIL:
        raise EmailInvalidoError("email invalido.")
    return normalizado


def _inserir_link(conn, tipo, email, papel, usuario_id, criado_por, expira_em):
    token = secrets.token_urlsafe(32)
    convite_id = conn.execute(
        "INSERT INTO convites (token, tipo, email, papel, usuario_id, criado_por, "
        "criado_em, expira_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            usuarios._impressao_digital(token), tipo, email, papel, usuario_id,
            criado_por, usuarios._agora_iso(), expira_em,
        ),
    ).lastrowid
    return {"id": convite_id, "token": token, "expira_em": expira_em}


def gerar_convite(email, papel, criado_por):
    """Cria o convite e devolve o token CRU (unica vez em que ele existe).

    Um convite pendente pro mesmo email e' CANCELADO: nunca ficam dois links
    vivos pra mesma pessoa, e o que vale e' sempre o ultimo que a
    coordenacao mandou.
    """
    email = _validar_email(email)
    if papel not in PAPEIS_CONVIDAVEIS:
        raise usuarios.PapelInvalidoError(f"papel invalido: {papel}")
    inicializar_banco()
    agora = usuarios._agora_iso()
    with get_connection() as conn:
        existe = conn.execute(
            "SELECT 1 FROM usuarios WHERE email = ? COLLATE NOCASE", (email,)
        ).fetchone()
        if existe is None:
            conn.execute(
                "UPDATE convites SET cancelado_em = ? WHERE tipo = 'convite' "
                "AND email = ? AND usado_em IS NULL AND cancelado_em IS NULL",
                (agora, email),
            )
            gerado = _inserir_link(
                conn, "convite", email, papel, None, criado_por,
                _prazo(timedelta(days=DIAS_DE_VIDA_DO_CONVITE)),
            )
    if existe is not None:
        raise usuarios.EmailDuplicadoError("ja existe uma conta com esse email.")
    return gerado


def gerar_link_nova_senha(usuario_id, criado_por):
    """Link de 24h pra `usuario_id` definir uma senha nova. Cancela o anterior."""
    inicializar_banco()
    agora = usuarios._agora_iso()
    with get_connection() as conn:
        conta = conn.execute(
            "SELECT email FROM usuarios WHERE id = ?", (usuario_id,)
        ).fetchone()
        if conta is not None:
            conn.execute(
                "UPDATE convites SET cancelado_em = ? WHERE tipo = 'nova_senha' "
                "AND usuario_id = ? AND usado_em IS NULL AND cancelado_em IS NULL",
                (agora, usuario_id),
            )
            gerado = _inserir_link(
                conn, "nova_senha", conta["email"], None, usuario_id, criado_por,
                _prazo(timedelta(hours=HORAS_DE_VIDA_DA_NOVA_SENHA)),
            )
    if conta is None:
        raise LinkInvalidoError("conta inexistente.")
    return gerado


# Link "vivo": nao usado, nao cancelado, no prazo e -- se for de nova senha --
# de conta ativa. Um SQL so' pra leitura e pra queima, pra as duas nunca
# discordarem sobre o que e' valido.
_LINK_VIVO = (
    "c.usado_em IS NULL AND c.cancelado_em IS NULL AND c.expira_em >= ? "
    "AND (c.tipo = 'convite' OR EXISTS ("
    "SELECT 1 FROM usuarios u WHERE u.id = c.usuario_id AND u.ativo = 1))"
)


def ler_link(token):
    """{tipo, email} do link vivo, ou LinkInvalidoError."""
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            f"SELECT c.tipo, c.email FROM convites c WHERE c.token = ? AND {_LINK_VIVO}",
            (usuarios._impressao_digital(token or ""), usuarios._agora_iso()),
        ).fetchone()
    if linha is None:
        raise LinkInvalidoError("link invalido.")
    return {"tipo": linha["tipo"], "email": linha["email"]}


def _queimar(conn, token, tipo):
    """Marca o link como usado se (e so' se) ele estava vivo. Devolve a linha ou None."""
    impressao = usuarios._impressao_digital(token or "")
    agora = usuarios._agora_iso()
    queimou = conn.execute(
        f"UPDATE convites SET usado_em = ? WHERE id = ("
        f"SELECT c.id FROM convites c WHERE c.token = ? AND c.tipo = ? AND {_LINK_VIVO})",
        (agora, impressao, tipo, agora),
    ).rowcount == 1
    if not queimou:
        return None
    return conn.execute(
        "SELECT email, papel, usuario_id FROM convites WHERE token = ?", (impressao,)
    ).fetchone()


def aceitar_convite(token, nome, senha):
    """Cria a conta do convite e devolve o id.

    Valida nome e senha ANTES de queimar: um erro de digitacao nao pode
    gastar o convite. O email duplicado (alguem criou a conta por outro
    caminho entre o convite e o aceite) e' conferido na MESMA transacao da
    queima; nesse caso nada e' gravado e o convite continua vivo.
    """
    nome = usuarios.validar_nome(nome)
    usuarios.validar_senha_nova(senha)
    senha_hash = usuarios.hash_da_senha(senha)
    inicializar_banco()

    recusa = None
    usuario_id = None
    with get_connection() as conn:
        vivo = conn.execute(
            f"SELECT c.email FROM convites c WHERE c.token = ? AND c.tipo = 'convite' AND {_LINK_VIVO}",
            (usuarios._impressao_digital(token or ""), usuarios._agora_iso()),
        ).fetchone()
        duplicado = vivo is not None and conn.execute(
            "SELECT 1 FROM usuarios WHERE email = ? COLLATE NOCASE", (vivo["email"],)
        ).fetchone() is not None

        if duplicado:
            recusa = usuarios.EmailDuplicadoError("ja existe uma conta com esse email.")
        else:
            convite = _queimar(conn, token, "convite")
            if convite is None:
                recusa = LinkInvalidoError("link invalido.")
            else:
                usuario_id = conn.execute(
                    "INSERT INTO usuarios (email, senha_hash, papel, ativo, criado_em, nome) "
                    "VALUES (?, ?, ?, 1, ?, ?)",
                    (convite["email"], senha_hash, convite["papel"], usuarios._agora_iso(), nome),
                ).lastrowid

    if recusa is not None:
        raise recusa
    return usuario_id


def definir_nova_senha(token, senha):
    """Troca a senha da conta do link, derruba TODAS as sessoes dela, devolve o id."""
    usuarios.validar_senha_nova(senha)
    senha_hash = usuarios.hash_da_senha(senha)
    inicializar_banco()
    usuario_id = None
    with get_connection() as conn:
        link = _queimar(conn, token, "nova_senha")
        if link is not None:
            usuario_id = link["usuario_id"]
            conn.execute(
                "UPDATE usuarios SET senha_hash = ? WHERE id = ?", (senha_hash, usuario_id)
            )
    if usuario_id is None:
        raise LinkInvalidoError("link invalido.")
    # Quem pediu nova senha pode estar reagindo a "alguem pegou minha senha":
    # toda sessao aberta com a senha velha cai.
    usuarios.encerrar_todas_as_sessoes(usuario_id)
    return usuario_id


def buscar_convite(convite_id):
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id, tipo, email, papel, usado_em, cancelado_em FROM convites WHERE id = ?",
            (convite_id,),
        ).fetchone()
    return dict(linha) if linha is not None else None


def cancelar_convite(convite_id):
    """Cancela um link ainda nao usado. True se cancelou, False se nao havia o que cancelar."""
    inicializar_banco()
    with get_connection() as conn:
        return conn.execute(
            "UPDATE convites SET cancelado_em = ? WHERE id = ? "
            "AND usado_em IS NULL AND cancelado_em IS NULL",
            (usuarios._agora_iso(), convite_id),
        ).rowcount == 1


def listar_convites_pendentes():
    """Convites (nao links de nova senha) ainda vivos, do mais novo pro mais velho."""
    inicializar_banco()
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT id, email, papel, criado_em, expira_em FROM convites "
            "WHERE tipo = 'convite' AND usado_em IS NULL AND cancelado_em IS NULL "
            "AND expira_em >= ? ORDER BY criado_em DESC, id DESC",
            (usuarios._agora_iso(),),
        ).fetchall()
    return [dict(linha) for linha in linhas]
