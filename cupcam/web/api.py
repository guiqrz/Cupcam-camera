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

import sqlite3

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from starlette.formparsers import MultiPartParser

from cupcam.config import API_KEY
from cupcam.gestao import turmas as gestao_turmas
from cupcam.gestao.alunos import cadastrar_aluno_por_id, gerar_embedding_de_bytes
from cupcam.persistencia import banco, consultas

# Limite de tamanho da foto enviada por upload — protege memoria/tempo de resposta
# contra arquivos absurdamente grandes (a foto nunca toca o disco, so' fica em RAM).
TAMANHO_MAXIMO_FOTO_BYTES = 8 * 1024 * 1024  # 8 MB

# O parser multipart do Starlette derrama uploads acima de 1 MB num arquivo
# temporario REAL em disco (SpooledTemporaryFile) antes do nosso codigo rodar.
# Isso violaria a regra inegociavel do projeto: nenhuma imagem toca o disco.
# Elevar o limite do spool acima do maior upload aceito pela rota de alunos
# garante que a foto viva inteira em memoria do parse ao descarte.
MultiPartParser.spool_max_size = TAMANHO_MAXIMO_FOTO_BYTES + 1024 * 1024

CONTENT_TYPES_FOTO_PERMITIDOS = {"image/jpeg", "image/png"}


def exigir_chave(x_api_key: str = Header(default="")):
    """Barra qualquer requisicao sem a chave secreta (dado pessoal na resposta).

    O FastAPI mapeia o parametro x_api_key pro header X-API-Key sozinho.
    Comparacao com o API_KEY importado no topo do modulo — os testes trocam
    cupcam.web.api.API_KEY por monkeypatch.
    """
    if x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="chave de API ausente ou invalida")


app = FastAPI(
    title="CUPCAM API",
    description="Leitura dos dados do CUPCAM pro site (chamada, engajamento coletivo, insights).",
    version="1.0.0",
    dependencies=[Depends(exigir_chave)],
)

# O navegador bloqueia fetch() entre dominios diferentes (site na Vercel ->
# tunel do notebook) a menos que a API autorize via CORS. allow_origins aberto
# porque o dominio final da Vercel ainda nao existe — a protecao real de acesso
# e' a chave de API; quando o dominio estiver definido, restringir aqui.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["X-API-Key", "Content-Type"],
)


class ConfirmacaoPresenca(BaseModel):
    """Corpo do POST de chamada: a decisao do professor (presente ou falta)."""

    presente: bool


class NovaTurma(BaseModel):
    """Corpo do POST de criacao de turma pela tela Administracao."""

    nome: str
    sala_id: str
    dia_semana: int
    hora_inicio: str
    hora_fim: str


@app.get("/turmas")
def turmas():
    """Todas as turmas — alimenta o dropdown 'Escolha uma turma' das telas."""
    return consultas.listar_turmas()


@app.get("/turmas/{turma_id}/aulas")
def aulas_da_turma(turma_id: int):
    """Tela 'Minhas Aulas': cards das sessoes da turma com engajamento e status."""
    resultado = consultas.montar_aulas_da_turma(turma_id)
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"turma {turma_id} nao encontrada")
    return resultado


@app.get("/sessoes/{sessao_id}/relatorio")
def relatorio_da_sessao(sessao_id: int):
    """Tela 'Relatorios': visao geral completa de uma aula (rota gorda)."""
    resultado = consultas.montar_relatorio_da_sessao(sessao_id)
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"sessao {sessao_id} nao encontrada")
    return resultado


@app.get("/sessoes/{sessao_id}/chamada")
def chamada_da_sessao(sessao_id: int):
    """Tela 'Fazer Chamada': resumo, comparativo e alunos (com frequencia)."""
    resultado = consultas.montar_chamada_da_sessao(sessao_id)
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"sessao {sessao_id} nao encontrada")
    return resultado


@app.get("/turmas/{turma_id}/estatisticas")
def estatisticas_da_turma(turma_id: int):
    """Tela 'I.A.' (painel 'Fontes de dados'): contagens agregadas da turma."""
    resultado = consultas.montar_estatisticas_da_turma(turma_id)
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"turma {turma_id} nao encontrada")
    return resultado


@app.post("/sessoes/{sessao_id}/chamada/{ra}/confirmar")
def confirmar_presenca(sessao_id: int, ra: str, corpo: ConfirmacaoPresenca):
    """Professor confirma/corrige a presenca de um aluno pelo site (unica escrita).

    Grava confirmado_professor=1 e presente conforme o corpo. sessao/aluno
    inexistentes viram 404 (a FK do banco estoura IntegrityError no INSERT).
    """
    try:
        banco.confirmar_presenca_professor(sessao_id, ra, corpo.presente)
    except sqlite3.IntegrityError:
        raise HTTPException(
            status_code=404, detail=f"sessao {sessao_id} ou aluno {ra} nao encontrado"
        )
    return {"sessao_id": sessao_id, "ra": ra, "presente": corpo.presente, "confirmado": True}


@app.get("/admin/visao")
def visao_admin():
    """Tela 'Administracao': todas as turmas + todos os alunos numa requisicao so'."""
    return consultas.montar_visao_admin()


@app.post("/admin/turmas", status_code=201)
def criar_turma(corpo: NovaTurma):
    """Cadastra uma turma nova pela tela Administracao.

    Erro de validacao de negocio (dia da semana, formato de hora, fim antes do
    inicio) vira 422 com o motivo no detail — corpo malformado o FastAPI ja
    barra sozinho antes de chegar aqui.
    """
    try:
        turma_id = gestao_turmas.cadastrar_turma(
            corpo.nome, corpo.sala_id, corpo.dia_semana, corpo.hora_inicio, corpo.hora_fim
        )
    except ValueError as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    return {"id": turma_id}


@app.post("/admin/alunos", status_code=201)
async def cadastrar_aluno(
    ra: str = Form(...),
    nome: str = Form(...),
    turma_id: int = Form(...),
    foto: UploadFile = File(...),
):
    """Cadastra um aluno novo com foto pela tela Administracao (rota mais sensivel do
    projeto em termos de privacidade).

    A foto NUNCA toca o disco. Duas camadas garantem isso: (1) o parser multipart
    do Starlette normalmente derramaria uploads acima de 1 MB num arquivo
    temporario real (SpooledTemporaryFile com rollover) antes mesmo deste handler
    rodar — por isso MultiPartParser.spool_max_size e' elevado no topo deste
    modulo pra cobrir o maior upload aceito aqui, mantendo o spool inteiro em
    memoria do parse ao descarte; (2) o unico jeito que este codigo interage com
    a foto e' `await foto.read()` — le os bytes pra um objeto Python em memoria
    uma unica vez. Esses bytes vao direto pro decoder (cv2.imdecode, dentro de
    gerar_embedding_de_bytes) que gera o embedding facial; o buffer de bytes e'
    descartado (garbage collected) ao fim da funcao. Em nenhum momento este
    codigo chama open(), write() ou qualquer coisa parecida com tempfile — so'
    leitura em memoria, geracao do embedding, e descarte.

    Ordem de validacao: content-type (jpeg/png) -> tamanho (<= 8 MB) -> geracao do
    embedding (ValueError = foto ilegivel, sem rosto ou com 2+ rostos) -> cadastro
    no banco (ValueError = turma nao existe).
    """
    if foto.content_type not in CONTENT_TYPES_FOTO_PERMITIDOS:
        raise HTTPException(status_code=422, detail="envie uma foto JPEG ou PNG")

    dados_da_foto = await foto.read()
    if len(dados_da_foto) > TAMANHO_MAXIMO_FOTO_BYTES:
        raise HTTPException(status_code=422, detail="a foto enviada excede o limite de 8 MB")

    try:
        embedding = gerar_embedding_de_bytes(dados_da_foto)
    except ValueError as erro:
        raise HTTPException(status_code=422, detail=str(erro))

    try:
        cadastrar_aluno_por_id(ra, nome, turma_id, embedding)
    except ValueError as erro:
        raise HTTPException(status_code=404, detail=str(erro))

    return {"ra": ra, "nome": nome, "turma_id": turma_id}
