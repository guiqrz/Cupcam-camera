"""Turma e grade de aulas pelo Cup AI.

Por que sao duas escritas: `turmas` guarda so' nome e sala; dia, horario e
materia vivem em `aulas`. E o sistema descobre a turma cruzando SALA + HORARIO,
entao turma sem grade nunca e' detectada pela camera.

## O que mudou em 04/08/2026

A primeira versao criava turma + UMA aula e mandava o resto pra tela de
Administracao. No uso real isso travou o professor: ele pediu pra adicionar as
outras aulas da grade e o assistente respondeu que nao era possivel.

Agora:

- `criar_turma` aceita turma SEM aula, e o assistente pergunta se ele quer
  montar a grade agora ou depois
- `adicionar_aulas` poe varias aulas de uma vez, inclusive em turma que ja
  existe — e' o caminho pra grade inteira, e tambem pra grade lida de um
  arquivo que o professor anexou

O medo original (uma grade parcialmente reprovada por conflito de sala deixar o
cadastro num estado dificil de explicar) e' resolvido dizendo exatamente o que
entrou e o que nao entrou, aula por aula, em vez de recusar o lote inteiro. O
professor precisa mais de "5 entraram, essa aqui bateu com a turma X" do que
de "nao deu".
"""

import unicodedata

from cupcam.gestao import aulas as gestao_aulas
from cupcam.gestao import escopo as esc
from cupcam.gestao import turmas as gestao_turmas
from cupcam.gestao.turmas import DIAS_SEMANA
from cupcam.ia.ferramentas._comum import (
    _buscar_turma_por_nome, _texto, formatar_tabela, pedir_confirmacao,
    resolver_turma_por_nome,
)
from cupcam.persistencia.banco import get_connection

# So' a identidade da turma. Dia e horario saem daqui em 04/08/2026: a grade
# virou opcional na criacao, e vive em `aulas` — que aceita varias de uma vez.
_CAMPOS_DA_TURMA = ("nome", "sala")


def _sem_acento(texto):
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).lower()


# "segunda" -> 1. O professor fala o dia por extenso; o banco guarda o numero.
_DIAS_POR_NOME = {nome: numero for numero, nome in DIAS_SEMANA.items()}

# Dias ACENTUADOS, so' pro resumo de confirmacao. DIAS_SEMANA e' vocabulario
# interno e segue a convencao sem acento do resto do codigo; aqui o texto vai
# pra tela do professor, e "terca-feira" num resumo que ele le antes de gravar
# passa por descuido — mesmo motivo pelo qual DESCRICOES em modos.py e'
# acentuado.
_DIAS_PARA_EXIBIR = {
    0: "domingo", 1: "segunda", 2: "terça", 3: "quarta",
    4: "quinta", 5: "sexta", 6: "sábado",
}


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


def _normalizar_aula(bruta, indice):
    """Valida UMA aula vinda do modelo. Devolve (dados, erro).

    Erro e' texto pro professor, ja dizendo QUAL aula da lista falhou — numa
    grade de dez, "dia invalido" sem posicao nao ajuda ninguem a corrigir.
    """
    dia_falado = _texto(bruta.get("dia_semana"))
    hora_inicio = _texto(bruta.get("hora_inicio"))
    hora_fim = _texto(bruta.get("hora_fim"))
    nome_materia = _texto(bruta.get("materia"))

    faltando = [
        campo
        for campo, valor in (
            ("dia_semana", dia_falado),
            ("hora_inicio", hora_inicio),
            ("hora_fim", hora_fim),
        )
        if not valor
    ]
    if faltando:
        return None, f"aula {indice}: faltam {', '.join(faltando)}"

    dia = _numero_do_dia(dia_falado)
    if dia is None:
        return None, (
            f"aula {indice}: não reconheci o dia {dia_falado!r}. Use domingo, "
            "segunda, terça, quarta, quinta, sexta ou sábado."
        )

    return (
        {
            "dia": dia,
            "hora_inicio": hora_inicio,
            "hora_fim": hora_fim,
            "materia": nome_materia,
        },
        None,
    )


def _normalizar_grade(brutas):
    """Valida a lista inteira. Devolve (aulas, erro) — erro para tudo.

    Erro de FORMATO reprova o lote antes de gravar qualquer coisa: nao adianta
    cadastrar metade de uma grade que o professor digitou errado. Conflito de
    horario e' diferente e e' tratado no gravar, aula por aula, porque ali a
    parte boa da grade tem valor.
    """
    if not isinstance(brutas, list) or not brutas:
        return None, "nenhuma aula foi informada."

    aulas = []
    for indice, bruta in enumerate(brutas, start=1):
        if not isinstance(bruta, dict):
            return None, f"aula {indice}: formato inválido."
        aula, erro = _normalizar_aula(bruta, indice)
        if erro is not None:
            return None, erro
        aulas.append(aula)
    return aulas, None


def _linhas_da_grade(aulas):
    """Linhas da tabela de confirmacao, uma por aula."""
    return [
        [
            _DIAS_PARA_EXIBIR[aula["dia"]],
            f"{aula['hora_inicio']}-{aula['hora_fim']}",
            aula["materia"] or "(sem matéria)",
        ]
        for aula in aulas
    ]


def _gravar_grade(turma_id, aulas):
    """Grava as aulas uma a uma. Devolve (gravadas, falharam).

    Nao para na primeira falha: numa grade de dez aulas, uma que bate com outra
    turma na mesma sala nao pode custar as outras nove. O professor recebe as
    duas listas e corrige so' o que ficou de fora.
    """
    gravadas = []
    falharam = []
    for aula in aulas:
        materia_id = (
            _buscar_materia_por_nome(aula["materia"]) if aula["materia"] else None
        )
        # Acentuado: este rotulo volta pro modelo e chega ao professor na
        # lista do que entrou e do que nao entrou.
        rotulo = (
            f"{_DIAS_PARA_EXIBIR[aula['dia']]} "
            f"{aula['hora_inicio']}-{aula['hora_fim']}"
        )
        try:
            gestao_aulas.cadastrar_aula(
                turma_id,
                aula["dia"],
                aula["hora_inicio"],
                aula["hora_fim"],
                materia_id,
                # Papeis: professor vira dono do que cria; coordenacao cria
                # sem dono (escolhe o professor depois, na grade).
                professor_id=esc.professor_filtrado_atual(),
            )
        except Exception as erro:
            falharam.append({"aula": rotulo, "motivo": str(erro)})
            continue

        gravada = {"aula": rotulo, "materia": aula["materia"] or None}
        if aula["materia"] and materia_id is None:
            gravada["sem_materia"] = True
        gravadas.append(gravada)
    return gravadas, falharam


def _criar_turma(argumentos):
    """Cria a turma, com a grade agora ou depois.

    A grade e' OPCIONAL desde 04/08/2026: exigir a primeira aula no mesmo
    pedido travava o professor que ainda nao tinha o horario em maos. Sem
    grade a turma existe mas nao e' detectada pela camera, e o aviso diz isso
    com todas as letras — e' informacao que ele precisa AGORA, nao na aula
    seguinte quando nada acontecer.
    """
    dados = {campo: _texto(argumentos.get(campo)) for campo in _CAMPOS_DA_TURMA}
    faltando = [campo for campo in _CAMPOS_DA_TURMA if not dados[campo]]
    if faltando:
        return {
            "ok": False,
            "erro": (
                "faltam dados da turma: " + ", ".join(faltando)
                + ". Pergunte ao professor — nunca invente nome nem sala."
            ),
        }

    # EXATO de proposito — NAO trocar por resolver_turma_por_nome (parcial).
    # Isto aqui checa duplicata, nao "qual turma o professor quis dizer": com
    # match parcial, criar a turma "8A" acharia "Turma 8A" e recusaria a
    # criacao de uma turma legitimamente nova e diferente.
    if _buscar_turma_por_nome(dados["nome"]) is not None:
        return {
            "ok": False,
            "erro": (
                f"já existe uma turma chamada {dados['nome']!r}. Para pôr aulas "
                "na grade dela, use a ferramenta adicionar_aulas."
            ),
        }

    # Grade opcional: aceita a lista nova (`aulas`) e tambem os campos soltos da
    # versao anterior, pra um pedido no formato antigo continuar funcionando.
    brutas = argumentos.get("aulas")
    if not brutas and _texto(argumentos.get("dia_semana")):
        brutas = [
            {
                "dia_semana": argumentos.get("dia_semana"),
                "hora_inicio": argumentos.get("hora_inicio"),
                "hora_fim": argumentos.get("hora_fim"),
                "materia": argumentos.get("materia"),
            }
        ]

    aulas = []
    if brutas:
        aulas, erro = _normalizar_grade(brutas)
        if erro is not None:
            return {"ok": False, "erro": erro}

    if not argumentos.get("confirmado"):
        linhas = [["TURMA", dados["nome"], f"sala: {dados['sala']}"]]
        for linha in _linhas_da_grade(aulas):
            linhas.append(["AULA", f"{linha[0]} {linha[1]}", linha[2]])
        resumo = "Vou criar:\n\n" + formatar_tabela(
            ["ITEM", "QUANDO/ONDE", "DETALHE"], linhas
        )
        if not aulas:
            resumo += "\n\n(sem aulas na grade por enquanto)"
        return pedir_confirmacao(resumo, dict(dados, aulas=aulas))

    turma_id = gestao_turmas.cadastrar_turma(dados["nome"], dados["sala"])
    gravadas, falharam = _gravar_grade(turma_id, aulas) if aulas else ([], [])

    resposta = {
        "ok": True,
        "turma": dados["nome"],
        "aulas_gravadas": gravadas,
        "aulas_que_falharam": falharam,
    }
    if not aulas:
        resposta["aviso"] = (
            f"Turma {dados['nome']} criada SEM grade. Enquanto não houver aula "
            "cadastrada, a câmera não detecta esta turma automaticamente — ela "
            "descobre a turma cruzando sala e horário. Pergunte ao professor se "
            "ele quer montar a grade agora (você pode usar adicionar_aulas) ou "
            "deixar para depois."
        )
    else:
        resposta["aviso"] = (
            f"Turma {dados['nome']} criada. Diga ao professor APENAS as aulas "
            "que estão em 'aulas_gravadas'; as de 'aulas_que_falharam' NÃO "
            "entraram — mostre o motivo de cada uma. Aula com sem_materia=true "
            "entrou sem matéria porque ela não está cadastrada."
        )
    return resposta


def _adicionar_aulas(argumentos):
    """Poe aulas na grade de uma turma que JA existe.

    Existe porque a versao anterior so' aceitava uma aula, no momento da
    criacao — e o professor que quisesse cadastrar a grade inteira ouvia do
    assistente que nao era possivel.
    """
    nome_turma = _texto(argumentos.get("turma"))
    if not nome_turma:
        return {"ok": False, "erro": "diga de qual turma é a grade."}

    # Aqui SIM e' parcial: esta ferramenta poe aula na grade da turma que o
    # professor CITOU — diferente de criar_turma (acima), que precisa saber
    # se o nome ja' existe, exato.
    #
    # sugestao_extra: esta e' a UNICA das 6 ferramentas com uma acao de
    # recuperacao especifica quando a turma nao existe ("crie a turma antes
    # com criar_turma") — as outras 5 mensagens sao equivalentes entre si e
    # foram unificadas dentro de resolver_turma_por_nome (ver MINOR 1 do
    # review de 06/08/2026).
    turma_id, turma_canonica, erro = resolver_turma_por_nome(
        nome_turma,
        sugestao_extra=(
            "Confira o nome com o professor, ou crie a turma antes com "
            "criar_turma."
        ),
        sala=_texto(argumentos.get("sala")),
    )
    if erro:
        return erro

    aulas, erro = _normalizar_grade(argumentos.get("aulas"))
    if erro is not None:
        return {"ok": False, "erro": erro}

    if not argumentos.get("confirmado"):
        resumo = (
            f"Vou adicionar {len(aulas)} aula(s) na grade da turma "
            f"{turma_canonica}:\n\n"
            + formatar_tabela(
                ["DIA", "HORÁRIO", "MATÉRIA"], _linhas_da_grade(aulas)
            )
        )
        return pedir_confirmacao(resumo, {"turma": turma_canonica, "aulas": aulas})

    gravadas, falharam = _gravar_grade(turma_id, aulas)
    return {
        "ok": True,
        "turma": turma_canonica,
        "aulas_gravadas": gravadas,
        "aulas_que_falharam": falharam,
        "aviso": (
            "Diga ao professor APENAS as aulas que estão em 'aulas_gravadas'. "
            "As de 'aulas_que_falharam' NÃO entraram — mostre o motivo de cada "
            "uma (conflito de horário na sala é o caso comum). Aula com "
            "sem_materia=true entrou sem matéria porque ela não está "
            "cadastrada; a ferramenta não cria matéria."
        ),
    }
