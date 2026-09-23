"""Contas de acesso ao app (fatia 1 do login, 22/09/2026).

4 papeis: admin, coordenacao, professor, aluno. `aluno` nasce sempre
bloqueado (ativo=0) -- a conta existe no schema mas o login e' recusado,
"em breve". So' o admin cria conta de coordenacao/professor (ver rota
POST /auth/criar-usuario em cupcam/web/api.py, que exige sessao admin).

Sem validacao de email nesta fatia -- fora de escopo (spec de 22/09).
"""

import secrets
from datetime import datetime, timedelta

import bcrypt

from cupcam.persistencia.banco import get_connection, inicializar_banco

PAPEIS_VALIDOS = ("admin", "coordenacao", "professor", "aluno")

# Token de troca (URL) vive so' 60s -- ver spec. Sessao nao expira nesta
# fatia (fora de escopo: "esqueci senha"/expiracao ficam pra depois).
SEGUNDOS_DE_VIDA_DO_TOKEN = 60

# Rate limit do POST /auth/login: 5 tentativas erradas por IP em 5 minutos.
JANELA_DE_TENTATIVAS_MINUTOS = 5
LIMITE_DE_TENTATIVAS = 5


class EmailDuplicadoError(ValueError):
    """Email ja cadastrado. Vira 409 na camada web."""


class PapelInvalidoError(ValueError):
    """Papel fora de PAPEIS_VALIDOS. Vira 422 na camada web."""


class CredenciaisInvalidasError(ValueError):
    """Email, senha ou conta bloqueada. Vira 401 na camada web.

    Mensagem generica de proposito: nunca revela QUAL dos tres motivos foi
    (email inexistente vs senha errada vs ativo=0) -- diferenciar deixaria
    um atacante descobrir quais emails tem conta.
    """


class TokenInvalidoError(ValueError):
    """Token de troca inexistente, ja usado, ou expirado. Vira 401 na camada web."""


def criar_usuario(email, senha, papel):
    """Cria uma conta e devolve o id. `aluno` nasce sempre bloqueado."""
    inicializar_banco()
    if papel not in PAPEIS_VALIDOS:
        raise PapelInvalidoError(f"papel invalido: {papel}")

    senha_hash = bcrypt.hashpw(senha.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    ativo = 0 if papel == "aluno" else 1

    with get_connection() as conn:
        existe = conn.execute(
            "SELECT id FROM usuarios WHERE email = ? COLLATE NOCASE", (email,)
        ).fetchone()
        if existe is not None:
            raise EmailDuplicadoError(f"ja existe uma conta com o email {email}")

        cursor = conn.execute(
            "INSERT INTO usuarios (email, senha_hash, papel, ativo, criado_em) "
            "VALUES (?, ?, ?, ?, ?)",
            (email, senha_hash, papel, ativo, datetime.now().isoformat(timespec="seconds")),
        )
        return cursor.lastrowid


def autenticar(email, senha):
    """Confere email+senha. Devolve {id, email, papel} ou recusa.

    Mesma mensagem para email inexistente, senha errada e conta bloqueada
    -- ver CredenciaisInvalidasError.
    """
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id, email, senha_hash, papel, ativo FROM usuarios "
            "WHERE email = ? COLLATE NOCASE",
            (email,),
        ).fetchone()

    if linha is None or not linha["ativo"]:
        raise CredenciaisInvalidasError("email ou senha invalidos.")

    senha_confere = bcrypt.checkpw(
        senha.encode("utf-8"), linha["senha_hash"].encode("utf-8")
    )
    if not senha_confere:
        raise CredenciaisInvalidasError("email ou senha invalidos.")

    return {"id": linha["id"], "email": linha["email"], "papel": linha["papel"]}


def gerar_token_de_login(usuario_id):
    """Cria um token de troca de uso unico. Vive SEGUNDOS_DE_VIDA_DO_TOKEN segundos."""
    inicializar_banco()
    token = secrets.token_urlsafe(32)
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO tokens_login (token, usuario_id, criado_em, usado) "
            "VALUES (?, ?, ?, 0)",
            (token, usuario_id, datetime.now().isoformat(timespec="seconds")),
        )
    return token


def trocar_token_por_sessao(token):
    """Troca um token de uso unico por uma sessao real.

    O token e' marcado usado=1 mesmo quando a troca falha por expiracao --
    uma vez apresentado, nao serve mais, expirado ou nao. So' nao marca
    quando o token simplesmente nao existe (nada pra marcar).
    """
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT usuario_id, criado_em, usado FROM tokens_login WHERE token = ?",
            (token,),
        ).fetchone()

        if linha is None:
            raise TokenInvalidoError("token invalido.")
        if linha["usado"]:
            raise TokenInvalidoError("token ja utilizado.")

        conn.execute("UPDATE tokens_login SET usado = 1 WHERE token = ?", (token,))

        criado_em = datetime.fromisoformat(linha["criado_em"])
        if datetime.now() - criado_em > timedelta(seconds=SEGUNDOS_DE_VIDA_DO_TOKEN):
            raise TokenInvalidoError("token expirado.")

        usuario = conn.execute(
            "SELECT id, email, papel FROM usuarios WHERE id = ?",
            (linha["usuario_id"],),
        ).fetchone()

        sessao = secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO sessoes_login (token, usuario_id, criado_em) VALUES (?, ?, ?)",
            (sessao, usuario["id"], datetime.now().isoformat(timespec="seconds")),
        )

    return {
        "sessao": sessao,
        "usuario": {"id": usuario["id"], "email": usuario["email"], "papel": usuario["papel"]},
    }


def usuario_da_sessao(sessao):
    """Devolve {id, email, papel} da sessao, ou None se invalida."""
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT u.id, u.email, u.papel FROM sessoes_login s "
            "JOIN usuarios u ON u.id = s.usuario_id "
            "WHERE s.token = ?",
            (sessao,),
        ).fetchone()
    return dict(linha) if linha is not None else None


def registrar_tentativa_falha(ip):
    """Grava uma tentativa de login errada, pra contagem do rate limit."""
    inicializar_banco()
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO tentativas_login_falhas (ip, ocorrido_em) VALUES (?, ?)",
            (ip, datetime.now().isoformat(timespec="seconds")),
        )


def excedeu_limite_de_tentativas(ip):
    """True se o IP teve LIMITE_DE_TENTATIVAS+ falhas nos ultimos
    JANELA_DE_TENTATIVAS_MINUTOS minutos."""
    inicializar_banco()
    limite_temporal = (
        datetime.now() - timedelta(minutes=JANELA_DE_TENTATIVAS_MINUTOS)
    ).isoformat(timespec="seconds")
    with get_connection() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS total FROM tentativas_login_falhas "
            "WHERE ip = ? AND ocorrido_em > ?",
            (ip, limite_temporal),
        ).fetchone()["total"]
    return total >= LIMITE_DE_TENTATIVAS
