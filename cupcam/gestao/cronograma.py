"""Cronograma do bimestre: distribui conteudos pelas aulas reais (feature F9).

POR QUE ESTA FEATURE EXISTE
---------------------------
O produto inteiro era um retrovisor. Todo modulo respondia sobre o passado —
como foi a aula, o que foi dado, onde parei, quem faltou. O `ia/continuidade.py`
chega a ter uma trava EXPLICITA impedindo o modelo de dizer o que vem depois.

O F9 abre o eixo do futuro, e e' a base dos outros tres (F10 alerta de atraso,
F11 sugestao da proxima aula, F12 preparacao da semana). Sem cronograma,
nenhum deles existe.

O QUE O APP FAZ QUE O PROFESSOR NAO CONSEGUE
--------------------------------------------
Ele sabe quantas aulas DE VERDADE existem entre duas datas.

O professor planeja "14 aulas" no papel e descobre em novembro que tinha 11 —
porque teve feriado, semana de prova, conselho e jogo. Aqui a grade e o
calendario ja' estao no banco, entao a conta sai certa antes de virar problema.

A GRADE E' RECORRENTE, O CRONOGRAMA E' DE DATAS
-----------------------------------------------
`aulas` guarda a grade SEMANAL (dia_semana + horario), nao datas absolutas.
Projetar as datas reais do bimestre a partir dessa recorrencia e' o coracao
deste modulo — e o ponto onde errar um dia da semana desloca o bimestre
inteiro.

ATENCAO AO DIA DA SEMANA: este projeto usa a convencao do SQLite
(`strftime('%w')`), com 0 = DOMINGO. O `date.weekday()` do Python usa 0 =
SEGUNDA. Misturar os dois desloca tudo em um dia — por isso a conversao mora
num lugar so', em `_dia_semana_do_projeto`.

DESLIGAR UMA DATA NAO E' O MESMO QUE APAGAR O CONTEUDO
-------------------------------------------------------
Feriado e semana de prova sao datas EXCLUIDAS: a aula nao acontece, mas o
conteudo que estava nela precisa ir pra frente, nao sumir. Por isso a exclusao
redistribui em vez de deletar.
"""

import datetime
import json

from cupcam.persistencia.banco import get_connection, inicializar_banco

# Teto de itens de um cronograma. Bimestre real tem 10-25 conteudos; o teto
# existe pra colar de um PDF inteiro por engano nao criar mil linhas.
LIMITE_DE_ITENS = 200

LIMITE_TITULO = 200


class TurmaInexistenteError(ValueError):
    """Turma nao encontrada. Vira 404 na camada web."""


class CronogramaInvalidoError(ValueError):
    """Periodo ou itens invalidos. Vira 422 na camada web."""


def _preparar_banco():
    """Garante que as tabelas existem.

    A API NAO roda migracao ao subir — em 24/08/2026 a rota da F6 respondeu 500
    em producao por exatamente isso, com a suite inteira verde.
    """
    inicializar_banco()


def _dia_semana_do_projeto(data):
    """Converte um `date` do Python pra convencao do projeto (0 = domingo).

    `date.weekday()` devolve 0 pra SEGUNDA; o banco guarda 0 pra DOMINGO,
    seguindo `strftime('%w')` do SQLite. A conversao vive so' aqui: espalhada,
    um esquecimento deslocaria o cronograma inteiro em um dia, e o erro so'
    apareceria quando alguem conferisse a data de uma aula na mao.
    """
    return (data.weekday() + 1) % 7


def _para_data(texto):
    try:
        return datetime.date.fromisoformat(texto)
    except (TypeError, ValueError):
        raise CronogramaInvalidoError(
            f"data invalida: {texto!r}. Use o formato AAAA-MM-DD."
        ) from None


def datas_das_aulas(turma_id, inicio, fim, excecoes=()):
    """As datas em que esta turma TEM aula entre inicio e fim.

    Projeta a grade semanal sobre o calendario: para cada dia do periodo, ve se
    existe aula da turma naquele dia da semana. Uma turma com aula na terca e na
    quinta gera duas datas por semana.

    `excecoes` sao datas (AAAA-MM-DD) que nao contam — feriado, semana de prova,
    conselho. Elas somem da lista, e e' por isso que a contagem final costuma
    ser menor que "semanas x aulas por semana", que e' a conta que o professor
    faz de cabeca.

    As aulas marcadas como CANCELADAS na agenda tambem somem, e essa e' a
    ligacao entre as duas telas: o que o professor risca na agenda deixa de
    contar no plano. A diferenca e' o alcance — a excecao desliga o dia
    inteiro, o cancelamento desliga uma aula numa data.

    Devolve lista de dicts com data, aula_id, horario e materia, em ordem
    cronologica. Turma sem grade devolve lista vazia — nao e' erro: turma pode
    nascer sem grade, e o cronograma dela simplesmente nao tem onde encaixar.
    """
    _preparar_banco()
    data_inicio = _para_data(inicio)
    data_fim = _para_data(fim)
    if data_fim < data_inicio:
        raise CronogramaInvalidoError("o fim do periodo nao pode ser antes do inicio.")

    fora = {str(d) for d in excecoes}

    with get_connection() as conn:
        grade = conn.execute(
            """SELECT a.id, a.dia_semana, a.hora_inicio, a.hora_fim,
                      m.nome AS materia
                 FROM aulas a
                 LEFT JOIN materias m ON m.id = a.materia_id
                WHERE a.turma_id = ?
             ORDER BY a.dia_semana, a.hora_inicio""",
            (turma_id,),
        ).fetchall()

        # As aulas canceladas na AGENDA (gestao/agenda.py) tambem nao contam.
        #
        # POR QUE ISSO E' SEPARADO DE `excecoes`: a excecao desliga o DIA
        # inteiro (feriado, semana de prova) e o professor a digita ao montar o
        # cronograma. Isto aqui e' por AULA numa data — ele marcou na agenda
        # que a aula de terca 14h nao aconteceu, e o cronograma nao pode
        # continuar contando com ela.
        #
        # Sem esta juncao, cancelar uma aula na agenda nao mexeria no plano: o
        # professor veria a aula riscada na tela e o cronograma seguiria
        # dizendo que o conteudo dela foi dado — que e' justamente o "nao
        # conectado com a agenda" que a agenda existe pra resolver.
        canceladas = conn.execute(
            """SELECT aula_id, data
                 FROM agenda_eventos
                WHERE tipo = 'cancelada'
                  AND aula_id IS NOT NULL
                  AND data BETWEEN ? AND ?""",
            (data_inicio.isoformat(), data_fim.isoformat()),
        ).fetchall()

    # (aula_id, data): a mesma aula segue acontecendo nas outras datas.
    aulas_canceladas = {(linha["aula_id"], linha["data"]) for linha in canceladas}

    if not grade:
        return []

    por_dia = {}
    for linha in grade:
        por_dia.setdefault(linha["dia_semana"], []).append(linha)

    datas = []
    dia = data_inicio
    um_dia = datetime.timedelta(days=1)
    while dia <= data_fim:
        texto = dia.isoformat()
        if texto not in fora:
            for linha in por_dia.get(_dia_semana_do_projeto(dia), []):
                if (linha["id"], texto) in aulas_canceladas:
                    continue
                datas.append(
                    {
                        "data": texto,
                        "aula_id": linha["id"],
                        "hora_inicio": linha["hora_inicio"],
                        "hora_fim": linha["hora_fim"],
                        "materia": linha["materia"],
                    }
                )
        dia += um_dia
    return datas


def _um_encontro_por_dia(datas):
    """Colapsa as aulas do mesmo dia num encontro so'.

    MEDIDO CONTRA O BANCO REAL em 24/08/2026: a turma 7 tem CINCO aulas na
    mesma segunda (07:00, 07:45, 08:30, 10:25, 11:50) — sao os tempos de aula do
    dia, nao dias diferentes. Distribuindo um conteudo por SLOT, os quatro
    conteudos de um bimestre inteiro caiam todos em 03/08, e a F11 respondia
    "nao ha proxima aula" porque tudo ja' tinha passado.

    O professor planeja por DIA de encontro com a turma ("na segunda dou
    genetica"), nao por horario. Um conteudo por dia e' a unidade que ele usa.

    Fica o primeiro horario do dia como referencia: e' quando o encontro
    comeca, e e' a ele que o `aula_id` do item deve apontar.
    """
    por_data = {}
    for aula in datas:
        # As datas ja' vem em ordem cronologica e, dentro do dia, por horario —
        # entao o primeiro visto e' o mais cedo.
        por_data.setdefault(aula["data"], aula)
    return list(por_data.values())


def _validar_itens(itens):
    """Normaliza a lista de conteudos que o professor colou."""
    if not itens:
        raise CronogramaInvalidoError(
            "informe pelo menos um conteudo pra distribuir."
        )
    if len(itens) > LIMITE_DE_ITENS:
        raise CronogramaInvalidoError(
            f"cronograma com {len(itens)} itens passa do teto de {LIMITE_DE_ITENS}. "
            "Confira se nao colou o documento inteiro por engano."
        )

    limpos = []
    for item in itens:
        titulo = (item or "").strip()[:LIMITE_TITULO]
        if titulo:
            limpos.append(titulo)
    if not limpos:
        raise CronogramaInvalidoError("todos os conteudos vieram vazios.")
    return limpos


def _distribuir(itens, datas):
    """Reparte os conteudos pelas datas disponiveis.

    Um conteudo por aula enquanto houver aula. Sobrando conteudo, os excedentes
    ficam SEM data — e e' assim que o professor descobre, em fevereiro, que o
    bimestre nao cabe. Esconder isso empurrando dois conteudos pra mesma aula
    faria o problema aparecer so' em novembro.

    Sobrando aula, as ultimas ficam vazias, o que tambem e' informacao util
    (espaco pra revisao, prova, recuperacao).
    """
    distribuidos = []
    for indice, titulo in enumerate(itens):
        if indice < len(datas):
            aula = datas[indice]
            distribuidos.append(
                {
                    "ordem": indice,
                    "titulo": titulo,
                    "data": aula["data"],
                    "aula_id": aula["aula_id"],
                    "materia": aula["materia"],
                }
            )
        else:
            distribuidos.append(
                {
                    "ordem": indice,
                    "titulo": titulo,
                    "data": None,
                    "aula_id": None,
                    "materia": None,
                }
            )
    return distribuidos


def montar_cronograma(turma_id, inicio, fim, itens, excecoes=(), periodo=None):
    """Distribui os conteudos pelas aulas reais do periodo, SEM gravar.

    Previa: o professor ve como ficaria antes de salvar. E' aqui que ele
    descobre que planejou 14 conteudos e so' tem 11 aulas.
    """
    _preparar_banco()
    with get_connection() as conn:
        if conn.execute(
            "SELECT id FROM turmas WHERE id = ?", (turma_id,)
        ).fetchone() is None:
            raise TurmaInexistenteError(f"turma {turma_id} nao encontrada")

    limpos = _validar_itens(itens)
    # Um conteudo por DIA de encontro, nao por slot de horario: uma turma com
    # cinco tempos na mesma segunda tem UM encontro naquele dia, nao cinco.
    datas = _um_encontro_por_dia(datas_das_aulas(turma_id, inicio, fim, excecoes))
    distribuidos = _distribuir(limpos, datas)
    sem_data = [item for item in distribuidos if item["data"] is None]

    return {
        "turma_id": turma_id,
        "periodo": periodo,
        "inicio": inicio,
        "fim": fim,
        "aulas_disponiveis": len(datas),
        "conteudos": len(limpos),
        "itens": distribuidos,
        # O par de numeros que muda a decisao do professor. `cabe` falso e' o
        # aviso que a feature inteira existe pra dar.
        "cabe": not sem_data,
        "conteudos_sem_data": len(sem_data),
        "aulas_sobrando": max(0, len(datas) - len(limpos)),
    }


def salvar_cronograma(turma_id, inicio, fim, itens, excecoes=(), periodo=None):
    """Grava o cronograma da turma pro periodo. Substitui o anterior do MESMO
    periodo, se houver.

    Substituir e nao acumular: o professor que refaz o cronograma do 3o
    bimestre esta corrigindo o mesmo plano, nao criando um segundo. Dois
    cronogramas ativos pro mesmo periodo fariam o alerta de atraso (F10) nao
    saber contra qual comparar.
    """
    previa = montar_cronograma(turma_id, inicio, fim, itens, excecoes, periodo)

    with get_connection() as conn:
        conn.execute(
            "DELETE FROM cronogramas WHERE turma_id = ? AND inicio = ? AND fim = ?",
            (turma_id, inicio, fim),
        )
        cronograma_id = conn.execute(
            """INSERT INTO cronogramas
                   (turma_id, periodo, inicio, fim, excecoes_json, criado_em)
               VALUES (?, ?, ?, ?, ?, datetime('now', 'localtime'))""",
            (turma_id, periodo, inicio, fim, json.dumps(sorted(str(d) for d in excecoes))),
        ).lastrowid

        for item in previa["itens"]:
            conn.execute(
                """INSERT INTO cronograma_itens
                       (cronograma_id, ordem, titulo, data_prevista, aula_id)
                   VALUES (?, ?, ?, ?, ?)""",
                (cronograma_id, item["ordem"], item["titulo"], item["data"],
                 item["aula_id"]),
            )

    return buscar_cronograma(turma_id, inicio, fim)


def buscar_cronograma(turma_id, inicio=None, fim=None):
    """O cronograma da turma. Sem periodo, devolve o mais recente.

    None quando a turma nao tem cronograma nenhum — e' o caso normal antes de o
    professor montar o primeiro, nao um erro.
    """
    _preparar_banco()
    with get_connection() as conn:
        if inicio and fim:
            cabecalho = conn.execute(
                "SELECT * FROM cronogramas WHERE turma_id = ? AND inicio = ? AND fim = ?",
                (turma_id, inicio, fim),
            ).fetchone()
        else:
            cabecalho = conn.execute(
                "SELECT * FROM cronogramas WHERE turma_id = ? "
                "ORDER BY inicio DESC, id DESC LIMIT 1",
                (turma_id,),
            ).fetchone()

        if cabecalho is None:
            return None

        itens = conn.execute(
            """SELECT i.ordem, i.titulo, i.data_prevista, i.aula_id,
                      m.nome AS materia
                 FROM cronograma_itens i
                 LEFT JOIN aulas a ON a.id = i.aula_id
                 LEFT JOIN materias m ON m.id = a.materia_id
                WHERE i.cronograma_id = ?
             ORDER BY i.ordem""",
            (cabecalho["id"],),
        ).fetchall()

    lista = [
        {
            "ordem": item["ordem"],
            "titulo": item["titulo"],
            "data": item["data_prevista"],
            "aula_id": item["aula_id"],
            "materia": item["materia"],
        }
        for item in itens
    ]
    sem_data = [item for item in lista if item["data"] is None]

    return {
        "id": cabecalho["id"],
        "turma_id": cabecalho["turma_id"],
        "periodo": cabecalho["periodo"],
        "inicio": cabecalho["inicio"],
        "fim": cabecalho["fim"],
        "excecoes": json.loads(cabecalho["excecoes_json"] or "[]"),
        "criado_em": cabecalho["criado_em"],
        "itens": lista,
        "conteudos": len(lista),
        "cabe": not sem_data,
        "conteudos_sem_data": len(sem_data),
    }


def remover_cronograma(turma_id, inicio, fim):
    """Apaga o cronograma daquele periodo. True se havia algum."""
    _preparar_banco()
    with get_connection() as conn:
        return conn.execute(
            "DELETE FROM cronogramas WHERE turma_id = ? AND inicio = ? AND fim = ?",
            (turma_id, inicio, fim),
        ).rowcount > 0
