"""Criacao de turma pelo Cup AI — turma e primeira aula, numa confirmacao so'.

Por que sao duas escritas: `turmas` guarda so' nome e sala; dia, horario e
materia vivem em `aulas`. E o sistema descobre a turma cruzando SALA + HORARIO,
entao turma sem grade nunca e' detectada pela camera — criar so' a turma
produziria uma turma fantasma que o professor so' descobre quebrada na aula
seguinte.

Aulas adicionais da semana ficam pela tela de Administracao: aceitar a grade
inteira por voz multiplicaria a superficie de erro, e um conflito de sala
reprovaria parte dela, deixando a criacao num estado dificil de explicar.
"""

import unicodedata

from cupcam.gestao import aulas as gestao_aulas
from cupcam.gestao import turmas as gestao_turmas
from cupcam.gestao.turmas import DIAS_SEMANA
from cupcam.ia.ferramentas._comum import (
    _buscar_turma_por_nome, _texto, formatar_tabela, pedir_confirmacao,
)
from cupcam.persistencia.banco import get_connection

_CAMPOS_DA_TURMA = ("nome", "sala", "dia_semana", "hora_inicio", "hora_fim")


def _sem_acento(texto):
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).lower()


# "segunda" -> 1. O professor fala o dia por extenso; o banco guarda o numero.
_DIAS_POR_NOME = {nome: numero for numero, nome in DIAS_SEMANA.items()}


def _numero_do_dia(valor):
    """Converte o dia falado em numero. None quando nao reconhece — nunca chuta.

    Aceita variacoes comuns da fala ("terca-feira", "TERÇA") porque recusar por
    acento seria pedantismo; mas um dia irreconhecivel recusa, ja' que gravar a
    aula no dia errado poe a camera na sala errada.
    """
    limpo = _sem_acento(_texto(valor)).replace("-feira", "").strip()
    return _DIAS_POR_NOME.get(limpo)


def _buscar_materia_por_nome(nome):
    """id da materia pelo nome, sem diferenciar maiuscula nem acento.

    Filtra em Python (nao em SQL) pelo mesmo motivo de consulta._buscar_aluno:
    o lower() do SQLite nao remove acento, entao "matematica" (fala sem
    acento) nunca casaria com "Matemática" (cadastro com acento) num LIKE/=
    puro do banco. None quando a materia nao existe — a ferramenta NUNCA cria
    materia sozinha (ver docstring do modulo).
    """
    alvo = _sem_acento(nome)
    with get_connection() as conn:
        linhas = conn.execute("SELECT id, nome FROM materias").fetchall()
    for linha in linhas:
        if _sem_acento(linha["nome"]) == alvo:
            return linha["id"]
    return None


def _criar_turma(argumentos):
    """Cria a turma e a primeira aula da grade dela."""
    dados = {campo: _texto(argumentos.get(campo)) for campo in _CAMPOS_DA_TURMA}
    faltando = [campo for campo in _CAMPOS_DA_TURMA if not dados[campo]]
    if faltando:
        return {
            "ok": False,
            "erro": (
                "faltam dados da turma: " + ", ".join(faltando)
                + ". Uma turma sem dia e horário nunca é detectada pela câmera, "
                "por isso todos são obrigatórios. Pergunte ao professor."
            ),
        }

    if _buscar_turma_por_nome(dados["nome"]) is not None:
        return {
            "ok": False,
            "erro": (
                f"já existe uma turma chamada {dados['nome']!r}. Se o professor "
                "quer adicionar uma aula a ela, isso é feito pela tela de "
                "Administração."
            ),
        }

    dia = _numero_do_dia(dados["dia_semana"])
    if dia is None:
        return {
            "ok": False,
            "erro": (
                f"não reconheci o dia da semana {dados['dia_semana']!r}. Use "
                "domingo, segunda, terça, quarta, quinta, sexta ou sábado."
            ),
        }

    nome_materia = _texto(argumentos.get("materia"))
    materia_id = _buscar_materia_por_nome(nome_materia) if nome_materia else None

    if not argumentos.get("confirmado"):
        resumo = (
            "Vou criar:\n\n"
            + formatar_tabela(
                ["ITEM", "QUANDO/ONDE", "DETALHE"],
                [
                    ["TURMA", dados["nome"], f"sala: {dados['sala']}"],
                    [
                        "AULA",
                        f"{DIAS_SEMANA[dia]} {dados['hora_inicio']}-{dados['hora_fim']}",
                        nome_materia or "(sem matéria)",
                    ],
                ],
            )
        )
        return pedir_confirmacao(resumo, dict(dados, materia=nome_materia))

    turma_id = gestao_turmas.cadastrar_turma(dados["nome"], dados["sala"])
    try:
        gestao_aulas.cadastrar_aula(
            turma_id, dia, dados["hora_inicio"], dados["hora_fim"], materia_id
        )
    except Exception as erro:
        # Desfaz a turma: uma turma sem grade nunca e' detectada pela camera, e
        # o professor nao teria como saber que ela ficou pela metade.
        with get_connection() as conn:
            conn.execute("DELETE FROM turmas WHERE id = ?", (turma_id,))
        return {
            "ok": False,
            "erro": f"não foi possível criar a aula, então a turma também não foi criada: {erro}",
        }

    aviso = (
        f"Turma {dados['nome']} criada com a primeira aula. Outras aulas da "
        "semana são adicionadas pela tela de Administração."
    )
    if nome_materia and materia_id is None:
        aviso += (
            f" A matéria {nome_materia!r} não está cadastrada, então a aula ficou "
            "sem matéria — diga isso ao professor."
        )

    return {"ok": True, "turma": dados["nome"], "aviso": aviso}
