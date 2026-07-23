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

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from cupcam.config import API_KEY
from cupcam.gestao import turmas as gestao_turmas
from cupcam.persistencia import banco, consultas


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
