"""Contas de acesso ao app (fatia 1 do login, 22/09/2026).

4 papeis: admin, coordenacao, professor, aluno. `aluno` nasce sempre
bloqueado (ativo=0) -- a conta existe no schema mas o login e' recusado,
"em breve". Conta nova nasce por convite (gestao/convites.py, 27/09/2026).

Sem validacao de email nesta fatia -- fora de escopo (spec de 22/09).

## Endurecimento de 26/09/2026 (revisao de seguranca)

- Token de troca e token de sessao sao guardados como SHA-256, nunca crus
  (ver _impressao_digital).
- Sessao vence em DIAS_DE_VIDA_DA_SESSAO e so' vale pra conta ativa; ha'
  logout (encerrar_sessao).
- O token de troca e' queimado com UM UPDATE condicional, que e' o que torna
  o "uso unico" verdadeiro com duas requisicoes ao mesmo tempo.
- `autenticar` gasta o mesmo tempo com ou sem conta (sem enumeracao).
- Rate limit por IP E por conta, com a tentativa reservada ANTES do bcrypt.

⚠️ Estas 4 tabelas sao escritas pela API na NUVEM e nunca sincronizam com o
banco do notebook -- ver TABELAS_SO_DA_NUVEM em persistencia/sincronizacao/tabelas.py.
"""

import hashlib
import secrets
from datetime import datetime, timedelta

import bcrypt

from cupcam.persistencia.banco import get_connection, inicializar_banco

PAPEIS_VALIDOS = ("admin", "coordenacao", "professor", "aluno")

# Token de troca (URL) vive so' 60s -- ver spec.
SEGUNDOS_DE_VIDA_DO_TOKEN = 60

# Sessao do app-cupcam vive 7 dias. Conferido NA CONSULTA (usuario_da_sessao
# compara criado_em), sem job de limpeza: sessao vencida simplesmente deixa de
# casar com o WHERE. A linha velha fica no banco ate' o logout, o que e'
# inofensivo -- ela so' guarda o hash, que nao serve pra nada vencido.
DIAS_DE_VIDA_DA_SESSAO = 7

# Rate limit do POST /auth/login, em DUAS frentes:
#
#   - por IP:    5 falhas em 5 minutos. Segura quem martela de uma maquina so'.
#   - por CONTA: 10 falhas em 15 minutos, somando todos os IPs. Segura quem
#                troca de IP (VPN, botnet) pra ter tentativas infinitas contra
#                UM email -- o limite por IP sozinho nao ve isso.
#
# O custo do limite por conta, aceito conscientemente: quem sabe o email de
# alguem consegue travar o login DELE por 15 minutos errando de proposito. E' o
# preco padrao desse tipo de limite; a alternativa (sem limite por conta) e'
# forca bruta ilimitada contra a senha.
JANELA_DE_TENTATIVAS_MINUTOS = 5
LIMITE_DE_TENTATIVAS = 5
JANELA_DE_TENTATIVAS_POR_CONTA_MINUTOS = 15
LIMITE_DE_TENTATIVAS_POR_CONTA = 10

# O bcrypt so' olha os primeiros 72 bytes da senha. A versao 5.x, em vez de
# cortar calada como as antigas, LEVANTA ValueError acima disso. Bytes, nao
# caracteres: "é" ocupa 2 bytes em UTF-8.
LIMITE_DE_BYTES_DA_SENHA = 72

# Minimo de caracteres de uma senha NOVA (convite, nova senha, troca). A rota
# antiga de criacao ja' exigia 6 (Field(min_length=6)); aqui a regra passa a
# morar num lugar so', usada por todos os caminhos que criam senha.
TAMANHO_MINIMO_DA_SENHA = 6
TAMANHO_MINIMO_DO_NOME = 2
TAMANHO_MAXIMO_DO_NOME = 120

# Hash bcrypt de um valor aleatorio descartado, gerado uma vez com o custo
# padrao do bcrypt.gensalt() (12). Serve so' pra `autenticar` GASTAR TEMPO
# quando nao ha' conta pra conferir -- ver o comentario la'.
#
# Constante escrita, e nao bcrypt.hashpw() no import: gerar custa ~250ms, e
# isso seria pago em todo processo que importa este modulo (a API inteira).
# O custo embutido ("$2b$12$") precisa ser o MESMO dos hashes reais, senao o
# tempo volta a diferir; tests/test_gestao_usuarios.py confere.
_HASH_PARA_GASTAR_TEMPO = b"$2b$12$mcSMX9qtoZsN6Yyu9JpneeoS13JhwxdDGov9NwVOnIUyTDwpbOk8S"


class EmailDuplicadoError(ValueError):
    """Email ja cadastrado. Vira 409 na camada web."""


class PapelInvalidoError(ValueError):
    """Papel fora de PAPEIS_VALIDOS. Vira 422 na camada web."""


class SenhaInvalidaError(ValueError):
    """Senha que o bcrypt nao consegue guardar inteira. Vira 422 na camada web."""


class NomeInvalidoError(ValueError):
    """Nome de exibicao vazio, curto ou longo demais. Vira 422 na camada web."""


class SenhaAtualIncorretaError(ValueError):
    """Senha atual errada ao trocar a senha. Vira 400 na camada web.

    400, e nao 401: nas rotas /conta o 401 ja' significa sessao ou chave
    invalida, e o app-cupcam desloga a pessoa quando ve um 401.
    """


class CredenciaisInvalidasError(ValueError):
    """Email, senha ou conta bloqueada. Vira 401 na camada web.

    Mensagem generica de proposito: nunca revela QUAL dos tres motivos foi
    (email inexistente vs senha errada vs ativo=0) -- diferenciar deixaria
    um atacante descobrir quais emails tem conta.
    """


class TokenInvalidoError(ValueError):
    """Token de troca inexistente, ja usado, expirado, ou de conta inativa.
    Vira 401 na camada web."""


class LimiteDeTentativasError(Exception):
    """Muitas falhas recentes do mesmo IP ou contra a mesma conta. Vira 429."""


def _impressao_digital(token):
    """SHA-256 (hex) do token -- e' ISTO que vai pro banco, nunca o token.

    POR QUE: quem tem o valor do token de sessao ESTA logado. Guardado cru, um
    backup do banco, um print do painel do Turso ou um SELECT de depuracao
    viraria login de qualquer pessoa. Guardando so' o hash, o banco sabe
    reconhecer o token quando ele chega, mas nao consegue produzi-lo.

    SHA-256 simples, e nao bcrypt como a senha: o token ja' nasce com 256 bits
    aleatorios (secrets.token_urlsafe(32)), entao nao ha' dicionario pra
    testar -- a lentidao do bcrypt so' protege segredo FRACO, como senha
    escolhida por gente. Aqui ela so' deixaria cada requisicao mais lenta.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _agora_iso(menos=None):
    """Agora (ou agora - `menos`) no formato ISO que as colunas *_em usam.

    As comparacoes de validade sao feitas em SQL, entre TEXTOS ISO. Isso so'
    funciona porque os dois lados usam o mesmo formato (segundos, sem fuso):
    ai' a ordem alfabetica e' a ordem cronologica.
    """
    momento = datetime.now() - (menos or timedelta(0))
    return momento.isoformat(timespec="seconds")


def _normalizar_email(email):
    """Minusculo e sem espacos nas pontas -- a chave do limite por conta.

    Sem isto, "Prof@Escola.com" e "prof@escola.com " seriam contas diferentes
    pro contador, e cada variacao de caixa ganharia 10 tentativas novas.
    """
    return (email or "").strip().lower()


def validar_senha_nova(senha):
    """Recusa senha curta (< 6 caracteres) ou longa demais pro bcrypt (> 72 bytes)."""
    if len(senha) < TAMANHO_MINIMO_DA_SENHA:
        raise SenhaInvalidaError(
            f"a senha precisa de pelo menos {TAMANHO_MINIMO_DA_SENHA} caracteres."
        )
    if len(senha.encode("utf-8")) > LIMITE_DE_BYTES_DA_SENHA:
        raise SenhaInvalidaError(
            f"senha longa demais: o limite e' {LIMITE_DE_BYTES_DA_SENHA} bytes "
            "(letras com acento contam 2)."
        )


def validar_nome(nome):
    """Devolve o nome sem espacos nas pontas, ou recusa (2 a 120 caracteres)."""
    limpo = (nome or "").strip()
    if not TAMANHO_MINIMO_DO_NOME <= len(limpo) <= TAMANHO_MAXIMO_DO_NOME:
        raise NomeInvalidoError(
            f"o nome precisa ter de {TAMANHO_MINIMO_DO_NOME} a "
            f"{TAMANHO_MAXIMO_DO_NOME} caracteres."
        )
    return limpo


def hash_da_senha(senha):
    """bcrypt com o custo padrao (12). Quem chama ja' validou o tamanho."""
    return bcrypt.hashpw(senha.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def criar_usuario(email, senha, papel):
    """Cria uma conta e devolve o id. `aluno` nasce sempre bloqueado."""
    inicializar_banco()
    if papel not in PAPEIS_VALIDOS:
        raise PapelInvalidoError(f"papel invalido: {papel}")

    senha_bytes = senha.encode("utf-8")
    if len(senha_bytes) > LIMITE_DE_BYTES_DA_SENHA:
        # Recusar, e nao cortar: cortada, a conta aceitaria QUALQUER senha que
        # comecasse com os mesmos 72 bytes, e a pessoa nem saberia.
        raise SenhaInvalidaError(
            f"senha longa demais: o limite e' {LIMITE_DE_BYTES_DA_SENHA} bytes "
            "(letras com acento contam 2)."
        )

    senha_hash = hash_da_senha(senha)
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
            (email, senha_hash, papel, ativo, _agora_iso()),
        )
        return cursor.lastrowid


def autenticar(email, senha):
    """Confere email+senha. Devolve {id, email, papel} ou recusa.

    Mesma mensagem para email inexistente, senha errada e conta bloqueada
    -- ver CredenciaisInvalidasError.

    MESMO TEMPO, TAMBEM: a mensagem igual nao basta se o relogio denuncia.
    Sem conta pra conferir, a resposta saia em ~0ms; com conta, o bcrypt leva
    ~250ms. Cronometrando o 401, dava pra listar quais emails tem conta. Por
    isso o caminho "sem conta" (e o de conta bloqueada) roda um checkpw contra
    _HASH_PARA_GASTAR_TEMPO e joga o resultado fora.
    """
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id, email, senha_hash, papel, ativo FROM usuarios "
            "WHERE email = ? COLLATE NOCASE",
            (email,),
        ).fetchone()

    senha_bytes = senha.encode("utf-8")
    senha_cabe_no_bcrypt = len(senha_bytes) <= LIMITE_DE_BYTES_DA_SENHA
    conta_utilizavel = linha is not None and linha["ativo"]

    if not (conta_utilizavel and senha_cabe_no_bcrypt):
        # [:72] porque o bcrypt 5.x levanta com mais que isso -- e aqui o que
        # importa e' so' gastar o tempo, nao o resultado.
        bcrypt.checkpw(senha_bytes[:LIMITE_DE_BYTES_DA_SENHA], _HASH_PARA_GASTAR_TEMPO)
        # Senha acima de 72 bytes vira "credencial invalida", e nao erro 500:
        # antes o ValueError do bcrypt so' estourava pra email EXISTENTE, e o
        # 500-vs-401 era outra forma de descobrir quem tem conta.
        raise CredenciaisInvalidasError("email ou senha invalidos.")

    senha_confere = bcrypt.checkpw(senha_bytes, linha["senha_hash"].encode("utf-8"))
    if not senha_confere:
        raise CredenciaisInvalidasError("email ou senha invalidos.")

    return {"id": linha["id"], "email": linha["email"], "papel": linha["papel"]}


def gerar_token_de_login(usuario_id):
    """Cria um token de troca de uso unico. Vive SEGUNDOS_DE_VIDA_DO_TOKEN segundos.

    Devolve o token CRU (vai pra URL do redirect); o banco guarda so' o hash.
    """
    inicializar_banco()
    token = secrets.token_urlsafe(32)
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO tokens_login (token, usuario_id, criado_em, usado) "
            "VALUES (?, ?, ?, 0)",
            (_impressao_digital(token), usuario_id, _agora_iso()),
        )
    return token


def trocar_token_por_sessao(token):
    """Troca um token de uso unico por uma sessao real.

    O token e' queimado (usado=1) sempre que existe -- tambem quando a troca
    falha por expiracao ou por conta inativa. Uma vez apresentado, nao serve
    mais. So' nao ha' o que marcar quando o token nao existe.

    ## Por que um UPDATE condicional, e nao SELECT e depois UPDATE

    A versao anterior lia `usado`, conferia em Python e so' entao marcava.
    Duas requisicoes com o mesmo token, ao mesmo tempo, podiam ler usado=0
    AS DUAS antes de qualquer uma marcar -- e sair com duas sessoes. Aqui a
    conferencia e a marcacao sao o MESMO comando:

        UPDATE ... SET usado = 1 WHERE token = ? AND usado = 0 AND criado_em >= ?

    O banco executa um UPDATE de cada vez, entao so' um deles encontra
    usado=0; o outro volta com rowcount 0. De brinde, o `criado_em >= ?`
    resolve a expiracao na mesma consulta.

    ## Por que o raise fica FORA do `with`

    `with get_connection()` faz ROLLBACK quando o bloco levanta. Com o
    `raise` la' dentro (como era antes), a queima do token expirado era
    desfeita -- o contrario do que esta docstring promete. Agora o bloco so'
    anota o motivo da recusa, termina normalmente (commit) e o erro sobe
    depois.
    """
    inicializar_banco()
    impressao = _impressao_digital(token)
    limite = _agora_iso(menos=timedelta(seconds=SEGUNDOS_DE_VIDA_DO_TOKEN))

    recusa = None
    usuario = None
    sessao = None
    with get_connection() as conn:
        queimado_agora = conn.execute(
            "UPDATE tokens_login SET usado = 1 "
            "WHERE token = ? AND usado = 0 AND criado_em >= ?",
            (impressao, limite),
        ).rowcount == 1

        if not queimado_agora:
            # Nao queimou: ou nao existe, ou ja' foi usado, ou venceu. So' o
            # vencido ainda esta com usado=0 -- queima agora pra ele nao ficar
            # la' "disponivel" (ele nunca mais passaria no filtro de tempo, mas
            # a promessa e' "apresentado uma vez, morto").
            conn.execute(
                "UPDATE tokens_login SET usado = 1 WHERE token = ?", (impressao,)
            )
            recusa = "token invalido, ja utilizado ou expirado."
        else:
            linha = conn.execute(
                "SELECT u.id, u.email, u.papel, u.nome, u.ativo FROM tokens_login t "
                "JOIN usuarios u ON u.id = t.usuario_id "
                "WHERE t.token = ?",
                (impressao,),
            ).fetchone()
            # Conta desativada entre o login e a troca (sao ate' 60s): nao
            # ganha sessao. O token ja' ficou queimado pelo UPDATE acima.
            if linha is None or not linha["ativo"]:
                recusa = "token invalido, ja utilizado ou expirado."
            else:
                usuario = {
                    "id": linha["id"],
                    "email": linha["email"],
                    "papel": linha["papel"],
                    "nome": linha["nome"],
                }
                sessao = secrets.token_urlsafe(32)
                conn.execute(
                    "INSERT INTO sessoes_login (token, usuario_id, criado_em) "
                    "VALUES (?, ?, ?)",
                    (_impressao_digital(sessao), usuario["id"], _agora_iso()),
                )

    if recusa is not None:
        # Mensagem unica pros tres casos: quem apresenta um token nao precisa
        # saber se ele existiu.
        raise TokenInvalidoError(recusa)

    return {"sessao": sessao, "usuario": usuario}


def usuario_da_sessao(sessao):
    """Devolve {id, email, papel, nome} da sessao, ou None.

    None quando a sessao nao existe, venceu (DIAS_DE_VIDA_DA_SESSAO) ou e' de
    uma conta desativada -- desativar a conta derruba as sessoes dela na hora,
    sem precisar apagar nada.
    """
    if not sessao:
        return None
    inicializar_banco()
    limite = _agora_iso(menos=timedelta(days=DIAS_DE_VIDA_DA_SESSAO))
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT u.id, u.email, u.papel, u.nome FROM sessoes_login s "
            "JOIN usuarios u ON u.id = s.usuario_id "
            "WHERE s.token = ? AND s.criado_em >= ? AND u.ativo = 1",
            (_impressao_digital(sessao), limite),
        ).fetchone()
    return dict(linha) if linha is not None else None


def encerrar_sessao(sessao):
    """Logout: apaga a sessao. Idempotente -- sessao inexistente nao e' erro.

    Idempotente de proposito: "sair" duas vezes (clique duplo, aba antiga)
    tem que dar o mesmo resultado que uma, e quem chama nao ganha nada sabendo
    se a sessao existia.
    """
    if not sessao:
        return
    inicializar_banco()
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM sessoes_login WHERE token = ?", (_impressao_digital(sessao),)
        )


def reservar_tentativa_de_login(ip, email=None):
    """Reserva uma tentativa de login ANTES de conferir a senha. Devolve o id.

    Levanta LimiteDeTentativasError se o IP ou a conta ja' estourou o limite.
    Quem chama deve chamar liberar_tentativa_de_login(id) se o login der
    certo; se der errado, a reserva fica e vira o registro da falha.

    ## Por que reservar ANTES, e nao contar e so' registrar a falha depois

    Contar -> bcrypt (~250ms) -> registrar deixa uma janela de 250ms em que as
    falhas ainda nao existem no banco. Uma rajada de 50 requisicoes paralelas
    passava INTEIRA pela contagem (todas viam zero) e testava 50 senhas. Com a
    reserva gravada primeiro, cada requisicao ja' enxerga as outras.

    A contagem ignora a propria reserva (`id <> ?`), entao o limite continua
    sendo "N falhas anteriores". Numa rajada, as reservas se contam entre si e
    o excesso e' barrado -- errar pro lado de barrar demais e' o lado certo.

    Tentativa barrada NAO fica registrada: senao quem insiste depois do 429
    empurraria o proprio desbloqueio pra frente pra sempre, e a pessoa de
    verdade (que erra, espera e tenta de novo) nunca sairia do bloqueio.

    Limpeza: toda reserva apaga as linhas mais velhas que a maior janela.
    Nenhuma consulta olha pra tras alem dela, entao sao so' lixo.

    `email=None` (rotas de link: convite e nova senha, onde nao ha' conta
    alvo antes de ler o token) conta SO' por IP. Passar "" em vez de None
    juntaria todos os IPs do mundo num mesmo "email vazio" e travaria a
    escola inteira com 10 falhas de qualquer pessoa.
    """
    inicializar_banco()
    email_normalizado = _normalizar_email(email) if email is not None else None
    agora = _agora_iso()
    limite_ip = _agora_iso(menos=timedelta(minutes=JANELA_DE_TENTATIVAS_MINUTOS))
    limite_conta = _agora_iso(
        menos=timedelta(minutes=JANELA_DE_TENTATIVAS_POR_CONTA_MINUTOS)
    )
    maior_janela = max(JANELA_DE_TENTATIVAS_MINUTOS, JANELA_DE_TENTATIVAS_POR_CONTA_MINUTOS)
    limite_limpeza = _agora_iso(menos=timedelta(minutes=maior_janela))

    with get_connection() as conn:
        # O INSERT vem PRIMEIRO no bloco: no SQLite local, o primeiro comando
        # de escrita pega a trava de escrita do arquivo, e as outras
        # requisicoes esperam na fila ate' este bloco terminar. Assim cada
        # uma conta com as reservas anteriores ja' gravadas.
        tentativa_id = conn.execute(
            "INSERT INTO tentativas_login_falhas (ip, email, ocorrido_em) VALUES (?, ?, ?)",
            (ip, email_normalizado, agora),
        ).lastrowid
        conn.execute(
            "DELETE FROM tentativas_login_falhas WHERE ocorrido_em < ?", (limite_limpeza,)
        )
        falhas_do_ip = conn.execute(
            "SELECT COUNT(*) AS total FROM tentativas_login_falhas "
            "WHERE ip = ? AND ocorrido_em >= ? AND id <> ?",
            (ip, limite_ip, tentativa_id),
        ).fetchone()["total"]
        falhas_da_conta = 0
        if email_normalizado is not None:
            falhas_da_conta = conn.execute(
                "SELECT COUNT(*) AS total FROM tentativas_login_falhas "
                "WHERE email = ? AND ocorrido_em >= ? AND id <> ?",
                (email_normalizado, limite_conta, tentativa_id),
            ).fetchone()["total"]

        barrada = (
            falhas_do_ip >= LIMITE_DE_TENTATIVAS
            or falhas_da_conta >= LIMITE_DE_TENTATIVAS_POR_CONTA
        )
        if barrada:
            conn.execute(
                "DELETE FROM tentativas_login_falhas WHERE id = ?", (tentativa_id,)
            )

    # Fora do `with` pelo mesmo motivo de trocar_token_por_sessao: levantar
    # la' dentro faria rollback -- aqui inofensivo, mas desfaria tambem a
    # limpeza das linhas velhas.
    if barrada:
        raise LimiteDeTentativasError("muitas tentativas. aguarde alguns minutos.")
    return tentativa_id


def liberar_tentativa_de_login(tentativa_id):
    """Apaga a reserva de um login que deu certo -- sucesso nao conta como falha."""
    inicializar_banco()
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM tentativas_login_falhas WHERE id = ?", (tentativa_id,)
        )


def dados_da_conta(usuario_id):
    """{id, nome, email, papel, ativo, criado_em} ou None. Nunca o hash."""
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id, nome, email, papel, ativo, criado_em FROM usuarios WHERE id = ?",
            (usuario_id,),
        ).fetchone()
    if linha is None:
        return None
    dados = dict(linha)
    dados["ativo"] = bool(dados["ativo"])
    return dados


def alterar_nome(usuario_id, nome):
    """Troca o nome de exibicao. Devolve o nome como ficou gravado."""
    limpo = validar_nome(nome)
    inicializar_banco()
    with get_connection() as conn:
        conn.execute("UPDATE usuarios SET nome = ? WHERE id = ?", (limpo, usuario_id))
    return limpo


def encerrar_todas_as_sessoes(usuario_id, exceto_sessao=None):
    """Apaga as sessoes da conta; `exceto_sessao` (cru) sobrevive, se vier."""
    inicializar_banco()
    with get_connection() as conn:
        if exceto_sessao:
            conn.execute(
                "DELETE FROM sessoes_login WHERE usuario_id = ? AND token <> ?",
                (usuario_id, _impressao_digital(exceto_sessao)),
            )
        else:
            conn.execute("DELETE FROM sessoes_login WHERE usuario_id = ?", (usuario_id,))


def trocar_senha(usuario_id, senha_atual, senha_nova, sessao_mantida):
    """Troca a senha conferindo a atual; derruba as OUTRAS sessoes da conta.

    Mantem a sessao de quem trocou: sair do aparelho em que a pessoa acabou
    de provar que sabe a senha so' a obrigaria a logar de novo por nada. As
    outras caem porque trocar a senha costuma ser reacao a "alguem pode ter
    visto a minha".
    """
    validar_senha_nova(senha_nova)
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT senha_hash FROM usuarios WHERE id = ? AND ativo = 1", (usuario_id,)
        ).fetchone()

    atual_bytes = senha_atual.encode("utf-8")
    confere = (
        linha is not None
        and len(atual_bytes) <= LIMITE_DE_BYTES_DA_SENHA
        and bcrypt.checkpw(atual_bytes, linha["senha_hash"].encode("utf-8"))
    )
    if not confere:
        raise SenhaAtualIncorretaError("senha atual incorreta.")

    with get_connection() as conn:
        conn.execute(
            "UPDATE usuarios SET senha_hash = ? WHERE id = ?",
            (hash_da_senha(senha_nova), usuario_id),
        )
    encerrar_todas_as_sessoes(usuario_id, exceto_sessao=sessao_mantida)


def definir_ativo(usuario_id, ativo):
    """Ativa ou desativa a conta. Desativar tambem apaga as sessoes dela.

    usuario_da_sessao ja' ignora conta inativa; apagar as sessoes e' o cinto
    de seguranca: se um dia alguem reativar, ninguem volta "logado sozinho"
    com uma sessao de antes da desativacao.
    """
    inicializar_banco()
    with get_connection() as conn:
        conn.execute(
            "UPDATE usuarios SET ativo = ? WHERE id = ?", (1 if ativo else 0, usuario_id)
        )
    if not ativo:
        encerrar_todas_as_sessoes(usuario_id)


def listar_pessoas():
    """Todas as contas (sem `aluno`), pra aba Equipe. Nunca o hash da senha."""
    inicializar_banco()
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT id, nome, email, papel, ativo, criado_em FROM usuarios "
            "WHERE papel <> 'aluno' ORDER BY ativo DESC, lower(nome), lower(email)"
        ).fetchall()
    pessoas = [dict(linha) for linha in linhas]
    for pessoa in pessoas:
        pessoa["ativo"] = bool(pessoa["ativo"])
    return pessoas


def contar_admins_ativos():
    """Quantos admins ativos existem: o ultimo nao pode ser desativado."""
    inicializar_banco()
    with get_connection() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS total FROM usuarios WHERE papel = 'admin' AND ativo = 1"
        ).fetchone()["total"]
