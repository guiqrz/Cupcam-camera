"""API HTTP pro site (Vercel) consumir o CUPCAM — Fase 7, opcao 2.

O site roda na Vercel (maquina remota) e nao alcanca o cupcam.db local; esta API
e' a ponte: sobe no mesmo notebook que processa a camera e expoe o banco pela
rede (no dia da apresentacao, via tunel cloudflared). Ela e' uma CASCA FINA —
nenhuma logica de banco aqui: cada rota chama um montador de
cupcam/persistencia/consultas.py (leitura) ou uma funcao de banco.py (escrita) e
devolve o resultado, que ja vem pronto pra JSON.

Desenho "rota gorda" (decidido em 17/07/2026): uma rota por tela do site, que
devolve TUDO que a tela precisa numa requisicao so' — menos idas a rede pelo
tunel, menos trabalho pro time do site.

Seguranca: o tunel deixa a API publica na internet, e ela serve nome + RA de
alunos (dado pessoal). Toda rota exige o header X-API-Key igual a
config.API_KEY (definir CUPCAM_API_KEY no ambiente no dia — ver config.py).

Rodar localmente:  py -m uvicorn cupcam.web.api:app --port 8000
"""

import base64
import binascii
import contextlib
import datetime
import functools
import logging
import os
import ipaddress
import re
import secrets
import sqlite3

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator
from starlette.formparsers import MultiPartParser

from cupcam import modos
from cupcam.audio.comando_audio import escrever_comando_audio, ler_comando_audio
from cupcam.audio.gravacao import apagar_wavs_da_sessao, listar_wavs_da_sessao
from cupcam import config
from cupcam.config import API_KEY, AUDIO_DIR, COMANDO_AUDIO_PATH
from cupcam.exportacao import gerar_pdf, gerar_pdf_slides, gerar_pptx
from cupcam.exportacao import lista_exercicios as exportacao_lista
from cupcam.exportacao import plano_de_aula as exportacao_plano
from cupcam.exportacao import roteiro_de_aula as exportacao_roteiro
from cupcam.ia import roteiro as ia_roteiro
from cupcam.planejamento import agenda as agenda_do_plano
from cupcam.planejamento import roteiros as roteiros_de_aula
from cupcam.planejamento import planos as planos_de_aula
from cupcam.questoes import repositorio as questoes_repositorio
from cupcam.ia import anexos_pendentes
from cupcam.ia import ferramentas as ferramentas_ia
from cupcam.ia import chat as chat_ia
from cupcam.ia import continuidade as ia_continuidade
from cupcam.ia import conversas as ia_conversas
from cupcam.ia import relatorios_periodo
from cupcam.ia import resumo_do_aluno
from cupcam.ia import lousa as lousa_ia
from cupcam.ia import modelos as ia_modelos
from cupcam.ia import preferencias as ia_preferencias
from cupcam.ia import registro_aula
from cupcam.questoes import listas as listas_exercicios
from cupcam.gestao import aulas as gestao_aulas
from cupcam.gestao import fichas
from cupcam.gestao import agenda as gestao_agenda
from cupcam.gestao import semana as gestao_semana
from cupcam.gestao import lembretes as gestao_lembretes
from cupcam.gestao import materias as gestao_materias
from cupcam.gestao import planos as gestao_planos
from cupcam.gestao import turmas as gestao_turmas
from cupcam.gestao import convites as gestao_convites
from cupcam.gestao import equipe as gestao_equipe
from cupcam.gestao import usuarios as gestao_usuarios
from cupcam.gestao.alunos import (
    HistoricoExistente,
    cadastrar_aluno_por_id,
    deletar_aluno,
    editar_aluno,
    gerar_embedding_de_bytes,
    gerar_thumbnail_de_bytes,
    mudar_turma_por_id,
)
from cupcam.gestao import agenda_coordenacao
from cupcam.gestao.aulas import ConflitoDeHorario, ProfessorInvalido
from cupcam.gestao.materias import MateriaEmUso
from cupcam.gestao.turmas import TurmaComAlunos, TurmaComHistorico
from cupcam.analytics import tempo_aula
from cupcam.persistencia import banco, consultas
from cupcam.persistencia.banco import ESTADO_TRANSCREVENDO
from cupcam.web import camera_control, comando_lousa, comando_modo
from cupcam.web.camera_control import CameraJaRodando
from cupcam.gestao import escopo as escopo_da_conta
from cupcam.gestao.escopo import Escopo
from cupcam.web.permissoes import (
    exigir_aluno_visivel,
    exigir_do_criador,
    exigir_aula_editavel,
    exigir_aula_visivel,
    exigir_sessao_visivel,
    exigir_transcricao_visivel,
    exigir_turma_visivel,
    lado_coordenacao,
    lado_professor,
    membro_da_equipe,
    qualquer_papel,
    so_admin,
    usuario_da_requisicao,
)

# Limite de tamanho da foto enviada por upload — protege memoria/tempo de resposta
# contra arquivos absurdamente grandes (a foto nunca toca o disco, so' fica em RAM).
TAMANHO_MAXIMO_FOTO_BYTES = 8 * 1024 * 1024  # 8 MB

# Anexo do Cup AI: PDF/imagem que o professor manda pro assistente. Maior que a
# foto de aluno porque prova digitalizada passa facil de 8 MB. O teto real aqui
# nao e' o Gemini (aceita 50 MB) e sim a RAM de 7,7 GB desta maquina, com YOLO e
# insightface ja carregados.
TAMANHO_MAXIMO_ANEXO_BYTES = 20 * 1024 * 1024  # 20 MB

# Anexo da AULA (material didatico que o professor pendura na agenda: slide, PDF
# de exercicio, foto do livro). Teto proprio, menor que o do Cup AI: aqui o
# arquivo vai pra DENTRO do SQLite como BLOB, e banco inchado de anexo pesa em
# toda leitura do arquivo, nao so' na requisicao que subiu o anexo.
TAMANHO_MAXIMO_ANEXO_AULA_BYTES = 10 * 1024 * 1024  # 10 MB

# Limite de tamanho do CORPO INTEIRO da requisicao (foto ou anexo + resto do
# envelope multipart: boundaries, headers de cada campo, campos de texto).
# Usado pelo LimitadorDeCorpo (middleware ASGI abaixo) pra cortar requisicoes
# grandes ANTES do parser multipart ver um unico byte do corpo. O MAIOR dos
# uploads possiveis manda aqui — o max() sobre a lista e' de proposito: quem
# adicionar um upload novo com teto proprio so' precisa incluir a constante
# aqui, e o middleware acompanha sozinho.
LIMITE_CORPO_REQUISICAO_BYTES = (
    max(
        TAMANHO_MAXIMO_FOTO_BYTES,
        TAMANHO_MAXIMO_ANEXO_BYTES,
        TAMANHO_MAXIMO_ANEXO_AULA_BYTES,
    )
    + 1024 * 1024
)  # maior upload aceito + folga do envelope multipart

# O parser multipart do Starlette derrama uploads acima do spool_max_size num
# arquivo temporario REAL em disco (SpooledTemporaryFile) DURANTE o parse —
# antes do nosso codigo (e ate' antes do LimitadorDeCorpo poder validar o
# tamanho pela contagem real de bytes) rodar. Isso violaria a regra inegociavel
# do projeto: nenhuma imagem toca o disco. Cinto e suspensório: o
# LimitadorDeCorpo ja' garante que o parser nunca recebe bytes alem do limite
# do corpo, e mesmo assim o spool fica com folga extra acima desse limite —
# ele nunca rolaria pro disco mesmo se o middleware falhasse.
# Muta atributo de CLASSE do Starlette (efeito colateral global, nao so' desta
# instancia de app): se essa linha for removida ou o valor reduzido, quem
# pega a regressao e' o teste-guardiao de rollover em tests/test_api.py
# (test_cadastrar_aluno_nunca_grava_arquivo_em_disco) — ele falha assim que
# o SpooledTemporaryFile volta a rolar pro disco.
MultiPartParser.spool_max_size = LIMITE_CORPO_REQUISICAO_BYTES + 1024 * 1024

CONTENT_TYPES_FOTO_PERMITIDOS = {"image/jpeg", "image/png"}

# Rosto calculado no notebook e enviado pronto (campos `embedding` e `thumb` de
# POST/PUT /admin/alunos). Os limites saem do que _embedding_da_imagem e
# gerar_thumbnail_de_bytes produzem: 512 floats de 4 bytes (buffalo_l) e um JPEG
# de no maximo 128px, que na pratica fica em ~2-3 KB — 64 KB e' folga, nao meta.
TAMANHO_EMBEDDING_BYTES = 512 * 4
TAMANHO_MAXIMO_THUMB_BYTES = 64 * 1024
_ASSINATURA_JPEG = b"\xff\xd8\xff"

# Teto do nome de arquivo que vai pro header Content-Disposition. Nao e' sobre
# seguranca (a sanitizacao cuida disso) — e' pra nome de arquivo nao ficar
# absurdamente longo se o professor colar um titulo gigante ou anexar um arquivo
# de nome quilometrico. Usado pela exportacao do Cup AI e pelo anexo da aula.
TAMANHO_MAXIMO_NOME_ARQUIVO_CARACTERES = 60

# So' o que e' seguro num nome de arquivo e num header. O resto vira hifen.
# O ponto ENTRA na lista (ao contrario de _CARACTERES_DO_NOME la' embaixo, usado
# na exportacao) porque aqui o nome ja' vem com a extensao do professor
# ("ciclo-agua.pdf") — tirar o ponto entregaria um arquivo que o Windows nao
# sabe abrir. O que a barra e o ".." fariam de mal e' tratado em _nome_do_anexo.
_CARACTERES_DO_NOME_DE_ANEXO = re.compile(r"[^A-Za-z0-9 ._-]+")

NOME_PADRAO_DO_ANEXO = "anexo"


def _nome_do_anexo(nome):
    """Nome de arquivo seguro pro header Content-Disposition do anexo da aula.

    O nome vem do upload, ou seja, do cliente. Duas coisas precisam morrer aqui:

    1. Aspas e CR/LF, que quebram o header — header injection e' bug de
       seguranca real, mesmo motivo de _nome_do_arquivo na exportacao.
    2. Barra, contrabarra e ".." — o nome NAO monta caminho nenhum neste projeto
       (o anexo vive como BLOB no SQLite, nunca toca o disco), mas ele viaja pro
       navegador e vira nome do arquivo baixado. "../../algo" no header e'
       exatamente o que um cliente descuidado escreveria em disco.

    Nome que sobra vazio depois da limpeza vira NOME_PADRAO_DO_ANEXO: baixar um
    arquivo sem nome e' pior que baixar um chamado "anexo".
    """
    limpo = _CARACTERES_DO_NOME_DE_ANEXO.sub("-", nome or "")
    # Depois da substituicao nao sobra barra, mas sobra ".." — e ele nao pode
    # abrir o nome, senao o navegador sobe um nivel ao salvar.
    limpo = limpo.replace("..", "-").strip(" .-")
    return limpo[:TAMANHO_MAXIMO_NOME_ARQUIVO_CARACTERES] or NOME_PADRAO_DO_ANEXO


class _CorpoGrandeDemais(Exception):
    """Sinal interno do LimitadorDeCorpo — nunca vaza pra fora do middleware."""


class LimitadorDeCorpo:
    """Barra requisicoes com corpo maior que o limite ANTES de qualquer parse.

    O parser multipart do Starlette derrama uploads acima de spool_max_size num
    arquivo temporario em disco DURANTE o parse — antes da rota rodar. Checar o
    tamanho so' dentro da rota chegaria tarde: a foto ja teria tocado o disco.
    Este middleware corta em duas camadas: (1) Content-Length declarado acima do
    limite vira 413 imediato, sem ler o corpo; (2) mesmo sem Content-Length
    honesto (cliente malicioso/chunked), conta os bytes recebidos e aborta assim
    que o total passa do limite — o parser nunca ve bytes suficientes pra rolar
    pro disco.

    Middleware ASGI puro (nao BaseHTTPMiddleware): BaseHTTPMiddleware buferiza
    o corpo inteiro em memoria pra repassar adiante, o que reintroduziria o
    mesmo tipo de risco que este middleware existe pra evitar. Aqui o corpo
    passa direto pelo app, so' contado no caminho.
    """

    def __init__(self, app, limite):
        self.app = app
        self.limite = limite

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Camada 1: Content-Length declarado ja estoura o limite.
        for nome, valor in scope["headers"]:
            if nome == b"content-length":
                try:
                    if int(valor) > self.limite:
                        await self._responder_413(send)
                        return
                except ValueError:
                    pass  # header invalido: cai na contagem real da camada 2

        # Camada 2: contagem real dos bytes conforme chegam.
        recebidos = 0

        async def receber_limitado():
            nonlocal recebidos
            mensagem = await receive()
            if mensagem["type"] == "http.request":
                recebidos += len(mensagem.get("body", b""))
                if recebidos > self.limite:
                    raise _CorpoGrandeDemais()
            return mensagem

        # Marca se a resposta ja comecou a ser enviada — se a excecao estourar
        # depois disso (a rota ja mandou http.response.start), reenviar outro
        # http.response.start duplicaria o inicio da resposta ASGI. Nesse caso
        # so' propagamos a excecao em vez de tentar responder de novo.
        resposta_iniciada = False

        async def enviar_rastreado(mensagem):
            nonlocal resposta_iniciada
            if mensagem["type"] == "http.response.start":
                resposta_iniciada = True
            await send(mensagem)

        try:
            await self.app(scope, receber_limitado, enviar_rastreado)
        except _CorpoGrandeDemais:
            if resposta_iniciada:
                raise
            await self._responder_413(send)

    async def _responder_413(self, send):
        corpo = b'{"detail":"corpo da requisicao acima do limite permitido"}'
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(corpo)).encode())]})
        await send({"type": "http.response.body", "body": corpo})


# Prefixo das rotas que a chave da camera alcanca. Regra por CAMINHO, e nao uma
# lista de rotas marcadas a mao: uma rota de camera criada amanha entra no escopo
# certo sozinha, enquanto uma lista esquecida deixaria a porta do banco aberta em
# silencio — e o erro so' apareceria num vazamento.
PREFIXO_ROTAS_DE_CAMERA = "/camera/"

# Mesmo logger do resto do projeto ("cupcam"), pra cair no arquivo que o
# main.py ja' configura com RotatingFileHandler. Sem isto a API era o unico
# modulo sem registro nenhum: nem uma linha em 61 rotas.
logger = logging.getLogger("cupcam")


def exigir_chave(request: Request, x_api_key: str = Header(default="")):
    """Barra qualquer requisicao sem a chave secreta (dado pessoal na resposta).

    O FastAPI mapeia o parametro x_api_key pro header X-API-Key sozinho.

    DUAS CHAVES COM ALCANCES DIFERENTES (20/08/2026):

      API_KEY         a chave da nuvem. Abre TODAS as rotas.
      CAMERA_API_KEY  a chave do notebook. Abre SO' as rotas /camera/*.

    O alcance menor e' o ponto da separacao, nao um detalhe. A instancia do
    notebook fica exposta por um tunel publico que sobe e desce todo dia de
    aula, numa maquina de uso pessoal; ela existe apenas pra ligar e desligar a
    captura. Se a chave dela abrisse o resto, um vazamento no tunel entregaria
    nome e RA de todo aluno da escola — e as duas chaves teriam virado
    burocracia, protegendo so' o Render.

    Uma requisicao com a chave da camera em /turmas leva 401, igual a quem nao
    mandou chave nenhuma.

    secrets.compare_digest em vez de != : comparacao constant-time, evita
    vazar por timing quantos caracteres do inicio da chave estao corretos.
    Header ausente vira "" (default do Header acima), entao x_api_key nunca
    e' None aqui — compare_digest exige os dois lados str (ou os dois bytes).

    O laco percorre TODAS as chaves mesmo depois de acertar uma (`ou` acumulado
    em vez de `return` no primeiro acerto): sair cedo faria o tempo de resposta
    revelar QUAL das duas chaves casou, que e' exatamente o vazamento por timing
    que o compare_digest existe pra evitar.
    """
    # API_KEY vem do atributo deste modulo (monkeypatch dos testes); a segunda
    # chave vem de config, que nenhum teste precisa trocar.
    aceitas = [API_KEY]
    # A chave da camera so' entra na lista quando a rota pedida e' de camera.
    # Fora dai ela nem e' comparada, entao vale exatamente como uma chave errada.
    if (
        request.url.path.startswith(PREFIXO_ROTAS_DE_CAMERA)
        and config.ha_chave_de_camera()
    ):
        aceitas.append(config.CAMERA_API_KEY)

    valida = False
    for chave in aceitas:
        valida = secrets.compare_digest(x_api_key, chave) or valida
    if not valida:
        # Registra a TENTATIVA, nunca a CHAVE TENTADA (OWASP A09:2025).
        #
        # Sem esta linha, forca bruta contra a chave era invisivel: 61 rotas
        # devolvendo 401 sem deixar rastro em lugar nenhum. Como a API fica
        # exposta por tunel publico em dia de aula, "invisivel" e' o cenario
        # ruim de verdade.
        #
        # O QUE NAO PODE ENTRAR AQUI: o valor de x_api_key, nem truncado, nem
        # com hash. Log vai pra arquivo e pro painel do Render — imprimir a
        # chave tentada transforma o registro de seguranca em vazamento, e uma
        # chave quase correta entregaria de bandeja quanto falta pra acertar.
        #
        # So' o caminho e o metodo: bastam pra ver padrao de varredura sem
        # identificar quem tentou.
        logger.warning(
            "[seguranca] 401 em %s %s: chave ausente ou invalida",
            request.method,
            request.url.path,
        )
        raise HTTPException(status_code=401, detail="chave de API ausente ou invalida")


@contextlib.asynccontextmanager
async def ciclo_de_vida(_app: FastAPI):
    """Recusa subir numa configuracao que daria sucesso silencioso.

    Sao duas guardas, ambas so' quando a API vai ser exposta pelo tunel:

    1. chave de producao — subir com a chave publicada no repositorio serviria
       nome e RA de alunos pra quem achasse a URL;
    2. destino na nuvem — sem CUPCAM_TURSO_URL a aula fica so' no arquivo local
       e nunca aparece no site (21/08/2026: foi o que aconteceu com a sessao 59).

    Na subida, e nao no import: o erro aparece no terminal de quem sobe a API,
    no momento em que ele sobe. O import do modulo continua livre pro teste e
    pra qualquer ferramenta que so' queira ler as rotas.

    `lifespan` e nao `@app.on_event("startup")`: o segundo esta deprecado no
    FastAPI 0.139 e emite DeprecationWarning.
    """
    config.exigir_chave_de_producao()
    config.exigir_destino_na_nuvem()
    yield


app = FastAPI(
    title="CUPCAM API",
    description="Leitura dos dados do CUPCAM pro site (chamada, engajamento coletivo, insights).",
    version="1.0.0",
    dependencies=[Depends(exigir_chave)],
    lifespan=ciclo_de_vida,
)

# CORS: quem fala com esta API e' o SERVIDOR do Next, nao o navegador.
#
# O caminho real de uma requisicao e':
#     navegador -> servidor Next (Vercel) -> esta API (tunel)
#
# Nenhum componente do site chama esta API direto do navegador: os componentes
# client chamam rotas /api/... do proprio Next, que repassam server-side (e e'
# por isso que a CUPCAM_API_KEY vive em process.env sem NEXT_PUBLIC_, fora do
# alcance do browser). Chamada servidor-a-servidor NAO passa por CORS — CORS e'
# uma regra que o NAVEGADOR aplica, e nao ha navegador nessa perna.
#
# Ou seja: `allow_origins` aqui nao e' o que protege a API. Quem protege e' a
# chave (dependencies=[Depends(exigir_chave)] no FastAPI(...) acima), e ela vale
# pra QUALQUER origem — inclusive curl, que ignora CORS completamente.
#
# Ainda assim vale fechar: com "*", uma pagina maliciosa aberta no navegador do
# professor poderia ler as respostas de um fetch() direto ao tunel caso a chave
# um dia vaze pro lado do cliente. Custa nada, e remove a unica situacao em que
# o navegador ajudaria um atacante.
#
# CUPCAM_ORIGENS_PERMITIDAS: lista separada por virgula com o dominio do site.
# Vazio mantem "*", que e' o certo pro desenvolvimento local (localhost:3000).
#
# ⚠️ A EXCECAO DO LOGIN (26/09/2026): as rotas /auth/* sao chamadas DIRETO do
# navegador, pelo login.html do site Strix — ali o CORS vale de verdade. A
# origem do site Strix precisa estar nesta lista, senao o navegador barra o
# login antes de a requisicao sair.
def _origens_permitidas():
    """Le CUPCAM_ORIGENS_PERMITIDAS. Funcao (e nao so' constante) pro teste
    conseguir montar o CORS com outra variavel sem recarregar o modulo."""
    do_ambiente = os.environ.get("CUPCAM_ORIGENS_PERMITIDAS", "").strip()
    return [
        origem.strip() for origem in do_ambiente.split(",") if origem.strip()
    ] or ["*"]


def _configurar_cors(aplicacao, origens):
    """Liga o CORS com a configuracao do projeto numa aplicacao FastAPI.

    `X-Sessao` fica na lista por compatibilidade: nenhuma rota de /auth a usa
    desde que /auth/criar-usuario saiu (subprojeto A), mas tirar exigiria
    mexer no teste de preflight sem ganho de seguranca. Header customizado
    fora da lista faz o PREFLIGHT falhar, e o navegador nem chega a mandar a
    requisicao.
    """
    aplicacao.add_middleware(
        CORSMiddleware,
        allow_origins=origens,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["X-API-Key", "Content-Type", "X-Sessao"],
    )


ORIGENS_PERMITIDAS = _origens_permitidas()
_configurar_cors(app, ORIGENS_PERMITIDAS)


# Registrado DEPOIS do CORSMiddleware no codigo: a ordem de execucao do
# add_middleware e' LIFO (o ultimo registrado roda primeiro), entao este
# middleware roda ANTES do CORS e antes de qualquer parse do corpo — barra
# corpo grande demais o mais cedo possivel, sem deixar nem o parser multipart
# ver os bytes da foto.
app.add_middleware(LimitadorDeCorpo, limite=LIMITE_CORPO_REQUISICAO_BYTES)


# --- Rotas de autenticacao ---------------------------------------------------
#
# UNICO grupo de rotas fora de Depends(exigir_chave): sao chamadas direto
# pelo NAVEGADOR (login.html, JS puro, sem servidor proprio pra guardar a
# X-API-Key) -- ver spec 2026-09-22. A protecao aqui e' a senha do usuario
# (bcrypt) + rate limit por IP e por conta, nunca a chave da API.
#
# `dependencies=[Depends(exigir_chave)]` no FastAPI(...) acima e' GLOBAL: um
# APIRouter comum incluido via app.include_router() ainda herda essa lista
# (dependencia de app nao e' por-rota, e' por-aplicacao). A unica forma limpa
# de excluir estas rotas sem tocar exigir_chave nem o FastAPI(...) principal
# e' uma sub-aplicacao ASGI PROPRIA, sem essa dependencia, montada com
# app.mount() -- um mount e' isolado da lista de dependencies do app pai.
router_auth = APIRouter(tags=["auth"])


class LoginRequisitado(BaseModel):
    """Corpo do POST /auth/login."""

    email: str
    senha: str


class TrocaDeToken(BaseModel):
    """Corpo do POST /auth/trocar-token."""

    token: str


def _ip_do_cliente(request: Request) -> str:
    """IP de quem chamou, pro rate limit do login.

    request.client.host e' None em alguns ambientes de teste/ASGI puro --
    cai pra string fixa nesse caso, que ainda agrupa corretamente as
    chamadas de UM MESMO processo de teste.

    ⚠️ No Render, isto so' e' o IP de verdade porque o uvicorn sobe com
    --proxy-headers (ver render.yaml). Sem a flag, request.client.host e' o
    IP do BALANCEADOR do Render, igual pra todo mundo -- e 5 erros de
    qualquer pessoa bloqueariam o login da escola inteira.
    """
    return request.client.host if request.client else "desconhecido"


def _mascarar_email(email: str) -> str:
    """"ana@escola.com" -> "a***@escola.com"; sem "@" -> "***".

    O log de login falho existe pra ver padrao de ataque, e pra isso basta
    o dominio e a primeira letra. O valor inteiro nao pode ir pro log: e'
    comum colar a SENHA no campo de email sem querer, e o log vai pro
    arquivo e pro painel do Render, onde ela ficaria legivel. Sem "@" o
    valor provavelmente nem e' email -- entao nada dele aparece.
    """
    if "@" not in email:
        return "***"
    usuario, dominio = email.split("@", 1)
    return f"{usuario[:1]}***@{dominio}"


@router_auth.post("/login", status_code=201)
def login(corpo: LoginRequisitado, request: Request):
    """Confere email+senha, devolve token de troca de uso unico (60s).

    Rate limit (429): 5 falhas por IP em 5 minutos, ou 10 falhas contra a
    mesma conta em 15 minutos -- ver reservar_tentativa_de_login.

    A tentativa e' RESERVADA antes do bcrypt e liberada se o login der
    certo. Contar so' depois da falha deixava uma rajada paralela passar
    inteira pela checagem enquanto o bcrypt rodava.
    """
    return _login_com_limite(corpo.email, corpo.senha, _ip_do_cliente(request))


def _login_com_limite(email: str, senha: str, ip: str) -> dict:
    """Confere a senha respeitando o rate limit por IP e por conta. Devolve {"token"}.

    Compartilhado por /auth/login (o navegador chama direto) e /conta/entrar
    (o servidor do app chama em nome do professor) -- a regra de tentativas
    tem que ser UMA so'.
    """
    try:
        tentativa_id = gestao_usuarios.reservar_tentativa_de_login(ip, email)
    except gestao_usuarios.LimiteDeTentativasError as erro:
        raise HTTPException(status_code=429, detail=str(erro))

    try:
        usuario = gestao_usuarios.autenticar(email, senha)
    except gestao_usuarios.CredenciaisInvalidasError as erro:
        # A reserva fica: ela agora E' o registro desta falha.
        logger.warning("[seguranca] login falhou para %s", _mascarar_email(email))
        raise HTTPException(status_code=401, detail=str(erro))

    gestao_usuarios.liberar_tentativa_de_login(tentativa_id)
    return {"token": gestao_usuarios.gerar_token_de_login(usuario["id"])}


@router_auth.post("/trocar-token")
def trocar_token(corpo: TrocaDeToken):
    """Troca o token de uso unico (da URL do redirect) por uma sessao real."""
    try:
        resultado = gestao_usuarios.trocar_token_por_sessao(corpo.token)
    except gestao_usuarios.TokenInvalidoError as erro:
        raise HTTPException(status_code=401, detail=str(erro))
    return resultado


# Sub-aplicacao ASGI sem dependencies -- montada, nao incluida, exatamente pra
# NAO herdar o dependencies=[Depends(exigir_chave)] do app principal (ver
# comentario acima de router_auth). app.mount("/auth", ...) preserva o CORS
# (roda no meio do ASGI, fora do escopo do roteamento) sem reaplicar a chave.
#
# ⚠️ Consequencia: TUDO sob /auth fica sem a chave. Rota nova que precisa da
# X-API-Key nao pode morar em /auth -- ver /conta/* logo abaixo.
app_auth = FastAPI(title="CUPCAM Auth")
app_auth.include_router(router_auth)
app.mount("/auth", app_auth)


# --- Sessao do app-cupcam: /conta/* -------------------------------------------
#
# Estas duas rotas sao chamadas pelo SERVIDOR do app-cupcam (nunca pelo
# navegador), que guarda a X-API-Key. Por isso elas ficam no app principal e
# herdam exigir_chave como qualquer outra rota: uma sessao roubada sozinha,
# sem a chave, nao consegue nem perguntar de quem ela e'.
#
# Prefixo /conta, e nao /auth: /auth inteiro e' a sub-aplicacao montada acima,
# SEM a chave. Uma rota /auth/sessao declarada aqui so' funcionaria por causa
# da ORDEM de registro em relacao ao mount -- um detalhe facil de desfazer sem
# perceber. Um prefixo proprio nao depende disso.


@app.get("/conta/sessao")
def sessao_atual(x_sessao: str = Header(default="")):
    """Header X-Sessao -> {"usuario": {id, email, papel, nome}} ou {"usuario": null}.

    null quando a sessao nao existe, venceu (7 dias) ou e' de conta desativada
    -- a mesma resposta pros tres, quem pergunta nao precisa saber o motivo.

    Sessao invalida e' 200 com null, e NAO 401, de proposito: nesta rota o 401
    ja' e' a resposta de exigir_chave pra X-API-Key errada. Se os dois casos
    dessem 401, o app-cupcam nao teria como separar "a sessao deste professor
    caiu" de "a chave do servidor esta' errada" -- e uma chave errada na Vercel
    deslogaria a escola inteira de uma vez.
    """
    usuario = gestao_usuarios.usuario_da_sessao(x_sessao)
    if usuario is None:
        return {"usuario": None}
    return {
        "usuario": {
            "id": usuario["id"],
            "email": usuario["email"],
            "papel": usuario["papel"],
            "nome": usuario["nome"],
        }
    }


def _ip_informado_pelo_app(ip: str) -> str:
    """IP do navegador como o servidor do app o viu, normalizado pra chave do limite.

    So' as rotas que exigem a X-API-Key podem confiar neste campo: a chave
    prova que quem informa o IP e' o servidor do app, e nao o proprio navegador.
    Sem IP legivel, todas as chamadas sem IP dividem um balde so' -- o
    comportamento seguro (restritivo), e nao um balde novo por chamada.
    """
    try:
        return str(ipaddress.ip_address(ip.strip()))
    except ValueError:
        return "app-sem-ip"


class LoginPeloApp(BaseModel):
    """Corpo do POST /conta/entrar."""

    email: str
    senha: str
    # IP do NAVEGADOR do professor, como o servidor do app o viu. Texto livre
    # curto: ele so' serve de chave do rate limit, nunca e' usado pra rede.
    ip: str = Field(default="", max_length=64)


@app.post("/conta/entrar", status_code=201)
def entrar_pelo_app(corpo: LoginPeloApp):
    """Login feito pelo SERVIDOR do app em nome do professor. Devolve {"token"}.

    POR QUE EXISTE (29/09/2026): a tela de espera "servidores ligando" faz o
    login do lado do app, enquanto o Render acorda. Por /auth/login, todo
    professor chegaria com o IP da Vercel, e 5 senhas erradas de QUALQUER um
    bloqueariam o login da escola inteira por 5 minutos. Aqui o app informa o
    IP real do navegador -- e so' pode fazer isso porque a rota exige a
    X-API-Key (herda exigir_chave), que so' o servidor do app tem.

    Mesmos codigos de /auth/login: 401 senha errada, 429 limite.
    """
    return _login_com_limite(corpo.email, corpo.senha, _ip_informado_pelo_app(corpo.ip))


# --- Links de convite e de nova senha (subprojeto A) --------------------------
#
# Chamadas pelo SERVIDOR do app (paginas /convite/<token> e /nova-senha/<token>),
# nunca pelo navegador: por isso herdam exigir_chave e podem receber o IP real.
# Nao pedem X-Sessao -- quem abre o link ainda nao tem conta. O token vem no
# CORPO: o caminho da URL vai pro log de acesso do Render, o corpo nao.


class LeituraDeLink(BaseModel):
    """Corpo do POST /conta/link."""

    token: str = Field(max_length=200)
    ip: str = Field(default="", max_length=64)


class AceiteDeConvite(BaseModel):
    """Corpo do POST /conta/aceitar-convite."""

    token: str = Field(max_length=200)
    nome: str
    senha: str
    ip: str = Field(default="", max_length=64)


class DefinicaoDeNovaSenha(BaseModel):
    """Corpo do POST /conta/definir-nova-senha."""

    token: str = Field(max_length=200)
    senha: str
    ip: str = Field(default="", max_length=64)


def _reservar_tentativa_de_link(ip: str) -> int:
    """Limite por IP pras rotas de link: sem ele, dava pra varrer tokens.

    email=None: aqui nao ha' conta alvo antes de ler o token (ver
    reservar_tentativa_de_login). Link valido libera a reserva; link invalido
    a mantem, e ela vira o registro da falha -- mesmo contrato do login.
    """
    try:
        return gestao_usuarios.reservar_tentativa_de_login(_ip_informado_pelo_app(ip), None)
    except gestao_usuarios.LimiteDeTentativasError as erro:
        raise HTTPException(status_code=429, detail=str(erro))


_ERROS_DE_VALIDACAO_DA_CONTA = (
    gestao_usuarios.SenhaInvalidaError,
    gestao_usuarios.NomeInvalidoError,
)


@app.post("/conta/link")
def ler_link(corpo: LeituraDeLink):
    """{tipo, email} de um convite ou link de nova senha ainda valido.

    404 com a MESMA mensagem pra vencido, usado, cancelado ou inexistente:
    quem tem o link na mao nao precisa saber qual foi o motivo.
    """
    tentativa_id = _reservar_tentativa_de_link(corpo.ip)
    try:
        dados = gestao_convites.ler_link(corpo.token)
    except gestao_convites.LinkInvalidoError:
        raise HTTPException(status_code=404, detail="link invalido.")
    gestao_usuarios.liberar_tentativa_de_login(tentativa_id)
    return dados


@app.post("/conta/aceitar-convite", status_code=201)
def aceitar_convite(corpo: AceiteDeConvite):
    """Cria a conta do convite e devolve um token de login (o mesmo do /conta/entrar).

    Devolver token de login, e nao sessao, deixa o app trocar com o mesmo
    trocarTokenDeLogin do login: um caminho so' pra gravar o cookie.
    """
    tentativa_id = _reservar_tentativa_de_link(corpo.ip)
    try:
        usuario_id = gestao_convites.aceitar_convite(corpo.token, corpo.nome, corpo.senha)
    except gestao_convites.LinkInvalidoError:
        raise HTTPException(status_code=404, detail="link invalido.")
    except gestao_usuarios.EmailDuplicadoError as erro:
        gestao_usuarios.liberar_tentativa_de_login(tentativa_id)
        raise HTTPException(status_code=409, detail=str(erro))
    except _ERROS_DE_VALIDACAO_DA_CONTA as erro:
        gestao_usuarios.liberar_tentativa_de_login(tentativa_id)
        raise HTTPException(status_code=422, detail=str(erro))
    gestao_usuarios.liberar_tentativa_de_login(tentativa_id)
    logger.info("[equipe] convite aceito, conta %s criada", usuario_id)
    return {"token": gestao_usuarios.gerar_token_de_login(usuario_id)}


@app.post("/conta/definir-nova-senha")
def definir_nova_senha(corpo: DefinicaoDeNovaSenha):
    """Define a senha pelo link de 24h, derruba as sessoes antigas e ja' loga."""
    tentativa_id = _reservar_tentativa_de_link(corpo.ip)
    try:
        usuario_id = gestao_convites.definir_nova_senha(corpo.token, corpo.senha)
    except gestao_convites.LinkInvalidoError:
        raise HTTPException(status_code=404, detail="link invalido.")
    except _ERROS_DE_VALIDACAO_DA_CONTA as erro:
        gestao_usuarios.liberar_tentativa_de_login(tentativa_id)
        raise HTTPException(status_code=422, detail=str(erro))
    gestao_usuarios.liberar_tentativa_de_login(tentativa_id)
    logger.info("[equipe] nova senha definida pela conta %s", usuario_id)
    return {"token": gestao_usuarios.gerar_token_de_login(usuario_id)}


@app.post("/conta/sair", status_code=204)
def sair(x_sessao: str = Header(default="")):
    """Logout: encerra a sessao do header X-Sessao. 204 SEMPRE.

    Idempotente: sair com sessao ja' encerrada, inexistente ou ausente tambem
    e' 204. O resultado que importa ("esta sessao nao vale mais") e' o mesmo,
    e um erro aqui so' atrapalharia o botao de sair do app.
    """
    gestao_usuarios.encerrar_sessao(x_sessao)
    return Response(status_code=204)


# --- Tela Conta e aba Equipe: /conta/* (subprojeto A, 27/09/2026) ------------
#
# Mesmo contrato das rotas /conta acima: chamadas pelo SERVIDOR do app-cupcam,
# com a X-API-Key (exigir_chave global) e a sessao do professor em X-Sessao.
#
# Sessao ausente/invalida e' 401 com detail PROPRIO ("sessao invalida ou
# expirada."): o 401 da chave tem outro detail, e o app-cupcam le o detail
# pra decidir se desloga a pessoa ou se e' configuracao do servidor.
# Quem pode o que vem de gestao/equipe.py -- o app so' esconde os botoes.

# usuario_da_requisicao e membro_da_equipe moram em cupcam/web/permissoes.py
# desde os papeis (03/10/2026), junto das dependencias de papel e dono.


class NomeDaConta(BaseModel):
    nome: str


class TrocaDeSenha(BaseModel):
    senha_atual: str
    senha_nova: str


class NovoConvite(BaseModel):
    email: str
    papel: str


def _log_equipe(ator: dict, acao: str, alvo_id: int) -> None:
    """Rastro das acoes da equipe, sem email em claro (so' ids)."""
    logger.info("[equipe] %s %s %s", ator["id"], acao, alvo_id)


@app.get("/conta/eu")
def minha_conta(usuario: dict = Depends(usuario_da_requisicao)):
    dados = gestao_usuarios.dados_da_conta(usuario["id"])
    return {chave: dados[chave] for chave in ("id", "nome", "email", "papel", "criado_em")}


@app.patch("/conta/nome")
def alterar_meu_nome(corpo: NomeDaConta, usuario: dict = Depends(usuario_da_requisicao)):
    try:
        return {"nome": gestao_usuarios.alterar_nome(usuario["id"], corpo.nome)}
    except gestao_usuarios.NomeInvalidoError as erro:
        raise HTTPException(status_code=422, detail=str(erro))


@app.post("/conta/senha")
def trocar_minha_senha(
    corpo: TrocaDeSenha,
    x_sessao: str = Header(default=""),
    usuario: dict = Depends(usuario_da_requisicao),
):
    """Troca a senha; as OUTRAS sessoes caem, a desta requisicao continua.

    Senha atual errada conta no limite de tentativas: sem isso, uma sessao
    roubada viraria um jeito de testar senhas a vontade.

    O "IP" da reserva e' a propria CONTA, e nao o IP de quem chama: quem
    chama e' sempre o servidor do app (o mesmo IP da Vercel pra todo mundo),
    e 5 erros de uma pessoa travariam a troca de senha da escola inteira.
    """
    try:
        tentativa_id = gestao_usuarios.reservar_tentativa_de_login(
            f"conta-{usuario['id']}", usuario["email"]
        )
    except gestao_usuarios.LimiteDeTentativasError as erro:
        raise HTTPException(status_code=429, detail=str(erro))
    try:
        gestao_usuarios.trocar_senha(usuario["id"], corpo.senha_atual, corpo.senha_nova, x_sessao)
    except gestao_usuarios.SenhaAtualIncorretaError as erro:
        raise HTTPException(status_code=400, detail=str(erro))
    except gestao_usuarios.SenhaInvalidaError as erro:
        gestao_usuarios.liberar_tentativa_de_login(tentativa_id)
        raise HTTPException(status_code=422, detail=str(erro))
    gestao_usuarios.liberar_tentativa_de_login(tentativa_id)
    return {"ok": True}


@app.post("/conta/sair-de-todos", status_code=204)
def sair_de_todos(usuario: dict = Depends(usuario_da_requisicao)):
    gestao_usuarios.encerrar_todas_as_sessoes(usuario["id"])
    return Response(status_code=204)


@app.get("/conta/equipe")
def ver_equipe(ator: dict = Depends(membro_da_equipe)):
    """Pessoas (com o que ESTE ator pode fazer em cada uma) e convites pendentes.

    O `pode` vem pronto do backend: o app so' desenha os botoes que estao
    liberados, sem reimplementar a regra -- e a rota da acao confere de novo.
    """
    admins_ativos = gestao_usuarios.contar_admins_ativos()
    pessoas = []
    for pessoa in gestao_usuarios.listar_pessoas():
        pessoa["pode"] = {
            acao: gestao_equipe.pode_gerenciar_pessoa(ator, pessoa, acao, admins_ativos)
            for acao in ("nova_senha", "desativar", "reativar")
        }
        pessoas.append(pessoa)
    return {
        "pessoas": pessoas,
        "convites_pendentes": gestao_convites.listar_convites_pendentes(),
        "papeis_convidaveis": list(gestao_equipe.papeis_que_pode_convidar(ator["papel"])),
    }


@app.post("/conta/convites", status_code=201)
def convidar(corpo: NovoConvite, ator: dict = Depends(membro_da_equipe)):
    if not gestao_equipe.pode_convidar(ator["papel"], corpo.papel):
        raise HTTPException(status_code=403, detail="sem permissao.")
    try:
        gerado = gestao_convites.gerar_convite(corpo.email, corpo.papel, ator["id"])
    except gestao_usuarios.EmailDuplicadoError as erro:
        raise HTTPException(status_code=409, detail=str(erro))
    except (gestao_convites.EmailInvalidoError, gestao_usuarios.PapelInvalidoError) as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    _log_equipe(ator, "convidou", gerado["id"])
    return gerado


@app.delete("/conta/convites/{convite_id}", status_code=204)
def cancelar_convite(convite_id: int, ator: dict = Depends(membro_da_equipe)):
    convite = gestao_convites.buscar_convite(convite_id)
    vivo = (
        convite is not None
        and convite["tipo"] == "convite"
        and convite["usado_em"] is None
        and convite["cancelado_em"] is None
    )
    if not vivo:
        raise HTTPException(status_code=404, detail="convite nao encontrado.")
    if not gestao_equipe.pode_convidar(ator["papel"], convite["papel"]):
        raise HTTPException(status_code=403, detail="sem permissao.")
    gestao_convites.cancelar_convite(convite_id)
    _log_equipe(ator, "cancelou convite", convite_id)
    return Response(status_code=204)


def _alvo_permitido(ator: dict, usuario_id: int, acao: str) -> dict:
    """Conta alvo, se existe e o ator pode `acao` sobre ela; senao 404/403."""
    alvo = gestao_usuarios.dados_da_conta(usuario_id)
    if alvo is None or alvo["papel"] == "aluno":
        raise HTTPException(status_code=404, detail="conta nao encontrada.")
    admins_ativos = gestao_usuarios.contar_admins_ativos()
    if not gestao_equipe.pode_gerenciar_pessoa(ator, alvo, acao, admins_ativos):
        raise HTTPException(status_code=403, detail="sem permissao.")
    return alvo


@app.post("/conta/usuarios/{usuario_id}/nova-senha", status_code=201)
def gerar_link_de_nova_senha(usuario_id: int, ator: dict = Depends(membro_da_equipe)):
    _alvo_permitido(ator, usuario_id, "nova_senha")
    gerado = gestao_convites.gerar_link_nova_senha(usuario_id, ator["id"])
    _log_equipe(ator, "gerou nova senha para", usuario_id)
    return gerado


@app.post("/conta/usuarios/{usuario_id}/desativar", status_code=204)
def desativar_conta(usuario_id: int, ator: dict = Depends(membro_da_equipe)):
    _alvo_permitido(ator, usuario_id, "desativar")
    gestao_usuarios.definir_ativo(usuario_id, False)
    _log_equipe(ator, "desativou", usuario_id)
    return Response(status_code=204)


@app.post("/conta/usuarios/{usuario_id}/reativar", status_code=204)
def reativar_conta(usuario_id: int, ator: dict = Depends(membro_da_equipe)):
    _alvo_permitido(ator, usuario_id, "reativar")
    gestao_usuarios.definir_ativo(usuario_id, True)
    _log_equipe(ator, "reativou", usuario_id)
    return Response(status_code=204)


_FORMATO_DATA_LEMBRETE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _validar_data_do_lembrete(valor):
    """Valida a data do lembrete como AAAA-MM-DD. None passa (lembrete sem prazo).

    O regex antes do strptime existe pelo mesmo motivo de _validar_hora em
    gestao/aulas.py: o strptime aceita "2026-8-3" calado e devolveria uma data
    valida, mas o banco guarda TEXTO e a tela compara data como string — um
    lembrete gravado "2026-8-3" nunca casaria com o "2026-08-03" de hoje, e o
    professor veria um lembrete vencido que nunca vence. Aqui o valor e' apenas
    RECUSADO, nao normalizado: quem manda a data e' o campo <input type="date">
    do navegador, que ja emite o formato certo.

    String vazia vira None: o campo de data em branco no formulario chega como
    "" e significa "sem prazo", nao "data invalida".
    """
    if valor is None:
        return None
    valor = valor.strip()
    if not valor:
        return None
    if not _FORMATO_DATA_LEMBRETE.fullmatch(valor):
        raise ValueError(f"data deve estar no formato AAAA-MM-DD, recebido: {valor!r}")
    try:
        datetime.datetime.strptime(valor, "%Y-%m-%d")
    except ValueError:
        # Passou pelo regex mas nao existe no calendario ("2026-13-01", "2026-02-30").
        raise ValueError(f"data deve estar no formato AAAA-MM-DD, recebido: {valor!r}")
    return valor


class ConfirmacaoPresenca(BaseModel):
    """Corpo do POST de chamada: a decisao do professor (presente ou falta)."""

    presente: bool


class NovaTurma(BaseModel):
    """Corpo de POST/PUT de turma — so' nome + sala (a agenda vive nas aulas)."""

    nome: str
    sala_id: str


class NovaMateria(BaseModel):
    """Corpo de POST/PUT de materia pela secao Materias da tela Coordenacao.

    `cor` e' opcional e vale um dos ids de CORES_MATERIA (gestao/materias.py);
    None ou "" = materia sem cor. ATENCAO no PUT: e' substituicao total, entao
    omitir `cor` LIMPA a cor da materia — o site reenvia sempre o valor atual.
    """

    nome: str
    cor: str | None = None


class NovaAula(BaseModel):
    """Corpo de POST/PUT de aula. materia_id opcional (aula sem materia)."""

    dia_semana: int
    hora_inicio: str
    hora_fim: str
    materia_id: int | None = None
    # Dono da aula (papeis, 03/10/2026). So' coordenacao/admin escolhem; o
    # professor que manda este campo e' ignorado (vira dono quem cria). No PUT,
    # campo AUSENTE mantem o dono e `null` explicito tira -- por isso a rota olha
    # `model_fields_set`, e nao so' o valor.
    professor_id: int | None = None


class MudancaTurma(BaseModel):
    """Corpo do POST de mudanca de turma de um aluno pela tela Administracao."""

    turma_id: int


class FichaDoAluno(BaseModel):
    """Corpo do PUT da ficha de apoio (F8).

    Tres campos, todos opcionais: uma descricao livre do aluno, a lista de tipos
    de apoio e o texto do que funciona com ele. Nao ha campo pra diagnostico
    clinico, medicacao nem historico medico DE PROPOSITO — isso e' prontuario,
    vive na secretaria da escola, e o professor nao precisa ver pra dar aula.
    """

    tipos_de_apoio: list[str] = []
    descricao: str = ""
    adaptacoes: str = ""


class FormatoDoResumo(BaseModel):
    """Corpo do POST do resumo pro aluno (F7).

    O formato descreve a FORMA do texto ("blocos curtos"), nunca o publico
    ("aluno com TDAH") — o diagnostico nao entra nem no corpo da requisicao.
    """

    formato: str = "padrao"


class EventoDaAgenda(BaseModel):
    """Corpo das rotas de evento da agenda.

    `turma_id` ausente e' evento PESSOAL (a reuniao das 16h). `aula_id` so'
    importa quando o evento fala de uma aula da grade — obrigatorio pro tipo
    'cancelada', que precisa saber qual aula riscar.

    A validacao de verdade (tipo conhecido, data no formato, coerencia entre
    turma e aula) mora em gestao/agenda.py, nao aqui: e' regra de negocio, e
    tem que valer tambem pra quem chamar o modulo sem passar pela API.
    """

    data: str
    tipo: str
    titulo: str
    descricao: str = ""
    turma_id: int | None = None
    aula_id: int | None = None


class LinkDoMaterial(BaseModel):
    """Corpo de PUT /admin/aulas/{id}/link. Validacao em gestao/planos.py."""

    url: str
    nome: str = ""


class LinkDoAnexo(BaseModel):
    """Corpo de POST /agenda/eventos/{id}/links.

    A validacao (esquema http(s), limites) mora em gestao/agenda.py, junto das
    outras regras da agenda — nao aqui.
    """

    url: str
    nome: str = ""


class PeriodoDoRelatorio(BaseModel):
    """Corpo da rota de conselho (F2).

    `inicio` e `fim` sao datas "AAAA-MM-DD", com o fim INCLUSIVO. `periodo` e' o
    rotulo que o professor ve ("3o bimestre") — entra so' no prompt, nunca no
    recorte do banco.
    """

    inicio: str
    fim: str
    periodo: str | None = None

    @field_validator("inicio", "fim")
    @classmethod
    def _data_no_formato_certo(cls, valor):
        """Rejeita data malformada ANTES de gastar uma chamada de IA.

        Sem esta validacao, "01/08/2026" (formato brasileiro, o que o professor
        digitaria) passaria direto pro SQLite, que compara texto: a consulta
        devolveria zero aula e a rota responderia "nenhuma aula no periodo" —
        uma mensagem que manda o professor procurar o problema no lugar errado.
        """
        try:
            datetime.date.fromisoformat(valor)
        except (TypeError, ValueError):
            raise ValueError("data precisa estar no formato AAAA-MM-DD") from None
        return valor

    @field_validator("fim")
    @classmethod
    def _fim_depois_do_inicio(cls, valor, info):
        inicio = info.data.get("inicio")
        if inicio and valor < inicio:
            raise ValueError("o fim do periodo nao pode ser antes do inicio")
        return valor


class LigarCamera(BaseModel):
    """Corpo (opcional) do POST /camera/ligar: turma e modo escolhidos a mao.

    turma_id None (ou corpo ausente) = o main escolhe a turma automatico por
    horario. Com um id, liga forcando aquela turma — a tela de Camera usa isso
    pra o professor escolher qual turma iniciar na apresentacao.

    modo None = a captura sobe no padrao (Aula). Com um modo, sobe direto nele
    — util pra ja comecar em Descanso numa aula livre (ver cupcam/modos.py).

    audio None/False = a captura sobe sem gravar audio (padrao seguro). True =
    o professor marcou o microfone antes de ligar.
    """

    turma_id: int | None = None
    modo: str | None = None
    audio: bool | None = None
    # Quem ligou (papeis, 03/10/2026). Preenchido pela PONTE da Vercel com o id
    # do cookie de sessao -- o navegador nao fala com esta rota, e a chave da
    # camera so' existe no servidor do app. O notebook nao tem as sessoes de
    # login pra conferir por conta propria (tabela so' da nuvem).
    professor_id: int | None = None


class ModoCamera(BaseModel):
    """Corpo do POST /camera/modo: modo pedido com a camera ja rodando."""

    modo: str


class ComandoAudio(BaseModel):
    """Liga ou desliga o microfone com a captura rodando."""

    ativo: bool


class PerguntaDoChat(BaseModel):
    """Pergunta do professor sobre a aula transcrita."""

    pergunta: str = Field(min_length=1)

    @field_validator("pergunta")
    @classmethod
    def nao_pode_ser_so_espaco(cls, valor):
        if not valor.strip():
            raise ValueError("pergunta vazia")
        return valor.strip()


class NovaConversa(BaseModel):
    """Corpo do POST de conversa do Cup AI — so' a primeira pergunta."""

    primeira_pergunta: str = Field(default="", max_length=4000)


class TrocaDeModelo(BaseModel):
    """Corpo do PUT /ia/config — troca o modelo Gemini usado pelo assistente."""

    modelo: str = Field(min_length=1, max_length=100)


class PlanoDaAula(BaseModel):
    """Corpo do PUT /admin/aulas/{id}/plano — o texto que o professor escreve
    pra si mesmo na agenda ("comecar pelo experimento").

    SEM min_length de proposito: texto vazio LIMPA o plano, e e' assim que a tela
    apaga um plano — nao ha rota DELETE separada. max_length espelha o maxlength
    do textarea no prototipo.
    """

    texto: str = Field(max_length=200)


class NovoLembrete(BaseModel):
    """Corpo do POST /lembretes — recado do professor pra si mesmo.

    `data` opcional: lembrete sem prazo e' o caso comum ("levar as provas
    impressas"), nao a excecao. Formato AAAA-MM-DD, validado abaixo.
    """

    texto: str = Field(min_length=1, max_length=500)
    data: str | None = None

    @field_validator("texto")
    @classmethod
    def nao_pode_ser_so_espaco(cls, valor):
        if not valor.strip():
            raise ValueError("escreva o lembrete antes de salvar.")
        return valor

    @field_validator("data")
    @classmethod
    def data_no_formato_iso(cls, valor):
        return _validar_data_do_lembrete(valor)


class LembreteEditado(BaseModel):
    """Corpo do PATCH /lembretes/{id} — altera SO' os campos enviados.

    Todos os campos sao opcionais de proposito: marcar como feito manda apenas
    {"feito": true} e nao pode limpar texto nem data. Quem le este corpo precisa
    distinguir "campo ausente" de "campo mandado como null" — o Pydantic entrega
    None nos dois casos, entao a rota consulta `model_fields_set` e traduz a
    ausencia pra sentinela NAO_INFORMADO de gestao/lembretes.py. Sem isso,
    marcar um lembrete como feito apagaria a data dele.
    """

    texto: str | None = Field(default=None, max_length=500)
    data: str | None = None
    feito: bool | None = None

    @field_validator("data")
    @classmethod
    def data_no_formato_iso(cls, valor):
        return _validar_data_do_lembrete(valor)


def _uma_conexao_por_requisicao(rota):
    """Faz a rota inteira usar UMA conexao com o banco (ver banco.conexao_compartilhada).

    No Turso cada conexao custa uma ida extra pela rede so' pra ser fechada.
    A rota do relatorio da aula fazia 18 idas, metade so' fechando conexao
    (medido em 28/09/2026). Com isto: 10.

    So' em rota `def` (sincrona): o FastAPI roda o corpo inteiro numa thread
    so', e a conexao e' aberta, usada e fechada nela. Nenhuma rota GET desta API
    devolve streaming — todo acesso ao banco termina antes do `return`.
    functools.wraps preserva a assinatura que o FastAPI le pra montar os
    parametros da rota.
    """

    @functools.wraps(rota)
    def rota_com_uma_conexao(*args, **kwargs):
        with banco.conexao_compartilhada():
            return rota(*args, **kwargs)

    return rota_com_uma_conexao


@app.get("/turmas")
@_uma_conexao_por_requisicao
def turmas(escopo: Escopo = Depends(qualquer_papel)):
    """Turmas do dropdown 'Escolha uma turma' das telas.

    Professor: so' as turmas onde da' aula (papeis, 03/10/2026) -- e e' nelas
    tambem que ele pode criar aula nova na agenda.
    """
    return consultas.listar_turmas(professor_id=escopo.professor_filtrado)


@app.get("/visao-geral")
@_uma_conexao_por_requisicao
def visao_geral(semana: str | None = None, escopo: Escopo = Depends(lado_professor)):
    """Tela 'Minhas Aulas', estado 'Todas as turmas' — numeros + semana + lembretes.

    `semana` ("AAAA-MM-DD", default hoje) so' escolhe de qual ENCONTRO vem plano
    e anexo dentro do bloco da semana — ver /turmas/{id}/semana. Os numeros do
    topo sao historicos e nao dependem dela.

    Rota gorda (ver o docstring do modulo): a tela pinta tres blocos e faz UMA
    requisicao. Os lembretes vem da gestao, nao de consultas.py, porque
    lembretes.listar() tambem MIGRA o banco antes de ler — a API nao roda
    migracao ao subir.
    """
    # A ORDEM importa: listar() migra o banco (inicializar_banco) antes de ler, e
    # montar_visao_geral le' aula_anexos e aulas.plano — que num banco criado
    # antes de 13/08/2026 ainda nao existem. Invertendo as duas linhas, o GET
    # quebra com "no such table: aula_anexos" no primeiro acesso de um banco
    # antigo. consultas.py e' leitura pura e nao migra nada por conta propria.
    # UMA conexao pras duas leituras, e nao uma cada. Com o banco na nuvem, abrir
    # conexao e' uma viagem de rede (~2s medidos em 21/08/2026), e esta rota
    # abria tres pra montar uma tela — era o maior peso do /aulas no site no ar.
    #
    # A ordem continua importando pelo mesmo motivo de antes: listar() migra o
    # banco, e montar_visao_geral le' tabelas que a migracao pode acabar de criar.
    with banco.get_connection() as conn:
        lembretes = gestao_lembretes.listar(conn=conn, escopo=escopo)
        dados = consultas.montar_visao_geral(
            conn=conn, semana=semana, professor_id=escopo.professor_filtrado
        )
    dados["lembretes"] = lembretes
    return dados


@app.get("/visao-geral/numeros")
@_uma_conexao_por_requisicao
def visao_geral_numeros(escopo: Escopo = Depends(lado_professor)):
    """Os numeros do topo da tela 'Minhas Aulas', SEM a grade da semana.

    POR QUE HA' DUAS ROTAS (medido em 05/09/2026 contra o Turso real):
    /visao-geral custava 3,9s, e 3,0s deles eram estes numeros — que sao
    HISTORICOS e nao mudam quando o professor clica nas setas da semana. Cada
    troca de semana repagava os 3,0s pra receber numero identico.

    Separada, esta metade fica CACHEADA no site e a grade vem sozinha (1,6s).
    Nao aceita `semana` de proposito: aceitar sugeriria que o resultado depende
    dela, e a primeira resposta cacheada responderia por todas as outras semanas
    de qualquer jeito.

    /visao-geral continua existindo e continua devolvendo tudo junto — quem
    precisa das duas metades de uma vez paga uma conexao em vez de duas.
    """
    # A ordem e a conexao unica valem aqui pelo mesmo motivo de /visao-geral:
    # listar() migra o banco antes de ler, e montar_numeros_gerais le' tabelas
    # que a migracao pode acabar de criar.
    with banco.get_connection() as conn:
        lembretes = gestao_lembretes.listar(conn=conn, escopo=escopo)
        dados = consultas.montar_numeros_gerais(
            conn=conn, professor_id=escopo.professor_filtrado
        )
    dados["lembretes"] = lembretes
    return dados


@app.get("/visao-geral/semana")
@_uma_conexao_por_requisicao
def visao_geral_semana(semana: str | None = None, escopo: Escopo = Depends(lado_professor)):
    """A grade consolidada de TODAS as turmas — o par de /visao-geral/numeros.

    E' o unico pedaco da tela "Minhas Aulas" que muda quando o professor clica
    nas setas, e por isso o unico que precisa vir sem cache. Medida em
    05/09/2026 contra o Turso real: 1,6s, contra os 3,9s de /visao-geral.

    Ate' aqui a tela consolidada so' podia obter esta grade por /visao-geral,
    pagando junto os numeros historicos que nao mudam com a semana —
    /turmas/{id}/semana atende UMA turma, nunca todas.

    Devolve os 7 dias SEMPRE, domingo a sabado, mesmo vazios: dia ausente faria
    a grade encolher e as colunas desalinharem entre as semanas.
    """
    # ANTES de abrir a conexao de leitura, e nao dentro dela: a API nao migra ao
    # subir, e a grade le' aulas.plano e aula_anexos — que num banco anterior a
    # 13/08/2026 ainda nao existem. Migrar com a conexao ja' aberta deixaria a
    # leitura enxergar um schema meio criado.
    #
    # Desde 05/09/2026 isto custa UM comando quando o banco ja' esta na versao
    # deste codigo (a marca em `schema_versao`), e nao as 56 viagens de antes.
    banco.inicializar_banco()
    with banco.get_connection() as conn:
        return consultas.montar_semana_do_professor(
            conn=conn, semana=semana, professor_id=escopo.professor_filtrado
        )


@app.get("/visao-geral/mes")
@_uma_conexao_por_requisicao
def visao_geral_mes(mes: str | None = None, turma_id: int | None = None, escopo: Escopo = Depends(lado_professor)):
    """As semanas do mes inteiro numa requisicao, pra seta nao ir a' rede.

    Mesma grade de /visao-geral/semana, so' que o mes todo — a tela guarda o
    bloco e troca de semana no cliente.

    Medido em 06/09/2026 contra o Turso real: cada clique na seta custava
    1.165 ms, dos quais ~536 ms eram so' o handshake da conexao. Aqui o
    handshake e' pago UMA vez pro mes inteiro.

    `mes` e' qualquer dia do mes desejado ("AAAA-MM-DD", default hoje). As
    semanas vem FECHADAS (domingo a sabado), entao a primeira pode comecar no
    mes anterior e a ultima terminar no seguinte — e' o que deixa o professor
    clicar a seta pra tras sem cair num buraco.

    banco.inicializar_banco() antes de ler pelo mesmo motivo de /visao-geral.
    """
    banco.inicializar_banco()
    with banco.get_connection() as conn:
        return consultas.montar_mes_do_professor(
            turma_id, conn=conn, referencia=mes, professor_id=escopo.professor_filtrado
        )


@app.get("/turmas/{turma_id}/semana")
@_uma_conexao_por_requisicao
def semana_da_turma(turma_id: int, semana: str | None = None, escopo: Escopo = Depends(lado_professor)):
    """Grade da semana de UMA turma, pro mesmo bloco 'Sua semana' no estado turma.

    Turma sem grade devolve os 7 dias com listas vazias (nao e' 404): a turma
    pode existir antes de a grade ser montada, igual em /admin/turmas/{id}/aulas.

    `semana` e' qualquer dia da semana desejada ("AAAA-MM-DD"; default hoje) e
    decide de qual ENCONTRO vem plano e anexo — a grade em si e' a mesma toda
    semana, o que o professor preparou nao (01/09/2026). Texto invalido cai na
    semana corrente, sem erro: e' leitura de tela, e derrubar a agenda por causa
    de um parametro digitado errado troca um defeito pequeno por um grande.

    banco.inicializar_banco() antes de ler pelo mesmo motivo de /visao-geral: a
    grade agora traz plano e anexo, que nao existem em banco antigo.
    """
    exigir_turma_visivel(escopo, turma_id)
    banco.inicializar_banco()
    return consultas.montar_semana_do_professor(
        turma_id, semana=semana, professor_id=escopo.professor_filtrado
    )


@app.get("/turmas/{turma_id}/aulas")
@_uma_conexao_por_requisicao
def aulas_da_turma(turma_id: int, escopo: Escopo = Depends(lado_professor)):
    """Tela 'Minhas Aulas': cards das sessoes da turma com engajamento e status."""
    exigir_turma_visivel(escopo, turma_id)
    resultado = consultas.montar_aulas_da_turma(
        turma_id, professor_id=escopo.professor_filtrado
    )
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"turma {turma_id} nao encontrada")
    return resultado


@app.get("/sessoes/{sessao_id}/relatorio")
@_uma_conexao_por_requisicao
def relatorio_da_sessao(sessao_id: int, escopo: Escopo = Depends(lado_professor)):
    """Tela 'Relatorios': visao geral completa de uma aula (rota gorda)."""
    exigir_sessao_visivel(escopo, sessao_id)
    resultado = consultas.montar_relatorio_da_sessao(sessao_id)
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"sessao {sessao_id} nao encontrada")
    return resultado


@app.get("/sessoes/{sessao_id}/chamada")
@_uma_conexao_por_requisicao
def chamada_da_sessao(sessao_id: int, escopo: Escopo = Depends(lado_professor)):
    """Tela 'Fazer Chamada': resumo, comparativo e alunos (com frequencia).

    Carimba a abertura da chamada (feature F6) — e' este GET que a tela faz ao
    abrir, entao e' aqui que o cronometro comeca. So' a PRIMEIRA vez conta: sair
    da tela e voltar nao reinicia o relogio.

    A marca acontece DEPOIS de montar a resposta, e o resultado dela e'
    ignorado: e' instrumentacao, e nao pode atrapalhar o que o professor veio
    fazer. Se a coluna nao existir num banco antigo, a chamada continua
    funcionando.
    """
    exigir_sessao_visivel(escopo, sessao_id)
    resultado = consultas.montar_chamada_da_sessao(sessao_id)
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"sessao {sessao_id} nao encontrada")
    with contextlib.suppress(Exception):
        banco.marcar_abertura_da_chamada(sessao_id)
    return resultado


@app.get("/sessoes/{sessao_id}/chamada/tempo")
@_uma_conexao_por_requisicao
def tempo_da_chamada(sessao_id: int, escopo: Escopo = Depends(lado_professor)):
    """Feature F6: quanto tempo a chamada desta sessao levou.

    Devolve `{"medido": false}` quando nao da' pra medir — chamada nunca aberta
    ou nenhuma confirmacao. NUNCA devolve zero nesse caso: uma chamada nao
    cronometrada apareceria como instantanea, que e' a mentira mais conveniente
    possivel numa feature criada justamente pra provar que somos rapidos.

    O sistema do Parana prometeu 30 segundos e entregou 2 minutos; 80% dos
    professores voltaram pro papel. Esta rota existe pra sabermos de que lado
    dessa linha estamos.
    """
    exigir_sessao_visivel(escopo, sessao_id)
    # Checagem de existencia com UMA consulta. Antes montava a chamada inteira
    # (10 idas ao Turso, medido em 28/09/2026) so' pra jogar o resultado fora.
    if banco.ler_inicio_da_sessao(sessao_id) is None:
        raise HTTPException(status_code=404, detail=f"sessao {sessao_id} nao encontrada")
    medida = banco.medir_tempo_da_chamada(sessao_id)
    if medida is None:
        return {"sessao_id": sessao_id, "medido": False}
    return {"medido": True, **medida}


@app.get("/turmas/{turma_id}/estatisticas")
@_uma_conexao_por_requisicao
def estatisticas_da_turma(turma_id: int, escopo: Escopo = Depends(lado_professor)):
    """Tela 'I.A.' (painel 'Fontes de dados'): contagens agregadas da turma."""
    exigir_turma_visivel(escopo, turma_id)
    resultado = consultas.montar_estatisticas_da_turma(
        turma_id, professor_id=escopo.professor_filtrado
    )
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"turma {turma_id} nao encontrada")
    return resultado


@app.get("/sessoes/{sessao_id}/tempo")
@_uma_conexao_por_requisicao
def tempo_da_aula(sessao_id: int, escopo: Escopo = Depends(lado_professor)):
    """Feature F1: em que o tempo desta aula foi gasto.

    Devolve conteudo / ordem / burocracia em minutos e em percentual. Coletivo
    por construcao — o eixo e' o tempo, e a tabela lida (`engajamento`) nao tem
    coluna de aluno.

    `observado: false` significa que a aula nao teve leitura util nenhuma
    (camera desligada, sala vazia). A tela precisa tratar esse caso: mostrar
    "100% conteudo" ali seria elogiar uma aula que o sistema nao viu.
    """
    exigir_sessao_visivel(escopo, sessao_id)
    resultado = tempo_aula.repartir_tempo_da_sessao(sessao_id)
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"sessao {sessao_id} nao encontrada")
    return resultado


@app.get("/turmas/{turma_id}/tempo")
@_uma_conexao_por_requisicao
def tempo_da_turma(turma_id: int, limite: int = 10, escopo: Escopo = Depends(lado_professor)):
    """Feature F1: a tendencia das ultimas aulas da turma.

    O valor da F1 esta na SERIE, nao numa aula isolada: "voce recuperou 11
    minutos de conteudo esta semana" e' o que muda comportamento.

    `media: null` quando nenhuma das aulas teve leitura util.
    """
    exigir_turma_visivel(escopo, turma_id)
    if banco.buscar_turma_por_id(turma_id) is None:
        raise HTTPException(status_code=404, detail=f"turma {turma_id} nao encontrada")
    return tempo_aula.repartir_tempo_da_turma(
        turma_id, limite=limite, professor_id=escopo.professor_filtrado
    )


@app.get("/turmas/{turma_id}/continuidade")
@_uma_conexao_por_requisicao
def continuidade_da_turma(turma_id: int, escopo: Escopo = Depends(lado_professor)):
    """Tela "Onde parei nesta turma?" (feature D): historico + paragrafo da IA.

    A costura acontece AQUI, e nao no montador, porque consultas.py e'
    persistencia pura — importar cupcam.ia de la' inverteria a dependencia entre
    as camadas.

    FALHA DE IA NUNCA VIRA ERRO DA ROTA. Devolve 200 com `paragrafo: null` e
    `erro_ia` preenchido: os registros crus sao o dado real da tela, e o
    paragrafo e' conveniencia. Derrubar a resposta inteira porque o Gemini caiu
    (ou porque a turma nao tem historico suficiente, que e' caso ESPERADO)
    esconderia do professor exatamente o que ele foi ver.
    """
    exigir_turma_visivel(escopo, turma_id)
    resultado = consultas.montar_continuidade_da_turma(
        turma_id, professor_id=escopo.professor_filtrado
    )
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"turma {turma_id} nao encontrada")

    resultado["paragrafo"] = None
    resultado["modelo"] = None
    resultado["erro_ia"] = None

    # CACHE. A rota inteira foi medida em 1625 ms e a parte de banco custa 9,4:
    # o Gemini era 99,4% do tempo, pago a cada abertura da tela. Como a pagina
    # busca tudo em paralelo, ela toda esperava por esta chamada.
    #
    # A chave e' o conteudo que vira prompt, entao o paragrafo so' e' refeito
    # quando o material muda de verdade — nao a cada N minutos.
    aulas_do_prompt = ia_continuidade.aulas_uteis(resultado["aulas"])
    chave = ia_continuidade.chave_da_continuidade(
        aulas_do_prompt,
        turma=resultado["turma"]["nome"],
        modelo=ia_preferencias.ler_modelo(),
    )

    em_cache = banco.ler_continuidade_em_cache(turma_id, chave)
    if em_cache is not None:
        resultado["paragrafo"] = em_cache["paragrafo"]
        resultado["modelo"] = em_cache["modelo"]
        return resultado

    try:
        costurado = ia_continuidade.gerar_continuidade(
            resultado["aulas"], turma=resultado["turma"]["nome"]
        )
        resultado["paragrafo"] = costurado["paragrafo"]
        resultado["modelo"] = costurado["modelo"]
        # So' o sucesso e' gravado. Erro em cache viraria uma falha temporaria
        # de rede congelada na tela ate' o professor registrar uma aula nova.
        banco.gravar_continuidade_em_cache(
            turma_id, costurado["paragrafo"], costurado["modelo"], chave
        )
    except ia_continuidade.ErroDeContinuidade as erro:
        resultado["erro_ia"] = str(erro)

    return resultado


@app.post("/sessoes/{sessao_id}/chamada/{ra}/confirmar")
def confirmar_presenca(sessao_id: int, ra: str, corpo: ConfirmacaoPresenca, escopo: Escopo = Depends(lado_professor)):
    """Professor confirma/corrige a presenca de um aluno pelo site (unica escrita).

    Grava confirmado_professor=1 e presente conforme o corpo. sessao/aluno
    inexistentes viram 404 (a FK do banco estoura IntegrityError no INSERT).
    """
    exigir_sessao_visivel(escopo, sessao_id)
    try:
        banco.confirmar_presenca_professor(sessao_id, ra, corpo.presente)
    except sqlite3.IntegrityError:
        raise HTTPException(
            status_code=404, detail=f"sessao {sessao_id} ou aluno {ra} nao encontrado"
        )
    return {"sessao_id": sessao_id, "ra": ra, "presente": corpo.presente, "confirmado": True}


@app.get("/admin/visao")
@_uma_conexao_por_requisicao
def visao_admin(escopo: Escopo = Depends(lado_coordenacao)):
    """Tela 'Administracao': todas as turmas + todos os alunos numa requisicao so'."""
    return consultas.montar_visao_admin()


@app.get("/admin/panorama")
@_uma_conexao_por_requisicao
def panorama_coordenacao(escopo: Escopo = Depends(lado_coordenacao)):
    """Tela 'Coordenacao': estado de cadastro da escola numa requisicao so'.

    Complementa /admin/visao (que traz o cadastro editavel) com os numeros
    agregados e a lista do que falta configurar. Sao rotas separadas de
    proposito: /admin/visao carrega TODOS os alunos com RA e nome, porque a
    tela edita esses registros; o panorama e' agregado e nao expoe aluno
    nenhum.

    O que esta rota nao devolve, por regra do CLAUDE.md: engajamento,
    transcricao, conteudo de aula, e qualquer ordenacao por desempenho. Ver o
    docstring de montar_panorama_coordenacao.
    """
    return consultas.montar_panorama_coordenacao()


@app.post("/admin/turmas", status_code=201)
def criar_turma(corpo: NovaTurma, escopo: Escopo = Depends(lado_coordenacao)):
    """Cadastra uma turma nova pela tela Administracao (so' nome + sala).

    A turma nao tem mais horario: a agenda mora nas aulas (POST
    /admin/turmas/{id}/aulas), e o conflito de sala/dia/horario e' checado la'.
    Aqui so' resta a validacao de negocio de nome/sala vazios -> 422 com o
    motivo no detail; corpo malformado o FastAPI ja barra sozinho antes.
    """
    try:
        turma_id = gestao_turmas.cadastrar_turma(corpo.nome, corpo.sala_id)
    except ValueError as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    return {"id": turma_id}


async def _processar_foto_enviada(foto: UploadFile):
    """Le a foto do upload e devolve (embedding, thumb) — ambos em memoria.

    A foto NUNCA toca o disco. Duas camadas garantem isso: (1) o parser multipart
    do Starlette normalmente derramaria uploads acima de 1 MB num arquivo
    temporario real (SpooledTemporaryFile com rollover) antes mesmo do handler
    rodar — por isso MultiPartParser.spool_max_size e' elevado no topo deste
    modulo pra cobrir o maior upload aceito aqui, mantendo o spool inteiro em
    memoria do parse ao descarte; (2) o unico jeito que este codigo interage com
    a foto e' `await foto.read()` — le os bytes pra um objeto Python em memoria
    uma unica vez. Esses bytes vao direto pros decoders (cv2.imdecode, dentro de
    gerar_embedding_de_bytes e gerar_thumbnail_de_bytes); o buffer e' descartado
    (garbage collected) ao fim da funcao. Em nenhum momento este codigo chama
    open(), write() ou tempfile.

    Ordem de validacao: content-type (jpeg/png) -> tamanho (<= 8 MB) -> geracao do
    embedding + miniatura (ValueError = foto ilegivel, sem rosto ou com 2+ rostos).
    Levanta HTTPException 422 em qualquer falha de validacao.
    """
    if foto.content_type not in CONTENT_TYPES_FOTO_PERMITIDOS:
        raise HTTPException(status_code=422, detail="envie uma foto JPEG ou PNG")

    dados_da_foto = await foto.read()
    if len(dados_da_foto) > TAMANHO_MAXIMO_FOTO_BYTES:
        raise HTTPException(status_code=422, detail="a foto enviada excede o limite de 8 MB")

    try:
        embedding = gerar_embedding_de_bytes(dados_da_foto)
        thumb = gerar_thumbnail_de_bytes(dados_da_foto)
    except ValueError as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    return embedding, thumb


def _decodificar_base64(valor, campo):
    try:
        return base64.b64decode(valor, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail=f"campo {campo} nao e' base64 valido")


def _rosto_pre_calculado(embedding_b64, thumb_b64):
    """(embedding, thumb) em bytes a partir do base64 que o notebook calculou.

    Existe porque a API da nuvem (Render) nao tem insightface: quem calcula o
    rosto e' o notebook (POST /camera/rosto), e o site repassa o resultado. A
    validacao aqui e' de FORMATO, nao de origem — quem tem a chave da nuvem ja'
    escreve no banco inteiro, entao conferir tamanho e assinatura e' o que
    impede lixo de virar um "rosto" que a camera tentaria comparar.
    """
    if (embedding_b64 is None) != (thumb_b64 is None):
        raise HTTPException(status_code=422, detail="embedding e thumb vao juntos")
    embedding = _decodificar_base64(embedding_b64, "embedding")
    thumb = _decodificar_base64(thumb_b64, "thumb")
    if len(embedding) != TAMANHO_EMBEDDING_BYTES:
        raise HTTPException(
            status_code=422,
            detail=f"embedding precisa ter {TAMANHO_EMBEDDING_BYTES} bytes, veio com {len(embedding)}",
        )
    if not thumb.startswith(_ASSINATURA_JPEG) or len(thumb) > TAMANHO_MAXIMO_THUMB_BYTES:
        raise HTTPException(status_code=422, detail="thumb precisa ser um JPEG de ate' 64 KB")
    return embedding, thumb


async def _rosto_do_cadastro(foto, embedding_b64, thumb_b64):
    """(embedding, thumb) do cadastro: da foto, do rosto pronto, ou (None, None)."""
    if foto is not None and (embedding_b64 is not None or thumb_b64 is not None):
        raise HTTPException(status_code=422, detail="envie a foto OU o rosto pronto, nao os dois")
    if foto is not None:
        return await _processar_foto_enviada(foto)
    if embedding_b64 is None and thumb_b64 is None:
        return None, None
    return _rosto_pre_calculado(embedding_b64, thumb_b64)


@app.post("/admin/alunos", status_code=201)
async def cadastrar_aluno(
    ra: str = Form(...),
    nome: str = Form(...),
    turma_id: int = Form(...),
    foto: UploadFile | None = File(default=None),
    embedding: str | None = Form(default=None),
    thumb: str | None = Form(default=None),
    escopo: Escopo = Depends(lado_coordenacao),
):
    """Cadastra um aluno pela tela Administracao (rota mais sensivel do projeto em
    termos de privacidade).

    A foto e' OPCIONAL: sem ela, o aluno existe mas nao e' reconhecido pela camera
    (sem embedding nem miniatura). Com foto, gera embedding + miniatura em memoria
    (a foto original nunca toca o disco — ver _processar_foto_enviada e CLAUDE.md).
    Na nuvem, sem insightface, o site manda o rosto ja' calculado pelo notebook
    em `embedding` + `thumb` (ver _rosto_do_cadastro).
    """
    embedding, thumb = await _rosto_do_cadastro(foto, embedding, thumb)

    try:
        cadastrar_aluno_por_id(ra, nome, turma_id, embedding=embedding, thumb=thumb)
    except ValueError as erro:
        raise HTTPException(status_code=404, detail=str(erro))

    return {"ra": ra, "nome": nome, "turma_id": turma_id}


@app.post("/admin/alunos/{ra}/turma")
def mudar_turma_do_aluno(ra: str, corpo: MudancaTurma, escopo: Escopo = Depends(lado_coordenacao)):
    """Move um aluno ja cadastrado pra outra turma pela tela Administracao.

    ValueError (RA ou turma inexistente) vira 404 com o motivo no detail.
    """
    try:
        nome_aluno, turma_anterior = mudar_turma_por_id(ra, corpo.turma_id)
    except ValueError as erro:
        raise HTTPException(status_code=404, detail=str(erro))

    return {
        "ra": ra,
        "nome": nome_aluno,
        "turma_anterior": turma_anterior,
        "turma_id": corpo.turma_id,
    }


@app.delete("/admin/alunos/{ra}")
def excluir_aluno(ra: str, confirmar_historico: bool = False, escopo: Escopo = Depends(lado_coordenacao)):
    """Exclui um aluno cadastrado pela tela Administracao.

    Se houver historico de presenca associado e confirmar_historico nao for
    True, a exclusao e' barrada com 409 pra tela poder pedir confirmacao
    explicita ao professor antes de apagar dado de chamada.

    Ordem dos excepts e' critica: HistoricoExistente e' subclasse de
    ValueError (heranca) — precisa vir ANTES no except pra nao ser
    silenciosamente capturada pelo except ValueError generico (que devolveria
    404 em vez do 409 esperado).
    """
    try:
        nome_aluno = deletar_aluno(ra, confirmar_historico=confirmar_historico)
    except HistoricoExistente as erro:
        raise HTTPException(
            status_code=409,
            detail={"nome": erro.nome, "total_registros": erro.total},
        )
    except ValueError as erro:
        raise HTTPException(status_code=404, detail=str(erro))

    return {"ra": ra, "nome": nome_aluno}


@app.put("/admin/alunos/{ra}")
async def editar_aluno_rota(
    ra: str,
    nome: str = Form(...),
    turma_id: int = Form(...),
    foto: UploadFile | None = File(default=None),
    remover_foto: bool = Form(default=False),
    embedding: str | None = Form(default=None),
    thumb: str | None = Form(default=None),
    escopo: Escopo = Depends(lado_coordenacao),
):
    """Edita nome/turma de um aluno pela tela Administracao (RA e' imutavel) e,
    opcionalmente, a foto.

    foto presente -> nova foto (gera embedding + miniatura); remover_foto=true ->
    apaga o reconhecimento (face + miniatura); nenhum dos dois -> mantem a foto
    atual intacta. RA ou turma inexistente vira 404.
    """
    # RA conferido ANTES de processar a foto: gerar o embedding custa ~0.3-0.5s de
    # insightface no hardware do projeto, e nao faz sentido pagar isso (nem rodar
    # reconhecimento facial) numa requisicao que ja vai terminar em 404.
    if not consultas.aluno_existe(ra):
        raise HTTPException(status_code=404, detail=f"nenhum aluno cadastrado com RA {ra}.")

    embedding, thumb = await _rosto_do_cadastro(foto, embedding, thumb)
    acao_foto = "manter"
    if embedding is not None:
        acao_foto = "nova"
    elif remover_foto:
        acao_foto = "remover"

    try:
        editar_aluno(ra, nome, turma_id, embedding=embedding, thumb=thumb, acao_foto=acao_foto)
    except ValueError as erro:
        raise HTTPException(status_code=404, detail=str(erro))

    return {"ra": ra, "nome": nome, "turma_id": turma_id}


@app.get("/admin/alunos/{ra}/foto")
def foto_do_aluno(ra: str, escopo: Escopo = Depends(qualquer_papel)):
    """Devolve a miniatura JPEG do aluno, ou 404 se ele nao tem foto cadastrada.

    O <img> da tela Administracao aponta pra ca (via a ponte do site) pra mostrar
    o rosto do aluno na lista. So' a miniatura reduzida existe — a foto original
    em tamanho cheio nunca foi guardada (ver CLAUDE.md, Privacidade).
    """
    exigir_aluno_visivel(escopo, ra)
    thumb = consultas.buscar_thumb_do_aluno(ra)
    if thumb is None:
        raise HTTPException(status_code=404, detail="aluno sem foto cadastrada.")
    return Response(
        content=thumb,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=30"},
    )


# --- Ficha de apoio do aluno (feature F8) ------------------------------------
#
# DADO SENSIVEL: laudo de saude e' a categoria mais protegida da LGPD (art. 5o,
# II). Estas tres rotas sao as UNICAS portas pra esse dado, e nao ha rota de
# exportacao de proposito.
#
# Cache-Control: no-store em toda resposta. As demais rotas de leitura aqui
# aceitam cache curto; ficha nao pode ficar em cache de navegador nem em proxy
# intermediario — e' o tipo de dado que nao deve sobreviver ao fechar da aba.


@app.get("/admin/alunos/{ra}/ficha")
@_uma_conexao_por_requisicao
def ficha_do_aluno(ra: str, resposta: Response, escopo: Escopo = Depends(qualquer_papel)):
    """Ficha de apoio de um aluno.

    404 quando o ALUNO nao existe. Aluno sem ficha devolve 200 com
    `{"tem_ficha": false}` — e' resposta legitima, e diferente de "aluno nao
    existe".

    A tela NAO pode ler isso como "aluno sem necessidade de apoio": significa
    "sem ficha cadastrada". Afirmar o contrario seria inventar um diagnostico
    por omissao.
    """
    exigir_aluno_visivel(escopo, ra)
    if not consultas.aluno_existe(ra):
        raise HTTPException(status_code=404, detail=f"aluno {ra} nao encontrado")
    resposta.headers["Cache-Control"] = "no-store"
    ficha = fichas.buscar_ficha(ra)
    if ficha is None:
        return {"aluno_ra": ra, "tem_ficha": False}
    return {"tem_ficha": True, **ficha}


@app.put("/admin/alunos/{ra}/ficha")
def definir_ficha_do_aluno(ra: str, corpo: FichaDoAluno, resposta: Response, escopo: Escopo = Depends(lado_coordenacao)):
    """Cria ou atualiza a ficha de apoio.

    Enviar os TRES campos vazios APAGA a ficha: o professor que limpa tudo esta
    dizendo "este aluno nao precisa de ficha", e guardar a linha vazia deixaria
    rastro de que um dia precisou.

    Tipo de apoio fora da lista fechada -> 422.
    """
    resposta.headers["Cache-Control"] = "no-store"
    try:
        ficha = fichas.definir_ficha(
            ra,
            tipos_de_apoio=corpo.tipos_de_apoio,
            adaptacoes=corpo.adaptacoes,
            descricao=corpo.descricao,
        )
    except fichas.AlunoInexistenteError as erro:
        raise HTTPException(status_code=404, detail=str(erro)) from erro
    except fichas.TipoDeApoioInvalidoError as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro

    if ficha is None:
        return {"aluno_ra": ra, "tem_ficha": False}
    return {"tem_ficha": True, **ficha}


@app.delete("/admin/alunos/{ra}/ficha", status_code=204)
def remover_ficha_do_aluno(ra: str, escopo: Escopo = Depends(lado_coordenacao)):
    """Apaga a ficha de apoio.

    Rota propria, separada do PUT com campos vazios, porque a intencao e' outra
    e o direito e' outro: aqui e' o titular (ou o responsavel) exercendo o
    direito de eliminacao do art. 18 da LGPD. Caminho explicito e' mais facil de
    auditar.

    204 mesmo quando nao havia ficha: o estado final e' o pedido.
    """
    fichas.remover_ficha(ra)
    return Response(status_code=204)


@app.get("/admin/turmas/{turma_id}/fichas")
@_uma_conexao_por_requisicao
def fichas_da_turma(turma_id: int, resposta: Response, escopo: Escopo = Depends(qualquer_papel)):
    """Fichas dos alunos de uma turma, pro professor ver antes da aula.

    Traz SO' quem tem ficha. A lista completa da turma ja' existe em outra rota;
    misturar as duas mostraria, lado a lado, quem tem e quem nao tem laudo — um
    mapa de diagnostico da sala, que e' o oposto do que esta feature quer ser.
    """
    exigir_turma_visivel(escopo, turma_id)
    if banco.buscar_turma_por_id(turma_id) is None:
        raise HTTPException(status_code=404, detail=f"turma {turma_id} nao encontrada")
    resposta.headers["Cache-Control"] = "no-store"
    return {"turma_id": turma_id, "fichas": fichas.listar_fichas_da_turma(turma_id)}


@app.put("/admin/turmas/{id_turma}")
def editar_turma_rota(id_turma: int, corpo: NovaTurma, escopo: Escopo = Depends(lado_coordenacao)):
    """Edita nome e sala de uma turma pela tela Administracao.

    Turma inexistente -> 404; nome/sala vazios -> 422. Horario nao passa mais
    por aqui (mudou pra PUT /admin/aulas/{id}), entao esta rota nao tem 409.

    editar_turma levanta ValueError tanto pra turma inexistente quanto pra campo
    vazio — distingue pela mensagem ("nao cadastrada" -> 404).
    """
    try:
        gestao_turmas.editar_turma(id_turma, corpo.nome, corpo.sala_id)
    except ValueError as erro:
        if "nao cadastrada" in str(erro):
            raise HTTPException(status_code=404, detail=str(erro))
        raise HTTPException(status_code=422, detail=str(erro))
    return {"id": id_turma}


@app.delete("/admin/turmas/{id_turma}")
def excluir_turma_rota(id_turma: int, escopo: Escopo = Depends(lado_coordenacao)):
    """Exclui uma turma vazia pela tela Administracao.

    Turma com alunos -> 409 (a tela avisa pra mover/excluir os alunos primeiro);
    turma com aula gravada -> 409 com motivo="historico" (nao da' pra esvaziar: o
    historico e' permanente); turma inexistente -> 404. As duas subclasses de
    ValueError vem ANTES no except pra virar 409, nao 404.
    """
    try:
        nome = gestao_turmas.deletar_turma(id_turma)
    except TurmaComAlunos as erro:
        raise HTTPException(
            status_code=409,
            detail={"motivo": "alunos", "nome": erro.nome, "total_alunos": erro.total},
        )
    except TurmaComHistorico as erro:
        raise HTTPException(
            status_code=409,
            detail={"motivo": "historico", "nome": erro.nome, "total_sessoes": erro.total},
        )
    except ValueError as erro:
        raise HTTPException(status_code=404, detail=str(erro))
    return {"id": id_turma, "nome": nome}


# --- Rotas /admin/materias/* ---------------------------------------------------


@app.get("/admin/materias")
@_uma_conexao_por_requisicao
def listar_materias_rota(escopo: Escopo = Depends(qualquer_papel)):
    """Todas as materias pra tela Coordenacao (secao Materias).

    Leitura vem de consultas.py (SELECT mora la'), nao do gestao/ — a escrita
    e' que mora no gestao/materias.py.
    """
    return consultas.listar_materias()


@app.post("/admin/materias", status_code=201)
def criar_materia(corpo: NovaMateria, escopo: Escopo = Depends(lado_coordenacao)):
    """Cadastra uma materia nova. Nome vazio/duplicado ou cor invalida -> 422."""
    try:
        id_materia = gestao_materias.cadastrar_materia(corpo.nome, corpo.cor)
    except ValueError as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    return {"id": id_materia}


@app.put("/admin/materias/{id_materia}")
def editar_materia_rota(id_materia: int, corpo: NovaMateria, escopo: Escopo = Depends(lado_coordenacao)):
    """Renomeia uma materia e define a cor dela.

    Materia inexistente -> 404; nome vazio/duplicado ou cor invalida -> 422.
    editar_materia levanta ValueError nos casos — distingue pela mensagem
    ("nao cadastrada" -> 404), mesmo padrao de editar_turma_rota.

    Substituicao TOTAL: `cor` omitida no corpo limpa a cor da materia.
    """
    try:
        gestao_materias.editar_materia(id_materia, corpo.nome, corpo.cor)
    except ValueError as erro:
        if "nao cadastrada" in str(erro):
            raise HTTPException(status_code=404, detail=str(erro))
        raise HTTPException(status_code=422, detail=str(erro))
    return {"id": id_materia}


@app.delete("/admin/materias/{id_materia}")
def excluir_materia(id_materia: int, escopo: Escopo = Depends(lado_coordenacao)):
    """Exclui uma materia. 409 se ela estiver em uso por alguma aula.

    Ordem dos excepts e' critica: MateriaEmUso e' subclasse de ValueError —
    precisa vir ANTES do except generico pra virar 409, nao 404.
    """
    try:
        nome = gestao_materias.deletar_materia(id_materia)
    except MateriaEmUso as erro:
        raise HTTPException(
            status_code=409, detail={"nome": erro.nome, "total_aulas": erro.total}
        )
    except ValueError as erro:
        raise HTTPException(status_code=404, detail=str(erro))
    return {"id": id_materia, "nome": nome}


# --- Rotas de aulas (grade da turma) -------------------------------------------


@app.get("/admin/turmas/{id_turma}/aulas")
@_uma_conexao_por_requisicao
def listar_aulas_rota(id_turma: int, semana: str | None = None, escopo: Escopo = Depends(qualquer_papel)):
    """Aulas (grade) de uma turma pra tela Coordenacao.

    Turma sem aula devolve lista vazia (nao e' 404): a turma pode existir sem
    grade montada ainda.

    `semana` ("AAAA-MM-DD", default hoje) escolhe de qual ENCONTRO vem plano e
    anexo — ver /turmas/{id}/semana.

    inicializar_banco() antes de ler: desde 13/08/2026 esta consulta traz plano e
    anexo, que nao existem em banco criado antes disso. A API nao migra ao subir.
    """
    exigir_turma_visivel(escopo, id_turma)
    banco.inicializar_banco()
    aulas = consultas.listar_aulas_da_turma(
        id_turma, semana=semana, professor_id=escopo.professor_filtrado
    )
    if escopo.e_professor:
        return aulas
    # Coordenacao e admin escolhem o dono na grade: a resposta traz quem e'.
    aulas = agenda_coordenacao.com_professor(aulas)
    if escopo.e_coordenacao:
        # Plano e anexo sao preparacao do professor; a coordenacao ve a grade
        # so' com horario (decisao de 03/10/2026). O admin continua vendo tudo.
        aulas = [agenda_coordenacao.sem_conteudo_do_professor(aula) for aula in aulas]
    return aulas


@app.post("/admin/turmas/{id_turma}/aulas", status_code=201)
def criar_aula(id_turma: int, corpo: NovaAula, escopo: Escopo = Depends(qualquer_papel)):
    """Cria uma aula na turma. Conflito de sala/dia -> 409; validacao -> 422;
    turma/materia inexistente -> 422 (mensagem no detail).

    Ordem dos excepts e' critica: ConflitoDeHorario e' subclasse de ValueError —
    precisa vir ANTES do except generico pra virar 409, nao 422.
    """
    # Professor so' cria aula em turma onde JA' da' aula: criar numa turma alheia
    # daria a ele os alunos e as fichas dela (a visibilidade de turma vem das
    # aulas). Acesso a turma nova so' pela coordenacao.
    if escopo.e_professor:
        exigir_turma_visivel(escopo, id_turma)
    # Professor vira dono do que cria; coordenacao/admin escolhem (ou deixam sem).
    dono = escopo.usuario_id if escopo.e_professor else corpo.professor_id
    try:
        aula_id = gestao_aulas.cadastrar_aula(
            id_turma,
            corpo.dia_semana,
            corpo.hora_inicio,
            corpo.hora_fim,
            corpo.materia_id,
            professor_id=dono,
        )
    except ConflitoDeHorario as erro:
        raise HTTPException(status_code=409, detail={"nome": erro.nome_conflitante})
    except ProfessorInvalido as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    except ValueError as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    return {"id": aula_id}


@app.put("/admin/aulas/{id_aula}")
def editar_aula_rota(id_aula: int, corpo: NovaAula, escopo: Escopo = Depends(qualquer_papel)):
    """Substitui dia/horario/materia de uma aula. Conflito -> 409; aula
    inexistente -> 404; validacao (dia, hora, materia inexistente) -> 422.

    ATENCAO — PUT aqui e' SUBSTITUICAO TOTAL do recurso, nao merge parcial:
    materia_id OMITIDO no corpo cai no default None do model NovaAula e LIMPA a
    materia da aula. Quem edita so' o horario pela tela precisa REENVIAR o
    materia_id atual junto, senao a aula fica sem materia. Comportamento
    intencional (decisao de 25/07/2026) e coberto por teste
    (test_editar_aula_sem_materia_id_limpa_a_materia) — se um dia virar merge
    parcial, e' mudanca de contrato com o front, nao correcao de bug.
    """
    exigir_aula_editavel(escopo, id_aula)
    # So' coordenacao/admin trocam o dono, e so' quando o campo veio no corpo.
    dono = gestao_aulas.NAO_INFORMADO
    if not escopo.e_professor and "professor_id" in corpo.model_fields_set:
        dono = corpo.professor_id
    try:
        gestao_aulas.editar_aula(
            id_aula,
            corpo.dia_semana,
            corpo.hora_inicio,
            corpo.hora_fim,
            corpo.materia_id,
            professor_id=dono,
        )
    except ConflitoDeHorario as erro:
        raise HTTPException(status_code=409, detail={"nome": erro.nome_conflitante})
    except ProfessorInvalido as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    except ValueError as erro:
        if "aula id" in str(erro) and "nao cadastrada" in str(erro):
            raise HTTPException(status_code=404, detail=str(erro))
        raise HTTPException(status_code=422, detail=str(erro))
    return {"id": id_aula}


@app.delete("/admin/aulas/{id_aula}")
def excluir_aula(id_aula: int, escopo: Escopo = Depends(qualquer_papel)):
    """Exclui uma aula da grade. Aula inexistente -> 404.

    Sessoes que rodaram nessa aula NAO sao apagadas — so' perdem o vinculo
    (aula_id vira NULL, ver gestao/aulas.py). Chamada e engajamento continuam.
    """
    exigir_aula_editavel(escopo, id_aula)
    try:
        gestao_aulas.deletar_aula(id_aula)
    except ValueError as erro:
        raise HTTPException(status_code=404, detail=str(erro))
    return {"id": id_aula}


# --- Agenda da coordenacao (papeis, 03/10/2026) -------------------------------


@app.get("/coordenacao/agenda")
@_uma_conexao_por_requisicao
def agenda_da_coordenacao(
    professor_id: int | None = None,
    turma_id: int | None = None,
    escopo: Escopo = Depends(lado_coordenacao),
):
    """A grade da escola em formato de semana, com filtro por professor e turma.

    So' horario, turma, materia e professor: a coordenacao nao ve plano, anexo,
    conteudo nem sessao (ver gestao/agenda_coordenacao.py).
    """
    return agenda_coordenacao.montar_agenda_da_coordenacao(
        professor_id=professor_id, turma_id=turma_id
    )


@app.get("/coordenacao/professores")
def professores_da_escola(escopo: Escopo = Depends(lado_coordenacao)):
    """Quem pode ser dono de aula (select "Professor" da grade e filtro da agenda)."""
    return agenda_coordenacao.listar_professores()


# --- Plano e anexo da aula (preparacao, na agenda da tela Minhas Aulas) --------
#
# Os dois pertencem a AULA DA GRADE, nao a sessao gravada: sao preparacao,
# existem antes de a camera ligar e valem em toda repeticao semanal daquela aula
# (ver o docstring de gestao/planos.py).


@app.put("/admin/aulas/{id_aula}/plano")
def definir_plano_da_aula(id_aula: int, corpo: PlanoDaAula, data: str | None = None, escopo: Escopo = Depends(lado_professor)):
    """Grava o plano de UM ENCONTRO. Texto vazio LIMPA o plano.

    Aula inexistente -> 404; `data` fora de AAAA-MM-DD -> 422. Sem `data`, o
    encontro da semana corrente — e' o que mantem um cliente antigo funcionando
    (ver o cabecalho de gestao/planos.py).
    """
    exigir_aula_visivel(escopo, id_aula)
    try:
        gestao_planos.definir_plano(id_aula, corpo.texto, data=data)
    except gestao_planos.DataInvalidaError as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro
    except gestao_planos.AulaInexistenteError as erro:
        raise HTTPException(status_code=404, detail=str(erro))
    return {"id": id_aula}


@app.put("/admin/aulas/{id_aula}/anexo")
async def salvar_anexo_da_aula(
    id_aula: int, arquivo: UploadFile = File(...), data: str | None = None,
    escopo: Escopo = Depends(lado_professor),
):
    """Guarda (ou SUBSTITUI) o anexo de UM ENCONTRO. Aula inexistente -> 404;
    arquivo grande demais -> 422.

    PUT e nao POST porque o indice unico em (aula_id, data) permite UM anexo por
    ENCONTRO: enviar outro NO MESMO DIA troca o que estava la', nao acumula.
    Substituicao e' o comportamento certo aqui, nao efeito colateral (ver
    gestao/planos.py). Um dia diferente nao encosta no anterior.

    Sem lista de content-type permitido: o professor pendura o material que ele
    tem — slide, PDF, planilha, foto do livro —, e adivinhar a lista fechada
    barraria o formato legitimo do dia. O que protege aqui e' o TAMANHO. Nada
    executa este arquivo: ele entra como BLOB e sai como download.
    """
    exigir_aula_visivel(escopo, id_aula)
    dados = await arquivo.read()
    if len(dados) > TAMANHO_MAXIMO_ANEXO_AULA_BYTES:
        raise HTTPException(
            status_code=422, detail="o arquivo enviado excede o limite de 10 MB"
        )
    if not dados:
        raise HTTPException(status_code=422, detail="o arquivo enviado esta vazio")

    try:
        gestao_planos.salvar_anexo(
            id_aula, arquivo.filename, arquivo.content_type, dados, data=data
        )
    except gestao_planos.DataInvalidaError as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro
    except gestao_planos.AulaInexistenteError as erro:
        raise HTTPException(status_code=404, detail=str(erro))
    return {"id": id_aula, "nome": arquivo.filename, "tamanho": len(dados)}


@app.put("/admin/aulas/{id_aula}/link")
def salvar_link_da_aula(id_aula: int, corpo: LinkDoMaterial, data: str | None = None, escopo: Escopo = Depends(lado_professor)):
    """Guarda (ou SUBSTITUI) o material de UM ENCONTRO como LINK.

    Aula inexistente -> 404; link invalido ou data fora de AAAA-MM-DD -> 422.
    Substitui o que estava naquele dia, arquivo ou link, pelo mesmo motivo do
    PUT do anexo: e' UM material por encontro.
    """
    exigir_aula_visivel(escopo, id_aula)
    try:
        gestao_planos.salvar_link(id_aula, corpo.url, corpo.nome, data=data)
    except (gestao_planos.LinkInvalidoError, gestao_planos.DataInvalidaError) as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro
    except gestao_planos.AulaInexistenteError as erro:
        raise HTTPException(status_code=404, detail=str(erro)) from erro
    return {"id": id_aula}


# Tipos que o navegador pode RENDERIZAR sem risco de executar codigo. PDF e
# imagens raster nao carregam script; HTML e SVG carregam (SVG aceita
# <script>), por isso ficam de fora — um anexo desses continua baixando mesmo
# com ?inline=1. A lista e' fechada de proposito: o que nao esta' aqui e'
# attachment, que e' o lado seguro do erro.
_TIPOS_QUE_ABREM_INLINE = frozenset(
    {
        "application/pdf",
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
    }
)


@app.get("/admin/aulas/{id_aula}/anexo")
def baixar_anexo_da_aula(
    id_aula: int, inline: bool = False, data: str | None = None,
    escopo: Escopo = Depends(lado_professor),
):
    """Devolve o arquivo anexado a um ENCONTRO. Sem anexo -> 404; material LINK -> 409.

    `data` escolhe o encontro. Sem ela, o da semana corrente e, se aquele dia
    nao tiver anexo, o mais recente da aula — a busca de reserva existe pro link
    sem `?data=` que ja' esta na mao do professor nao virar 404 quando a semana
    vira. Ver buscar_anexo em gestao/planos.py.

    Content-Disposition:

    - attachment (o padrao): manda o navegador BAIXAR o arquivo. O anexo e'
      arquivo qualquer enviado pelo professor, e deixar o navegador renderizar
      um HTML/SVG vindo de upload no dominio da API seria XSS de graca.
    - inline (so' com ?inline=1 E tipo em _TIPOS_QUE_ABREM_INLINE): abre o
      arquivo numa aba, pro professor VER o PDF ou a imagem sem baixar. Tipo
      fora da lista ignora o ?inline=1 e cai no attachment.

    `X-Content-Type-Options: nosniff` fecha a brecha do "MIME sniffing": sem
    ele, um arquivo salvo com tipo image/png mas conteudo HTML poderia ser
    renderizado como pagina. Com ele, o navegador respeita o media_type e nada
    mais.
    """
    exigir_aula_visivel(escopo, id_aula)
    try:
        anexo = gestao_planos.buscar_anexo(id_aula, data=data)
    except gestao_planos.DataInvalidaError as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro
    except gestao_planos.AulaInexistenteError as erro:
        raise HTTPException(status_code=404, detail=str(erro)) from erro
    if anexo is None:
        raise HTTPException(status_code=404, detail="aula sem anexo.")
    if anexo.get("url") is not None:
        # 404 mentiria que nao ha material; ha, so' nao tem bytes pra baixar.
        raise HTTPException(
            status_code=409,
            detail="o material desta aula e' um link; use o endereco",
        )

    tipo = anexo["tipo"] or "application/octet-stream"
    abrir_na_aba = inline and tipo in _TIPOS_QUE_ABREM_INLINE
    disposicao = "inline" if abrir_na_aba else "attachment"
    return Response(
        content=anexo["conteudo"],
        media_type=tipo,
        headers={
            "Content-Disposition": (
                f'{disposicao}; filename="{_nome_do_anexo(anexo["nome"])}"'
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.delete("/admin/aulas/{id_aula}/anexo")
def remover_anexo_da_aula(id_aula: int, data: str | None = None, escopo: Escopo = Depends(lado_professor)):
    """Apaga o anexo de UM ENCONTRO. Encontro sem anexo -> 404.

    Sem `data`, so' o da semana corrente — nunca os outros encontros. Um DELETE
    sem data apagaria o semestre inteiro de material por causa de um clique.
    """
    exigir_aula_visivel(escopo, id_aula)
    try:
        apagou = gestao_planos.remover_anexo(id_aula, data=data)
    except gestao_planos.DataInvalidaError as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro
    except gestao_planos.AulaInexistenteError as erro:
        raise HTTPException(status_code=404, detail=str(erro)) from erro
    if not apagou:
        raise HTTPException(status_code=404, detail="aula sem anexo.")
    return {"id": id_aula}


# --- Rotas de lembretes --------------------------------------------------------
#
# Recados soltos do professor na tela Minhas Aulas. Sem turma, sem prioridade e
# sem categoria de proposito — ver o comentario da tabela em banco.py.
#
# ATENCAO na ordem dos excepts destas rotas: TextoVazioError e
# LembreteInexistenteError sao as duas subclasses de ValueError. Um `except
# ValueError` generico antes do especifico transformaria o 404 em 422 — mesma
# armadilha ja documentada em criar_aula acima.


@app.get("/lembretes")
@_uma_conexao_por_requisicao
def listar_lembretes(escopo: Escopo = Depends(qualquer_papel)):
    """Todos os lembretes: abertos primeiro, mais recentes no topo."""
    return gestao_lembretes.listar(escopo=escopo)


@app.post("/lembretes", status_code=201)
def criar_lembrete(corpo: NovoLembrete, escopo: Escopo = Depends(qualquer_papel)):
    """Cria um lembrete. Texto em branco -> 422 (o model ja barra antes daqui)."""
    try:
        lembrete_id = gestao_lembretes.criar(
            corpo.texto, corpo.data, professor_id=escopo.usuario_id
        )
    except gestao_lembretes.TextoVazioError as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    return {"id": lembrete_id}


@app.patch("/lembretes/{lembrete_id}")
def editar_lembrete(lembrete_id: int, corpo: LembreteEditado, escopo: Escopo = Depends(qualquer_papel)):
    """Altera SO' os campos enviados. Lembrete inexistente -> 404; texto em
    branco -> 422.

    PATCH e nao PUT porque a acao dominante da tela e' marcar como feito, que
    manda um campo so'. O `model_fields_set` distingue "nao mandou data" de
    "mandou data: null": o primeiro mantem a data que estava, o segundo APAGA.
    Sem essa distincao, marcar como feito limparia o prazo do lembrete — o
    Pydantic entrega None nos dois casos.
    """
    exigir_do_criador(escopo, "lembretes", lembrete_id, f"lembrete {lembrete_id} nao existe.")
    data = (
        corpo.data
        if "data" in corpo.model_fields_set
        else gestao_lembretes.NAO_INFORMADO
    )
    try:
        gestao_lembretes.atualizar(
            lembrete_id, texto=corpo.texto, data=data, feito=corpo.feito
        )
    except gestao_lembretes.LembreteInexistenteError as erro:
        raise HTTPException(status_code=404, detail=str(erro))
    except gestao_lembretes.TextoVazioError as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    return {"id": lembrete_id}


@app.delete("/lembretes/{lembrete_id}")
def excluir_lembrete(lembrete_id: int, escopo: Escopo = Depends(qualquer_papel)):
    """Apaga o lembrete. Lembrete inexistente -> 404."""
    exigir_do_criador(escopo, "lembretes", lembrete_id, f"lembrete {lembrete_id} nao existe.")
    if not gestao_lembretes.remover(lembrete_id):
        raise HTTPException(status_code=404, detail=f"lembrete {lembrete_id} nao existe.")
    return {"id": lembrete_id}


# --- Rotas /camera/* -----------------------------------------------------------
#
# Casca fina: nenhuma logica de processo aqui, tudo delega pra camera_control
# (Task 5), que sobe/derruba cupcam.main como processo filho e le o estado que
# ele escreve. Protegidas so' pela chave de API global (dependencies=[Depends
# (exigir_chave)] no FastAPI(...) acima) — sem trava adicional por rota.


@app.get("/camera/modos")
def modos_camera():
    """Modos disponiveis, com rotulo e resumo — alimenta os cartoes da tela.

    Vem do backend em vez de ficar escrito no frontend pra a descricao nunca
    divergir do que a captura realmente faz (a fonte e' cupcam/modos.py).
    """
    return {
        "padrao": modos.PADRAO,
        "modos": [
            {
                "id": modo,
                **modos.DESCRICOES[modo],
                "cor": modos.CORES[modo],
                "mede_atencao": modos.grava_engajamento(modo),
            }
            for modo in modos.MODOS
        ],
    }


@app.post("/camera/rosto")
async def calcular_rosto(foto: UploadFile = File(...)):
    """Calcula embedding + miniatura de uma foto. NAO grava nada.

    Mora sob /camera/ porque so' o notebook tem insightface (o Render instala
    requirements-nuvem.txt, sem ele): o site manda a foto pra ca', recebe o
    rosto pronto e grava na nuvem por POST/PUT /admin/alunos com a chave da
    nuvem. A chave da camera continua sem abrir o banco — esta rota devolve
    numeros derivados da foto que o proprio chamador enviou.
    """
    embedding, thumb = await _processar_foto_enviada(foto)
    return {
        "embedding": base64.b64encode(embedding).decode("ascii"),
        "thumb": base64.b64encode(thumb).decode("ascii"),
    }


@app.post("/camera/ligar")
def ligar_camera(corpo: LigarCamera = LigarCamera()):
    """Liga a captura (dispara cupcam.main como processo filho). 409 se ja rodando.

    Corpo opcional: {"turma_id": N} forca aquela turma; ausente/None = automatico.
    {"modo": "descanso"} sobe ja naquele modo; ausente/None = padrao (Aula).
    """
    if corpo.modo is not None and not modos.valido(corpo.modo):
        raise HTTPException(status_code=422, detail=f"modo desconhecido: {corpo.modo}")
    try:
        return camera_control.ligar(
            turma_id=corpo.turma_id,
            modo=corpo.modo,
            audio=corpo.audio,
            professor_id=corpo.professor_id,
        )
    except CameraJaRodando:
        raise HTTPException(status_code=409, detail="uma camera ja esta em execucao")


@app.post("/camera/modo")
def trocar_modo_camera(corpo: ModoCamera):
    """Troca o modo com a camera rodando (ver cupcam/modos.py).

    Escreve um comando que o main le no proximo ciclo de agregacao, entao a
    troca leva alguns segundos pra valer — o app confirma pelo polling do
    /camera/estado, que devolve o modo em vigor de verdade.

    Aceita mesmo com a camera parada: o comando fica gravado, e como Ligar
    limpa o arquivo, ele simplesmente nao terá efeito. Recusar aqui exigiria
    checar estado que muda no instante seguinte, sem ganho real.
    """
    try:
        modo = comando_modo.escrever_modo(corpo.modo)
    except ValueError as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    return {"modo": modo, "aplicando": True}


@app.get("/camera/audio")
def estado_do_audio():
    """Se o microfone esta ligado. Alimenta o aviso "gravando audio" na tela.

    Sem aviso visivel seria gravacao silenciosa de uma sala com menores — por
    isso o app precisa desta rota, nao so' do POST.
    """
    return {"ativo": ler_comando_audio(COMANDO_AUDIO_PATH)}


@app.post("/camera/audio")
def trocar_audio(corpo: ComandoAudio):
    """Liga/desliga a gravacao de audio da aula.

    O main le este comando uma vez por ciclo de agregacao, entao a troca leva
    alguns segundos pra valer — o app confirma pelo GET.
    """
    return {"ativo": escrever_comando_audio(corpo.ativo, COMANDO_AUDIO_PATH)}


@app.post("/camera/lousa/capturar", status_code=202)
def capturar_lousa():
    """Pede a captura do quadro. O botao "Capturar" e o "Ler de novo" batem aqui.

    202 e nao 200: a foto ainda NAO existe quando esta rota responde. Quem
    captura e' o processo da camera, que le o pedido no proximo ciclo (~1s) — a
    tela busca a lousa nova pelo GET logo depois.

    Recusa fora do modo Lousa (409) em vez de aceitar em silencio: guardar
    frame de video e' excecao autorizada SO' nesse modo (ver CLAUDE.md,
    Privacidade), e um pedido aceito que nunca vira foto deixaria o professor
    esperando por uma imagem que nao vem.

    Sem camera rodando nao ha quem atenda: 409 tambem, com o motivo, em vez de
    escrever um pedido que ficaria pendurado ate' o proximo Ligar.
    """
    estado = camera_control.ler_estado()
    if not estado.get("rodando"):
        raise HTTPException(
            status_code=409,
            detail="a camera precisa estar ligada para capturar o quadro.",
        )

    # O modo vem do ESTADO que a captura escreve, nao do arquivo de comando: o
    # comando e' o que foi pedido, e o estado e' o que esta valendo de verdade.
    # Entre um e outro ha ate' um ciclo de diferenca, e e' justamente nessa
    # janela que uma foto sairia num modo em que ela nao e' autorizada.
    modo_em_vigor = estado.get("modo", modos.PADRAO)
    if modo_em_vigor != modos.LOUSA:
        raise HTTPException(
            status_code=409,
            detail=(
                "o quadro so' e' guardado no modo Lousa; a camera esta em "
                f"'{modo_em_vigor}'."
            ),
        )

    return {"pedido": comando_lousa.pedir_captura(), "capturando": True}


@app.get("/sessoes/{sessao_id}/lousas")
@_uma_conexao_por_requisicao
def lousas_da_sessao(sessao_id: int, tarefas: BackgroundTasks, escopo: Escopo = Depends(lado_professor)):
    """Lousas da aula, com o texto ja lido de cada quadro.

    Responde IMEDIATAMENTE com o estado atual e agenda a leitura do que estiver
    pendente pra depois da resposta. A tela mostra 'lendo' e busca de novo em
    alguns segundos.

    A primeira versao lia dentro desta rota, e o uso real em 04/08/2026 mostrou
    o custo: com quatro quadros pendentes a requisicao segurava por dezenas de
    segundos, o botao ficava preso em "Capturando…", as fotos nao apareciam no
    painel e o Cup AI ficava lento disputando as mesmas threads.

    Sem imagem no corpo — cada JPEG vem pela rota propria abaixo. Uma aula com
    varias capturas devolveria megabytes de base64 num JSON que a tela nem
    usaria assim.

    Nunca 404: aula sem lousa nenhuma devolve lista vazia, que e' a resposta
    correta pra "quais quadros foram guardados nesta aula?".
    """
    exigir_sessao_visivel(escopo, sessao_id)
    lousas = banco.listar_lousas_da_sessao(sessao_id)
    if any(l["estado"] == banco.ESTADO_LOUSA_LENDO for l in lousas):
        tarefas.add_task(lousa_ia.ler_lousas_pendentes, sessao_id)
    return {"lousas": lousas}


@app.get("/sessoes/{sessao_id}/lousas/{lousa_id}/imagem")
def imagem_da_lousa(sessao_id: int, lousa_id: int, escopo: Escopo = Depends(lado_professor)):
    """Devolve o JPEG do quadro. 404 se a lousa nao existe ou nao e' dessa aula.

    A conferencia de `sessao_id` nao e' redundante: sem ela, a rota viraria um
    jeito de varrer TODAS as imagens do banco por id sequencial, sem passar
    pela aula. Com a checagem, so' quem sabe a aula chega na imagem dela.
    """
    exigir_sessao_visivel(escopo, sessao_id)
    lousa = banco.buscar_lousa(lousa_id)
    if lousa is None or lousa["sessao_id"] != sessao_id:
        raise HTTPException(
            status_code=404, detail=f"lousa {lousa_id} nao existe nesta sessao."
        )
    return Response(
        content=lousa["imagem"],
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=30"},
    )


@app.get("/sessoes/{sessao_id}/transcricao")
@_uma_conexao_por_requisicao
def transcricao_da_sessao(sessao_id: int, escopo: Escopo = Depends(lado_professor)):
    """Transcricao da aula. 404 quando a aula nao teve audio gravado.

    E' do PROFESSOR: nenhuma tela de coordenacao consome esta rota. Transcricao
    de fala e' exatamente o dado que uma direcao usaria pra avaliar desempenho
    docente, o que o CLAUDE.md proibe.
    """
    exigir_transcricao_visivel(escopo, sessao_id)
    resultado = consultas.montar_transcricao_da_sessao(sessao_id)
    if resultado is None:
        raise HTTPException(
            status_code=404, detail=f"sessao {sessao_id} nao tem transcricao"
        )
    return resultado


@app.post("/sessoes/{sessao_id}/chat")
def conversar_sobre_a_sessao(sessao_id: int, corpo: PerguntaDoChat, escopo: Escopo = Depends(lado_professor)):
    """Responde a pergunta do professor sobre aquela aula.

    503 sem chave de API: nao e' bug do servidor, e' capacidade nao configurada —
    e o resto do app funciona sem ela.
    """
    exigir_transcricao_visivel(escopo, sessao_id)
    aula = consultas.montar_transcricao_da_sessao(sessao_id)
    if aula is None:
        raise HTTPException(
            status_code=404, detail=f"sessao {sessao_id} nao tem transcricao"
        )
    if not chat_ia.chave_configurada():
        raise HTTPException(
            status_code=503,
            detail="assistente não configurado: falta a chave de API no servidor",
        )

    try:
        return chat_ia.responder(
            pergunta=corpo.pergunta,
            transcricao=aula["texto"],
            turma=aula["turma"],
            materia=aula["materia"],
            data=aula["data"],
        )
    except chat_ia.ErroDeChat as erro:
        raise HTTPException(status_code=502, detail=str(erro)) from erro


@app.post("/sessoes/{sessao_id}/transcricao/reprocessar")
def reprocessar_transcricao(sessao_id: int, escopo: Escopo = Depends(lado_professor)):
    """Tenta transcrever de novo o audio de uma aula.

    Existe porque uma falha transitoria (modelo nao baixado, disco cheio) nao
    pode custar a aula: o WAV e' preservado justamente pra isto, e sem esta rota
    a unica saida seria rodar comando no terminal.

    409 apenas quando a transcricao esta rodando DENTRO do prazo. Uma orfa
    vencida e' aceita de proposito — e' exatamente o caso em que a tela oferece
    o botao, e recusa-la faria o botao nunca funcionar.
    """
    # O ULTIMO trecho: uma aula pode ter varios periodos de gravacao (o professor
    # desligou e religou o microfone), e `buscar_transcricao_da_sessao` mostra a
    # transcricao mais recente — reprocessar precisa bater com o que a tela exibe.
    exigir_transcricao_visivel(escopo, sessao_id)
    caminhos = listar_wavs_da_sessao(sessao_id, AUDIO_DIR)
    if not caminhos:
        raise HTTPException(
            status_code=404,
            detail=f"sessao {sessao_id} nao tem audio guardado para reprocessar",
        )
    caminho = caminhos[-1]

    atual = consultas.montar_transcricao_da_sessao(sessao_id)
    if atual is not None and atual["estado"] == ESTADO_TRANSCREVENDO:
        raise HTTPException(
            status_code=409, detail="esta aula ja esta sendo transcrita"
        )

    # Import TARDIO de proposito: cupcam.main importa de cupcam.web
    # (comando_modo, estado_camera), entao trazer main pro topo deste arquivo
    # fecharia um ciclo de import.
    from cupcam.main import disparar_pos_sessao

    disparar_pos_sessao(sessao_id, caminho)
    return {"reprocessando": True}


@app.get("/sessoes/{sessao_id}/audio")
def audio_da_sessao(sessao_id: int, escopo: Escopo = Depends(lado_professor)):
    """Serve o WAV da aula, quando ele ainda existe.

    Existe pro professor escutar e conferir contra o texto. O audio so' fica no
    disco quando a transcricao falhou, ou com CUPCAM_MANTER_AUDIO=1 — no fluxo
    normal ele e' apagado assim que a transcricao sai.

    O caminho e' montado de sessao_id, ja validado como int pelo FastAPI: nao ha
    string do cliente entrando aqui, entao nao ha como pedir outro arquivo.
    """
    exigir_transcricao_visivel(escopo, sessao_id)
    caminhos = listar_wavs_da_sessao(sessao_id, AUDIO_DIR)
    if not caminhos:
        raise HTTPException(status_code=404, detail=f"sessao {sessao_id} nao tem audio")
    # Ultimo trecho, pelo mesmo motivo da rota de reprocessar: e' o que
    # corresponde a transcricao que a tela esta mostrando.
    return FileResponse(caminhos[-1], media_type="audio/wav")


@app.delete("/sessoes/{sessao_id}/audio")
def excluir_audio_da_sessao(sessao_id: int, escopo: Escopo = Depends(lado_professor)):
    """Apaga o audio da aula a pedido do professor. Devolve quantos arquivos sairam.

    Existe porque a retencao temporaria (RETENCAO_AUDIO_DIAS) segura o WAV por
    alguns dias pro professor conferir — e ele precisa poder encerrar isso antes
    do prazo, sem esperar a varredura. Gravacao de sala de aula e' o tipo de dado
    em que "quero isto fora do disco agora" nao pode depender de um cron.

    Apaga TODOS os trechos da sessao, nao so' o ultimo: com o microfone religado
    no meio da aula ha varios WAVs, e o professor pediu pra excluir o audio DA
    AULA. Deixar trechos anteriores seria apagar menos do que ele mandou.

    NAO toca na transcricao: o texto e' o registro da aula dele, o audio e' so'
    insumo de conferencia. Quem quiser o texto fora usa a expiracao dos 60 dias.
    """
    exigir_transcricao_visivel(escopo, sessao_id)
    if not listar_wavs_da_sessao(sessao_id, AUDIO_DIR):
        raise HTTPException(status_code=404, detail=f"sessao {sessao_id} nao tem audio")

    apagados = apagar_wavs_da_sessao(sessao_id, AUDIO_DIR)
    if not apagados:
        # Achou arquivo mas nao conseguiu apagar nenhum (travado por outro
        # processo, permissao): a tela nao pode dizer "excluido" nesse caso.
        raise HTTPException(
            status_code=500, detail="nao foi possivel apagar o audio desta aula"
        )
    return {"apagados": apagados}


@app.post("/camera/desligar")
def desligar_camera():
    """Para a captura limpo. Idempotente: sem nada rodando, so' confirma."""
    return camera_control.desligar()


@app.get("/camera/estado")
def estado_camera():
    """Estado ao vivo da captura pro app (tela de Camera + card de aula ao vivo)."""
    return camera_control.ler_estado()


# --- Rotas do Cup AI (conversas + configuracao) --------------------------------
#
# Casca fina, mesmo padrao do resto do arquivo: cada rota delega pra
# cupcam/ia/conversas.py (CRUD), cupcam/ia/preferencias.py (modelo escolhido) ou
# cupcam/ia/chat.py (chamada ao Gemini). Protegidas so' pela chave de API global
# (dependencies=[Depends(exigir_chave)] no FastAPI(...) la' em cima).


@app.get("/ia/conversas")
@_uma_conexao_por_requisicao
def listar_conversas_do_assistente(escopo: Escopo = Depends(qualquer_papel)):
    """Conversas do professor, da mais recente pra mais antiga."""
    return ia_conversas.listar_conversas(escopo=escopo)


@app.post("/ia/conversas")
def criar_conversa_do_assistente(corpo: NovaConversa, escopo: Escopo = Depends(qualquer_papel)):
    """Cria a conversa. O titulo sai da primeira pergunta, cortado."""
    conversa_id = ia_conversas.criar_conversa(
        corpo.primeira_pergunta, professor_id=escopo.usuario_id
    )
    return ia_conversas.buscar_conversa(conversa_id)


@app.get("/ia/conversas/{conversa_id}")
@_uma_conexao_por_requisicao
def buscar_conversa_do_assistente(conversa_id: int, escopo: Escopo = Depends(qualquer_papel)):
    """Conversa com as mensagens em ordem cronologica. 404 se nao existir."""
    exigir_do_criador(escopo, "conversas", conversa_id, f"conversa {conversa_id} nao existe")
    conversa = ia_conversas.buscar_conversa(conversa_id)
    if conversa is None:
        raise HTTPException(status_code=404, detail=f"conversa {conversa_id} nao existe")
    return conversa


@app.delete("/ia/conversas/{conversa_id}")
def apagar_conversa_do_assistente(conversa_id: int, escopo: Escopo = Depends(qualquer_papel)):
    """Apaga a conversa e as mensagens dela. 404 se nao existir."""
    exigir_do_criador(escopo, "conversas", conversa_id, f"conversa {conversa_id} nao existe")
    if not ia_conversas.apagar_conversa(conversa_id):
        raise HTTPException(status_code=404, detail=f"conversa {conversa_id} nao existe")
    return {"apagada": True}


@app.post("/ia/conversas/{conversa_id}/perguntar")
async def perguntar_ao_assistente(
    conversa_id: int,
    pergunta: str = Form(...),
    sessao_ids: str = Form(default=""),
    anexos: list[UploadFile] = File(default=[]),
    escopo: Escopo = Depends(qualquer_papel),
):
    """Pergunta do professor: grava, consulta o modelo e grava a resposta.

    `sessao_ids` e' uma lista separada por virgula. A tela manda so' o ID — o
    TEXTO da transcricao e' lido aqui, no servidor, e nunca trafega pelo
    navegador.

    503 sem chave: capacidade nao configurada, nao bug — o resto do app funciona.
    """
    exigir_do_criador(escopo, "conversas", conversa_id, f"conversa {conversa_id} nao existe")
    if ia_conversas.buscar_conversa(conversa_id) is None:
        raise HTTPException(status_code=404, detail=f"conversa {conversa_id} nao existe")

    if not chat_ia.chave_configurada():
        raise HTTPException(
            status_code=503,
            detail="assistente não configurado: falta a chave de API no servidor",
        )

    aulas = []
    for bruto in (sessao_ids or "").split(","):
        bruto = bruto.strip()
        if not bruto:
            continue
        try:
            sessao_id = int(bruto)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"sessao invalida: {bruto!r}")

        # Papeis: a transcricao e' do professor dono da sessao e do admin; a
        # coordenacao nunca (ver escopo.pode_ver_transcricao).
        exigir_transcricao_visivel(escopo, sessao_id)
        aula = consultas.montar_transcricao_da_sessao(sessao_id)
        if aula is None:
            raise HTTPException(
                status_code=400, detail=f"sessao {sessao_id} nao tem transcricao"
            )
        aulas.append(aula)

    arquivos = []
    for anexo in anexos:
        dados = await anexo.read()
        if len(dados) > TAMANHO_MAXIMO_ANEXO_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"{anexo.filename} passa de {TAMANHO_MAXIMO_ANEXO_BYTES // (1024 * 1024)} MB",
            )
        arquivos.append(
            {
                "nome": anexo.filename,
                "tipo_mime": anexo.content_type or "application/octet-stream",
                "dados": dados,
            }
        )

    # Rotulos do que foi anexado, pro professor ver na propria mensagem ao
    # reabrir a conversa depois. So' o rotulo: o arquivo em si nunca e' gravado.
    rotulos = []
    for aula in aulas:
        # `data` vem como "AAAA-MM-DD HH:MM:SS" (iniciada_em da sessao). O
        # rotulo usa DD/MM, igual ao chip que a tela mostra ao anexar.
        dia = str(aula.get("data") or "").split(" ")[0]
        partes = dia.split("-")
        curta = f"{partes[2]}/{partes[1]}" if len(partes) == 3 else dia
        rotulos.append(
            f"Aula {curta} · {aula['materia']}" if aula.get("materia") else f"Aula {curta}"
        )
    rotulos.extend(arquivo["nome"] for arquivo in arquivos if arquivo["nome"])

    ia_conversas.adicionar_mensagem(conversa_id, "professor", pergunta, anexos=rotulos)

    # Anexos sobrevivem ate' a confirmacao. O portao separa a acao em DUAS
    # mensagens ("vou cadastrar..." / "ok"), e ate' 04/08/2026 a segunda chegava
    # sem arquivo nenhum: o professor anexava a foto, confirmava, e a ferramenta
    # recusava dizendo que os arquivos nao estavam anexados.
    #
    # Sempre em memoria, nunca em disco — ver cupcam/ia/anexos_pendentes.py.
    if arquivos:
        anexos_pendentes.guardar(conversa_id, arquivos)
    arquivos_da_vez = arquivos or anexos_pendentes.recuperar(conversa_id)

    try:
        # O escopo vale pras ferramentas que o modelo chamar dentro da resposta:
        # quais ele recebe e o que cada uma enxerga (gestao/escopo.py).
        with escopo_da_conta.usando(escopo):
            resultado = chat_ia.responder_na_conversa(
                pergunta=pergunta,
                historico=ia_conversas.historico_para_prompt(conversa_id),
                aulas=aulas,
                arquivos=arquivos_da_vez,
            )
    except chat_ia.ErroDeChat as erro:
        # A pergunta ja esta gravada de proposito: o professor nao perde o que
        # escreveu por causa de uma falha de rede.
        raise HTTPException(status_code=502, detail=str(erro)) from erro

    # Gravou de verdade -> os pendentes cumpriram seu papel e saem da memoria.
    # Manter a foto depois disso faria um "cadastre a Maria" seguinte
    # reaproveitar a imagem do aluno anterior.
    #
    # So' ESCRITA limpa, nunca leitura. A primeira versao limpava em qualquer
    # acao com ok=true, e o proprio fluxo do cadastro a derrubava: antes de
    # propor, o modelo chama buscar_aluno pra checar o RA duplicado, e aquele
    # ok=true jogava a foto fora ANTES da confirmacao chegar. O sintoma era
    # identico ao bug original — "nao ha nenhum anexo chamado X nesta mensagem".
    if any(
        acao.get("ferramenta") in ferramentas_ia.FERRAMENTAS_QUE_ESCREVEM
        and acao.get("resultado", {}).get("ok")
        for acao in resultado.get("acoes", [])
    ):
        anexos_pendentes.limpar(conversa_id)

    # A resposta que montou uma lista de exercicios guarda o id dela: e' o que
    # faz o cartao da lista reaparecer quando o professor reabre a conversa.
    # A ferramenta nao sabe em que conversa esta' (executar() nao recebe esse
    # contexto), entao quem liga as duas coisas e' esta rota.
    lista_id = next(
        (
            acao["resultado"].get("lista_id")
            for acao in reversed(resultado.get("acoes", []))
            if acao.get("ferramenta") == "montar_lista_de_exercicios"
            and acao.get("resultado", {}).get("ok")
        ),
        None,
    )
    if lista_id is not None:
        listas_exercicios.vincular_a_conversa(lista_id, conversa_id)
    # Mesmo desenho da lista: a ferramenta nao sabe a conversa, a rota liga.
    # Todos os planos salvos nesta resposta (um pedido pode salvar em mais de
    # uma chamada, ex.: professor pediu ajuste de uma turma so').
    plano_ids = [
        plano_id
        for acao in resultado.get("acoes", [])
        if acao.get("ferramenta") == "salvar_planos_de_aula"
        and acao.get("resultado", {}).get("ok")
        for plano_id in acao["resultado"].get("plano_ids", [])
    ]
    if plano_ids:
        planos_de_aula.vincular_a_conversa(plano_ids, conversa_id)
    ia_conversas.adicionar_mensagem(
        conversa_id, "assistente", resultado["resposta"], lista_exercicios_id=lista_id,
        plano_de_aula_ids=plano_ids or None,
    )
    return resultado


@app.get("/ia/config")
def ler_configuracao_da_ia(escopo: Escopo = Depends(qualquer_papel)):
    """Modelo ativo, lista curada e se ha chave no servidor."""
    return {
        "modelo": ia_preferencias.ler_modelo(),
        "modelos": ia_modelos.MODELOS,
        "chave_configurada": chat_ia.chave_configurada(),
    }


@app.put("/ia/config")
def trocar_modelo_da_ia(corpo: TrocaDeModelo, escopo: Escopo = Depends(so_admin)):
    """Troca o modelo. Vale na proxima pergunta, sem reiniciar a API."""
    try:
        ia_preferencias.gravar_modelo(corpo.modelo)
    except ValueError as erro:
        raise HTTPException(status_code=400, detail=str(erro)) from erro
    return {"modelo": corpo.modelo}


# Limites da edicao manual. Mesmos valores de cupcam/ia/conteudo.py: entrada do
# professor tambem e' entrada, e o registro NAO expira — um campo gigante ficaria
# no banco pra sempre e a tela o renderiza inteiro.
LIMITE_DE_TEXTO_DO_CONTEUDO = 20_000
LIMITE_DE_TOPICOS = 30


class ConteudoEditado(BaseModel):
    """Corpo do PUT do conteudo da aula."""

    topicos: list[str] = Field(default_factory=list, max_length=LIMITE_DE_TOPICOS)
    resumo: str = Field(default="", max_length=LIMITE_DE_TEXTO_DO_CONTEUDO)
    ate_onde: str = Field(default="", max_length=LIMITE_DE_TEXTO_DO_CONTEUDO)


@app.get("/sessoes/{sessao_id}/conteudo")
@_uma_conexao_por_requisicao
def conteudo_da_aula(sessao_id: int, escopo: Escopo = Depends(lado_professor)):
    """O que foi ensinado nesta aula: topicos, resumo e ate onde a aula foi.

    404 quando ainda nao ha registro — inclui a sessao que nao existe e a aula
    cujo pos-sessao ainda nao rodou. A tela trata os dois igual: nao ha o que
    mostrar.
    """
    exigir_sessao_visivel(escopo, sessao_id)
    registro = banco.buscar_conteudo_da_sessao(sessao_id)
    if registro is None:
        raise HTTPException(
            status_code=404, detail=f"sessao {sessao_id} ainda nao tem conteudo registrado"
        )
    return registro


@app.get("/sessoes/{sessao_id}/diario")
@_uma_conexao_por_requisicao
def diario_da_aula(sessao_id: int, escopo: Escopo = Depends(lado_professor)):
    """Diario de classe da aula: conteudo + presenca, pronto pra copiar.

    404 so' quando a sessao nao existe. Aula SEM conteudo registrado devolve 200
    com o diario montado assim mesmo — a presenca sozinha ja e' o que a escola
    cobra todo dia, e um diario sem conteudo e' melhor que nenhum.

    Nao chama a IA: o conteudo ja foi gerado no encerramento da aula, e este
    texto e' formatacao pura do que esta no banco.
    """
    exigir_sessao_visivel(escopo, sessao_id)
    resultado = consultas.montar_diario_da_sessao(sessao_id)
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"sessao {sessao_id} nao encontrada")
    return resultado


@app.get("/semana")
@_uma_conexao_por_requisicao
def preparacao_da_semana(turma_id: int | None = None, data: str | None = None, escopo: Escopo = Depends(lado_professor)):
    """Feature F12: o que me espera nesta semana.

    Junta grade, plano, anexos, lembretes e os eventos da agenda numa tela so'.
    `turma_id` opcional filtra uma turma; sem ele traz todas — e' a visao de
    quem da' aula em varias.

    `data` e' qualquer dia da semana desejada (default: hoje). A semana comeca
    na SEGUNDA: quem abre no domingo a noite quer ver a semana que COMECA.
    """
    referencia = None
    if data:
        try:
            referencia = datetime.date.fromisoformat(data)
        except ValueError:
            raise HTTPException(
                status_code=422, detail="data precisa estar no formato AAAA-MM-DD"
            ) from None
    return gestao_semana.montar_semana(
        turma_id=turma_id, referencia=referencia, escopo=escopo
    )


# --- Agenda: eventos com DATA ------------------------------------------------
#
# A tabela `aulas` guarda dia da semana, nunca data: e' uma grade que se repete.
# Estas rotas sao a camada que faz cada semana ter a sua propria historia — ver
# o cabecalho de gestao/agenda.py.


@app.get("/agenda")
@_uma_conexao_por_requisicao
def listar_agenda(
    inicio: str, fim: str, turma_id: int | None = None, incluir_pessoais: bool = True,
    escopo: Escopo = Depends(qualquer_papel),
):
    """Eventos entre `inicio` e `fim` (inclusive), em ordem de data.

    Por PERIODO e nao por dia, de proposito: contra o Turso cada comando custa
    ~1,8s, e sete consultas pra desenhar uma semana seriam 12s de espera.

    `incluir_pessoais` traz junto os eventos sem turma.
    """
    try:
        return gestao_agenda.listar_eventos(
            inicio, fim, turma_id=turma_id, incluir_pessoais=incluir_pessoais,
            escopo=escopo,
        )
    except gestao_agenda.ErroDeAgenda as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro


@app.post("/agenda/eventos", status_code=201)
def criar_evento_da_agenda(corpo: EventoDaAgenda, escopo: Escopo = Depends(qualquer_papel)):
    """Cria um evento. Validacao -> 422 com a mensagem no detail."""
    try:
        evento_id = gestao_agenda.criar_evento(
            corpo.data,
            corpo.tipo,
            corpo.titulo,
            turma_id=corpo.turma_id,
            aula_id=corpo.aula_id,
            descricao=corpo.descricao,
            professor_id=escopo.usuario_id,
        )
    except gestao_agenda.ErroDeAgenda as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro
    return {"id": evento_id}


@app.put("/agenda/eventos/{evento_id}")
def editar_evento_da_agenda(evento_id: int, corpo: EventoDaAgenda, escopo: Escopo = Depends(qualquer_papel)):
    """Substitui os campos do evento. Inexistente -> 404.

    Substituicao TOTAL, como os outros PUT do projeto: omitir um campo o limpa.
    """
    exigir_do_criador(escopo, "agenda_eventos", evento_id, f"evento {evento_id} nao encontrado")
    try:
        achou = gestao_agenda.editar_evento(
            evento_id,
            corpo.data,
            corpo.tipo,
            corpo.titulo,
            turma_id=corpo.turma_id,
            aula_id=corpo.aula_id,
            descricao=corpo.descricao,
        )
    except gestao_agenda.ErroDeAgenda as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro
    if not achou:
        raise HTTPException(
            status_code=404, detail=f"evento {evento_id} nao encontrado"
        )
    return {"ok": True}


@app.delete("/agenda/eventos/{evento_id}")
def apagar_evento_da_agenda(evento_id: int, escopo: Escopo = Depends(qualquer_papel)):
    """Apaga o evento e os anexos dele. Inexistente -> 404."""
    exigir_do_criador(escopo, "agenda_eventos", evento_id, f"evento {evento_id} nao encontrado")
    if not gestao_agenda.apagar_evento(evento_id):
        raise HTTPException(
            status_code=404, detail=f"evento {evento_id} nao encontrado"
        )
    return {"ok": True}


@app.post("/agenda/eventos/{evento_id}/anexos", status_code=201)
async def anexar_na_agenda(evento_id: int, arquivo: UploadFile = File(...), escopo: Escopo = Depends(qualquer_papel)):
    """Anexa um arquivo ao evento. Evento inexistente -> 404.

    O arquivo vira BLOB no SQLite e nunca toca o disco — mesma forma do anexo
    da aula (ver salvar_anexo_da_aula). O limite de tamanho e' o do corpo da
    requisicao, aplicado pelo middleware.
    """
    exigir_do_criador(escopo, "agenda_eventos", evento_id, f"evento {evento_id} nao encontrado")
    if gestao_agenda.buscar_evento(evento_id) is None:
        raise HTTPException(
            status_code=404, detail=f"evento {evento_id} nao encontrado"
        )

    conteudo = await arquivo.read()
    if not conteudo:
        raise HTTPException(status_code=422, detail="arquivo vazio")

    with banco.get_connection() as conn:
        cursor = conn.execute(
            """INSERT INTO agenda_anexos
                   (evento_id, nome, tipo, tamanho, conteudo, enviado_em)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                evento_id,
                arquivo.filename or NOME_PADRAO_DO_ANEXO,
                arquivo.content_type or "application/octet-stream",
                len(conteudo),
                conteudo,
                datetime.datetime.now().isoformat(timespec="seconds"),
            ),
        )
    return {"id": cursor.lastrowid, "tamanho": len(conteudo)}


@app.post("/agenda/eventos/{evento_id}/links", status_code=201)
def anexar_link_na_agenda(evento_id: int, corpo: LinkDoAnexo, escopo: Escopo = Depends(qualquer_papel)):
    """Anexa um LINK ao evento. Evento inexistente -> 404, link invalido -> 422.

    Rota separada do upload de arquivo de proposito: uma recebe multipart e a
    outra JSON, e juntar as duas num endpoint so' obrigaria a tela a montar um
    multipart pra mandar uma string.
    """
    exigir_do_criador(escopo, "agenda_eventos", evento_id, f"evento {evento_id} nao encontrado")
    try:
        anexo_id = gestao_agenda.anexar_link(evento_id, corpo.url, corpo.nome)
    except gestao_agenda.ErroDeAgenda as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro

    if anexo_id is None:
        raise HTTPException(
            status_code=404, detail=f"evento {evento_id} nao encontrado"
        )
    return {"id": anexo_id}


@app.get("/agenda/eventos/{evento_id}/anexos")
@_uma_conexao_por_requisicao
def listar_anexos_da_agenda(evento_id: int, escopo: Escopo = Depends(qualquer_papel)):
    """Anexos do evento — arquivos e links juntos. Evento inexistente -> 404.

    Nao devolve o BLOB: `eh_link` diz a' tela se o clique abre o endereco ou
    baixa o arquivo por /agenda/anexos/{id}.
    """
    exigir_do_criador(escopo, "agenda_eventos", evento_id, f"evento {evento_id} nao encontrado")
    if gestao_agenda.buscar_evento(evento_id) is None:
        raise HTTPException(
            status_code=404, detail=f"evento {evento_id} nao encontrado"
        )
    return gestao_agenda.listar_anexos(evento_id)


def _exigir_anexo_da_agenda_proprio(escopo, anexo_id):
    """Anexo de evento de outra conta = 404, igual a anexo inexistente."""
    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT evento_id FROM agenda_anexos WHERE id = ?", (anexo_id,)
        ).fetchone()
    detalhe = f"anexo {anexo_id} nao encontrado"
    if linha is None:
        raise HTTPException(status_code=404, detail=detalhe)
    exigir_do_criador(escopo, "agenda_eventos", linha["evento_id"], detalhe)


@app.get("/agenda/anexos/{anexo_id}")
def baixar_anexo_da_agenda(anexo_id: int, escopo: Escopo = Depends(qualquer_papel)):
    """Baixa um anexo. Inexistente -> 404, anexo que e' LINK -> 409.

    Link nao tem bytes pra devolver: quem tenta baixar um esta usando a rota
    errada, e 409 diz isso — 404 mentiria que o anexo nao existe.
    """
    _exigir_anexo_da_agenda_proprio(escopo, anexo_id)
    with banco.get_connection() as conn:
        linha = conn.execute(
            "SELECT nome, tipo, conteudo, url FROM agenda_anexos WHERE id = ?",
            (anexo_id,),
        ).fetchone()

    if linha is None:
        raise HTTPException(status_code=404, detail=f"anexo {anexo_id} nao encontrado")

    if linha["url"] is not None:
        raise HTTPException(
            status_code=409,
            detail="este anexo e' um link; use o endereco em vez de baixar",
        )

    return Response(
        content=linha["conteudo"],
        media_type=linha["tipo"],
        headers={
            "Content-Disposition": f'attachment; filename="{_nome_do_anexo(linha["nome"])}"'
        },
    )


@app.delete("/agenda/anexos/{anexo_id}")
def apagar_anexo_da_agenda(anexo_id: int, escopo: Escopo = Depends(qualquer_papel)):
    """Apaga um anexo. Inexistente -> 404."""
    _exigir_anexo_da_agenda_proprio(escopo, anexo_id)
    with banco.get_connection() as conn:
        existe = conn.execute(
            "SELECT 1 FROM agenda_anexos WHERE id = ?", (anexo_id,)
        ).fetchone()
        if not existe:
            raise HTTPException(
                status_code=404, detail=f"anexo {anexo_id} nao encontrado"
            )
        conn.execute("DELETE FROM agenda_anexos WHERE id = ?", (anexo_id,))
    return {"ok": True}


@app.get("/resumo-aluno/formatos")
def formatos_do_resumo():
    """Feature F7: formatos disponiveis do resumo pro aluno.

    Devolve rotulo e descricao — nunca o publico-alvo. A tela diz "blocos
    curtos", nunca "formato pra TDAH": assim o aluno escolhe o que funciona pra
    ele sem precisar se declarar.
    """
    return {"formatos": resumo_do_aluno.listar_formatos()}


@app.post("/sessoes/{sessao_id}/resumo-aluno")
def resumo_da_aula_pro_aluno(sessao_id: int, corpo: FormatoDoResumo, escopo: Escopo = Depends(lado_professor)):
    """Feature F7: resumo da aula escrito pro aluno estudar.

    POST e nao GET porque GASTA chamada de IA — um GET seria cacheado e
    repetido a cada F5.

    NAO publica nada. Devolve o texto pro PROFESSOR ver a previa do que o aluno
    veria. A publicacao depende do login de aluno, que foi adiado — e quando
    existir, sera' decisao nova com desenho proprio.

    502 quando a aula nao tem conteudo registrado: sem material, qualquer
    resumo seria invencao, e o aluno estudaria por ele.
    """
    exigir_sessao_visivel(escopo, sessao_id)
    if consultas.montar_chamada_da_sessao(sessao_id) is None:
        raise HTTPException(status_code=404, detail=f"sessao {sessao_id} nao encontrada")
    try:
        return resumo_do_aluno.gerar_resumo_da_aula(sessao_id, formato=corpo.formato)
    except resumo_do_aluno.ErroDeResumo as erro:
        raise HTTPException(status_code=502, detail=str(erro)) from erro


@app.post("/turmas/{turma_id}/conselho")
def rascunho_do_conselho(turma_id: int, corpo: PeriodoDoRelatorio, escopo: Escopo = Depends(lado_professor)):
    """Feature F2: rascunho do relatorio de conselho de classe.

    POST e nao GET porque a rota GASTA uma chamada de IA. Um GET seria
    cacheado, pre-carregado pelo navegador e repetido em cada F5 — cada um
    custando dinheiro e devolvendo um texto ligeiramente diferente.

    NAO grava nada e NAO envia nada. Devolve o rascunho pro professor ler,
    corrigir e colar no formulario da escola. O texto vai virar documento
    oficial assinado por ele, entao a decisao de usar e' dele.

    Vem junto o resumo do material (quantas aulas houve, quantas tinham
    conteudo) pra tela poder dizer sobre QUANTO material o texto foi escrito.
    """
    exigir_turma_visivel(escopo, turma_id)
    if banco.buscar_turma_por_id(turma_id) is None:
        raise HTTPException(status_code=404, detail=f"turma {turma_id} nao encontrada")
    try:
        return relatorios_periodo.gerar_rascunho_do_conselho(
            turma_id,
            corpo.inicio,
            corpo.fim,
            periodo=corpo.periodo,
            professor_id=escopo.professor_filtrado,
        )
    except relatorios_periodo.ErroDeRelatorio as erro:
        raise HTTPException(status_code=502, detail=str(erro)) from erro


@app.put("/sessoes/{sessao_id}/conteudo")
def editar_conteudo_da_aula(sessao_id: int, corpo: ConteudoEditado, escopo: Escopo = Depends(lado_professor)):
    """Grava a correcao do professor.

    Carimba `editado_em`, que impede a geracao automatica de sobrescrever esta
    versao depois (ver banco.registrar_conteudo).
    """
    exigir_sessao_visivel(escopo, sessao_id)
    editou = banco.editar_conteudo(
        sessao_id,
        topicos=corpo.topicos,
        resumo=corpo.resumo,
        ate_onde=corpo.ate_onde,
    )
    if not editou:
        raise HTTPException(
            status_code=404, detail=f"sessao {sessao_id} ainda nao tem conteudo registrado"
        )
    return banco.buscar_conteudo_da_sessao(sessao_id)


@app.post("/sessoes/{sessao_id}/conteudo/gerar")
def gerar_conteudo_da_aula(sessao_id: int, escopo: Escopo = Depends(lado_professor)):
    """Gera (de novo) o resumo da aula quando o automatico nao saiu.

    POR QUE EXISTE (29/09/2026): o resumo nasce sozinho no fim da transcricao,
    mas se o Gemini estiver fora do ar a aula fica com registro vazio pra
    sempre — as aulas 63-67 ficaram assim por "503 high demand". Este e' o
    botao "Gerar resumo" do relatorio.

    Pode demorar ~40s no pior caso (o gerador insiste quando o Gemini esta
    sobrecarregado). Codigos:
    - 404 sessao nao existe
    - 409 o professor ja' editou (a versao dele nunca e' sobrescrita) ou a aula
      nao tem transcricao nem quadro pra resumir
    - 503 a IA segue indisponivel: tente de novo em instantes
    """
    exigir_sessao_visivel(escopo, sessao_id)
    if banco.ler_inicio_da_sessao(sessao_id) is None:
        raise HTTPException(status_code=404, detail=f"sessao {sessao_id} nao encontrada")

    atual = banco.buscar_conteudo_da_sessao(sessao_id)
    if atual is not None and atual["editado_em"] is not None:
        raise HTTPException(
            status_code=409, detail="o resumo desta aula foi editado pelo professor e foi mantido"
        )
    if not registro_aula.tem_fonte(sessao_id):
        raise HTTPException(
            status_code=409, detail="esta aula não tem transcrição nem quadro para resumir"
        )

    registro_aula.registrar_conteudo_da_sessao(sessao_id)
    registro = banco.buscar_conteudo_da_sessao(sessao_id)
    if registro is None or registro["fonte"] == banco.FONTE_NENHUMA:
        raise HTTPException(
            status_code=503,
            detail="a IA está sobrecarregada agora; tente de novo em alguns instantes",
        )
    return registro


# ---------------------------------------------------------- exportacao (IA)

# Teto do material aceito pra exportar. Material real tem ~3 KB; 100 KB e' 30x
# de folga e ainda impede que um texto absurdo consuma memoria montando slide.
# O LimitadorDeCorpo global (~9 MB) e' rede externa, dimensionado pra foto e
# anexo — este teto e' o desta rota.
TAMANHO_MAXIMO_MATERIAL_CARACTERES = 100_000

_FORMATOS_DE_EXPORTACAO = {
    "pdf": (
        gerar_pdf,
        "application/pdf",
        "pdf",
    ),
    # Slides em PDF: o professor nao tem PowerPoint, e um PDF 16:9 "Apresenta"
    # sozinho no leitor. Extensao `.pdf` como o irmao acima, mas com "-slides"
    # no nome do arquivo pra que os dois nao se confundam na pasta Downloads.
    "pdf-slides": (
        gerar_pdf_slides,
        "application/pdf",
        "pdf",
    ),
    "pptx": (
        gerar_pptx,
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "pptx",
    ),
}

# So' o que e' seguro num nome de arquivo e num header. O resto vira hifen.
_CARACTERES_DO_NOME = re.compile(r"[^A-Za-z0-9 \-]+")


def _nome_do_arquivo(titulo, extensao, sufixo="", prefixo="material"):
    """Nome de arquivo seguro a partir de um titulo que veio do cliente.

    O titulo vai pro header Content-Disposition. Um titulo com aspas ou \r\n
    quebraria o header — header injection e' bug de seguranca real. Aqui sobra
    apenas letra, numero, espaco e hifen.

    `sufixo` distingue formatos que compartilham extensao (o PDF documento e o
    PDF de slides). `prefixo` distingue a FAMILIA do arquivo (o material do
    aluno de `/ia/exportar` e' "material", a lista de exercicios da Task 9 e'
    "exercicios") -- os dois vem de constante nossa, nunca do cliente.
    """
    limpo = _CARACTERES_DO_NOME.sub("-", titulo or "").strip(" -")
    limpo = limpo[:TAMANHO_MAXIMO_NOME_ARQUIVO_CARACTERES]
    base = f"{prefixo}-{datetime.date.today().isoformat()}{sufixo}"
    if limpo:
        base = f"{base}-{limpo.replace(' ', '-')}"
    return f"{base}.{extensao}"


@app.post("/ia/exportar")
def exportar_material(corpo: dict = Body(...), escopo: Escopo = Depends(lado_professor)):
    """Transforma o material escrito no chat em .pptx, PDF ou PDF de slides.

    Recebe o TEXTO pronto, e nao um id de sessao ou turma: o professor le' e
    aprova o material na conversa antes de qualquer coisa sair pro aluno. Se
    esta rota pudesse buscar sozinha no banco, existiria um caminho de gerar
    material sem ninguem ter lido — a trava humana da feature E morreria em
    silencio.

    Nada e' persistido: sem arquivo em disco, sem linha no banco, sem log do
    conteudo. Gera em memoria, devolve, esquece.
    """
    texto = (corpo.get("texto") or "").strip()
    if not texto:
        raise HTTPException(status_code=400, detail="não há material para exportar")

    if len(texto) > TAMANHO_MAXIMO_MATERIAL_CARACTERES:
        raise HTTPException(
            status_code=413, detail="este material é grande demais para exportar"
        )

    formato = (corpo.get("formato") or "").strip().lower()
    if formato not in _FORMATOS_DE_EXPORTACAO:
        validos = ", ".join(f"'{f}'" for f in sorted(_FORMATOS_DE_EXPORTACAO))
        raise HTTPException(
            status_code=400, detail=f"formato inválido: use {validos}"
        )

    gerador, tipo_de_midia, extensao = _FORMATOS_DE_EXPORTACAO[formato]
    titulo = (corpo.get("titulo") or "").strip() or "Material de estudo"

    try:
        dados = gerador(texto, titulo)
    except ValueError as erro:
        raise HTTPException(status_code=400, detail=str(erro))

    # "pdf" e "pdf-slides" compartilham a extensao: sem o sufixo, baixar os dois
    # geraria dois arquivos de mesmo nome na pasta do professor.
    sufixo = "-slides" if formato == "pdf-slides" else ""
    nome = _nome_do_arquivo(corpo.get("titulo") or "", extensao, sufixo=sufixo)
    return Response(
        content=dados,
        media_type=tipo_de_midia,
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )


# --- Rotas das listas de exercicios do Cup AI (Task 8, 27/09/2026) -----------
#
# CRUD mora em cupcam/questoes/listas.py; aqui e' so' a casca HTTP. O PATCH tem
# uma regra que nao existe em `atualizar_questoes`: so' aceita remover ou
# reordenar ids que JA' estao na lista. Id novo vira 422 — sem isto a tela
# seria um jeito de enfiar id arbitrario na lista por fora do Cup AI.


class AtualizarQuestoesDaLista(BaseModel):
    questao_ids: list[int]


@app.get("/listas/{lista_id}")
@_uma_conexao_por_requisicao
def buscar_lista_de_exercicios(lista_id: int, escopo: Escopo = Depends(lado_professor)):
    exigir_do_criador(escopo, "listas_exercicios", lista_id, f"lista {lista_id} nao existe")
    lista = listas_exercicios.buscar_lista(lista_id)
    if lista is None:
        raise HTTPException(status_code=404, detail=f"lista {lista_id} nao existe")
    return lista


@app.patch("/listas/{lista_id}")
@_uma_conexao_por_requisicao
def atualizar_lista_de_exercicios(lista_id: int, corpo: AtualizarQuestoesDaLista, escopo: Escopo = Depends(lado_professor)):
    exigir_do_criador(escopo, "listas_exercicios", lista_id, f"lista {lista_id} nao existe")
    lista = listas_exercicios.buscar_lista(lista_id)
    if lista is None:
        raise HTTPException(status_code=404, detail=f"lista {lista_id} nao existe")

    ids_atuais = {q["id"] for q in lista["questoes"]}
    ids_novos = [i for i in corpo.questao_ids if i not in ids_atuais]
    if ids_novos:
        raise HTTPException(
            status_code=422,
            detail=(
                "só é possível remover ou reordenar questões por aqui; peça ao "
                f"Cup AI para trocar. ids novos: {ids_novos}"
            ),
        )

    try:
        return listas_exercicios.atualizar_questoes(lista_id, corpo.questao_ids)
    except listas_exercicios.IdsInvalidosError as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro


# Geradores da Task 9, por (formato, parte): (funcao, tipo de midia, extensao,
# sufixo do nome do arquivo). O PDF documento e o de slides de /ia/exportar
# compartilham extensao; aqui pdf/docx ja' sao extensoes distintas, entao o
# sufixo so' precisa separar lista de gabarito.
_GERADORES_DO_ARQUIVO_DA_LISTA = {
    ("pdf", "lista"): (exportacao_lista.gerar_lista_pdf, "application/pdf", "pdf", "-lista"),
    ("pdf", "gabarito"): (
        exportacao_lista.gerar_gabarito_pdf, "application/pdf", "pdf", "-gabarito",
    ),
    ("docx", "lista"): (
        exportacao_lista.gerar_lista_docx,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "docx",
        "-lista",
    ),
    ("docx", "gabarito"): (
        exportacao_lista.gerar_gabarito_docx,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "docx",
        "-gabarito",
    ),
}
_FORMATOS_DO_ARQUIVO_DA_LISTA = {"pdf", "docx"}
_PARTES_DO_ARQUIVO_DA_LISTA = {"lista", "gabarito"}


@app.get("/listas/{lista_id}/arquivo")
@_uma_conexao_por_requisicao
def baixar_arquivo_da_lista(lista_id: int, formato: str, parte: str, escopo: Escopo = Depends(lado_professor)):
    """PDF ou Word da lista/gabarito, montado SO' do banco de questoes (Task 9).

    Nunca le' o texto da conversa: busca a lista, pega os ids das questoes NO
    ESTADO ATUAL (o professor pode ter tirado alguma pelo X do cartao — spec
    §9) e monta o arquivo com `questoes_por_id`, a mesma fonte que a
    ferramenta do Cup AI usa pra montar a lista.
    """
    exigir_do_criador(escopo, "listas_exercicios", lista_id, f"lista {lista_id} nao existe")
    if formato not in _FORMATOS_DO_ARQUIVO_DA_LISTA:
        validos = ", ".join(f"'{f}'" for f in sorted(_FORMATOS_DO_ARQUIVO_DA_LISTA))
        raise HTTPException(status_code=400, detail=f"formato inválido: use {validos}")
    if parte not in _PARTES_DO_ARQUIVO_DA_LISTA:
        validos = ", ".join(f"'{p}'" for p in sorted(_PARTES_DO_ARQUIVO_DA_LISTA))
        raise HTTPException(status_code=400, detail=f"parte inválida: use {validos}")

    lista = listas_exercicios.buscar_lista(lista_id)
    if lista is None:
        raise HTTPException(status_code=404, detail=f"lista {lista_id} nao existe")

    # Lista vazia tem status PROPRIO (409): o 400 fica so' pra figura que nao
    # abre. Com os dois no mesmo 400, a tela dizia "a lista esta' vazia" pra uma
    # imagem quebrada -- mensagem de erro afirmando a causa errada.
    if not lista["questoes"]:
        raise HTTPException(status_code=409, detail="a lista está vazia")

    gerador, tipo_de_midia, extensao, sufixo = _GERADORES_DO_ARQUIVO_DA_LISTA[(formato, parte)]
    ids = [q["id"] for q in lista["questoes"]]
    questoes = questoes_repositorio.questoes_por_id(ids)

    try:
        dados = gerador(lista["titulo"], questoes)
    except ValueError as erro:
        raise HTTPException(status_code=400, detail=str(erro)) from erro

    nome = _nome_do_arquivo(lista["titulo"], extensao, sufixo=sufixo, prefixo="exercicios")
    return Response(
        content=dados,
        media_type=tipo_de_midia,
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )


# --- Planos de aula do Cup AI (29/09/2026) -------------------------------------

class GravarPlanoNaAgenda(BaseModel):
    substituir: bool = False


_ARQUIVOS_DO_PLANO = {
    "pdf": (exportacao_plano.gerar_plano_pdf, "application/pdf"),
    "docx": (
        exportacao_plano.gerar_plano_docx,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
}


def _plano_ou_404(plano_id):
    plano = planos_de_aula.buscar_plano(plano_id)
    if plano is None:
        raise HTTPException(status_code=404, detail=f"plano {plano_id} nao existe")
    return plano


@app.get("/planos-de-aula/{plano_id}")
@_uma_conexao_por_requisicao
def buscar_plano_de_aula(plano_id: int, escopo: Escopo = Depends(lado_professor)):
    exigir_do_criador(escopo, "planos_de_aula", plano_id, f"plano {plano_id} nao existe")
    return _plano_ou_404(plano_id)


@app.get("/planos-de-aula/{plano_id}/arquivo")
@_uma_conexao_por_requisicao
def baixar_arquivo_do_plano(plano_id: int, formato: str, escopo: Escopo = Depends(lado_professor)):
    """Word ou PDF montado SO' dos campos salvos, nunca do texto da conversa."""
    exigir_do_criador(escopo, "planos_de_aula", plano_id, f"plano {plano_id} nao existe")
    if formato not in _ARQUIVOS_DO_PLANO:
        raise HTTPException(status_code=422, detail="formato inválido: use 'pdf' ou 'docx'")
    plano = _plano_ou_404(plano_id)
    gerador, tipo = _ARQUIVOS_DO_PLANO[formato]
    nome = f"{exportacao_plano.nome_do_arquivo(plano)}.{formato}"
    return Response(
        content=gerador(plano),
        media_type=tipo,
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )


@app.post("/planos-de-aula/{plano_id}/agenda")
def gravar_plano_na_agenda(plano_id: int, corpo: GravarPlanoNaAgenda, escopo: Escopo = Depends(lado_professor)):
    """Grava o plano no encontro (aula, data) da turma. 409 pede confirmacao."""
    exigir_do_criador(escopo, "planos_de_aula", plano_id, f"plano {plano_id} nao existe")
    # O plano e' dele, mas a AULA onde ele grava tambem precisa ser: senao um
    # plano apontando pra aula de outro professor sobrescreveria a preparacao
    # dele (papeis, 03/10/2026).
    aula_do_plano = (planos_de_aula.buscar_plano(plano_id) or {}).get("aula_id")
    if aula_do_plano is not None:
        exigir_aula_visivel(escopo, aula_do_plano)
    try:
        agenda_do_plano.gravar_na_agenda(plano_id, corpo.substituir)
    except agenda_do_plano.PlanoInexistenteError:
        raise HTTPException(status_code=404, detail=f"plano {plano_id} nao existe")
    except agenda_do_plano.SemDataError:
        raise HTTPException(status_code=409, detail={"motivo": "sem_data"})
    except agenda_do_plano.PlanoAtualExisteError as erro:
        raise HTTPException(status_code=409, detail={"motivo": "plano_existente", "previa": erro.previa})
    plano = planos_de_aula.buscar_plano(plano_id)
    return {"ok": True, "aula_id": plano["aula_id"], "data": plano["data"]}


# --- Roteiro da aula (01/10/2026) ---------------------------------------------

_ARQUIVOS_DO_ROTEIRO = {
    "pdf": (exportacao_roteiro.gerar_roteiro_pdf, "application/pdf"),
    "docx": (
        exportacao_roteiro.gerar_roteiro_docx,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
}


def _roteiro_ou_404(plano_id):
    roteiro = roteiros_de_aula.buscar_roteiro(plano_id)
    if roteiro is None:
        raise HTTPException(status_code=404, detail=f"o plano {plano_id} ainda não tem roteiro")
    return roteiro


@app.post("/planos-de-aula/{plano_id}/roteiro")
def gerar_roteiro_do_plano(plano_id: int, escopo: Escopo = Depends(lado_professor)):
    """Gera (ou gera de novo) o roteiro. Pode levar ~40s quando o Gemini insiste.

    O anterior so' e' substituido depois que o novo validou: falha aqui nunca
    deixa o professor sem roteiro.
    """
    exigir_do_criador(escopo, "planos_de_aula", plano_id, f"plano {plano_id} nao existe")
    try:
        return roteiros_de_aula.gerar_e_salvar(plano_id)
    except roteiros_de_aula.PlanoInexistenteError:
        raise HTTPException(status_code=404, detail=f"plano {plano_id} nao existe")
    except roteiros_de_aula.SemEtapasError:
        raise HTTPException(status_code=409, detail={"motivo": "sem_etapas"})
    except ia_roteiro.ErroDeRoteiro as erro:
        if erro.transitorio:
            raise HTTPException(
                status_code=503,
                detail="a IA está sobrecarregada agora; tente de novo em alguns instantes",
            )
        raise HTTPException(
            status_code=502, detail="não foi possível montar o roteiro; tente gerar de novo"
        )


@app.get("/planos-de-aula/{plano_id}/roteiro")
@_uma_conexao_por_requisicao
def buscar_roteiro_do_plano(plano_id: int, escopo: Escopo = Depends(lado_professor)):
    exigir_do_criador(escopo, "planos_de_aula", plano_id, f"plano {plano_id} nao existe")
    _plano_ou_404(plano_id)
    return _roteiro_ou_404(plano_id)


@app.get("/planos-de-aula/{plano_id}/roteiro/arquivo")
@_uma_conexao_por_requisicao
def baixar_arquivo_do_roteiro(plano_id: int, formato: str, escopo: Escopo = Depends(lado_professor)):
    """Word ou PDF montado SO' do roteiro salvo."""
    exigir_do_criador(escopo, "planos_de_aula", plano_id, f"plano {plano_id} nao existe")
    if formato not in _ARQUIVOS_DO_ROTEIRO:
        raise HTTPException(status_code=422, detail="formato inválido: use 'pdf' ou 'docx'")
    plano = _plano_ou_404(plano_id)
    roteiro = _roteiro_ou_404(plano_id)
    gerador, tipo = _ARQUIVOS_DO_ROTEIRO[formato]
    nome = f"{exportacao_roteiro.nome_do_arquivo(plano)}.{formato}"
    return Response(
        content=gerador(plano, roteiro["conteudo"]),
        media_type=tipo,
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )
