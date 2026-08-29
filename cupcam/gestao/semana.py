"""Preparacao da semana: o que me espera (feature F12).

POR QUE ESTA FEATURE EXISTE
---------------------------
O professor brasileiro gasta 9,3 h por semana preparando aula — 2,2 h a mais
que em 2018, e acima da media da OCDE (7,4 h), segundo o TALIS 2024.

Boa parte disso nao e' preparar: e' RECONSTRUIR CONTEXTO. Abrir quatro lugares
diferentes pra lembrar onde parou em cada turma, o que planejou, e se ja'
anexou o material.

Esta tela responde "o que me espera" de uma vez so'.

O QUE ELA JUNTA — TUDO QUE JA' EXISTE
-------------------------------------
- a grade (aulas da semana, por dia)
- o cronograma (F9): o conteudo previsto pra cada aula
- os anexos e o plano de cada aula (gestao/planos.py)
- os lembretes soltos (gestao/lembretes.py)

Nao ha dado novo aqui. O valor e' inteiramente de JUNCAO — e' por isso que a
feature e' barata e mesmo assim util.

O QUE ELA APONTA
----------------
"Quarta, 9ª B: você planejou exercício de revisão e não tem material anexado."

O buraco entre o que foi planejado e o que esta pronto e' a informacao que
economiza o domingo a noite. Sem isso, ele so' descobre na hora da aula.
"""

import datetime

from cupcam.gestao import agenda
from cupcam.gestao.cronograma import _dia_semana_do_projeto
from cupcam.persistencia.banco import get_connection, inicializar_banco

DIAS_EM_PORTUGUES = {
    0: "domingo",
    1: "segunda-feira",
    2: "terça-feira",
    3: "quarta-feira",
    4: "quinta-feira",
    5: "sexta-feira",
    6: "sábado",
}


def _preparar_banco():
    inicializar_banco()


def _inicio_da_semana(dia):
    """Segunda-feira da semana em que `dia` cai.

    Semana comeca na SEGUNDA, nao no domingo: e' a semana escolar, e um
    professor que abre a tela no domingo a noite quer ver a semana que COMECA,
    nao a que esta acabando.
    """
    return dia - datetime.timedelta(days=dia.weekday())


def montar_semana(turma_id=None, referencia=None):
    """As aulas da semana, com o que esta pronto e o que falta.

    `turma_id` None traz todas as turmas — e' a visao de quem da' aula em
    varias. `referencia` e' qualquer dia da semana desejada (default: hoje).
    """
    _preparar_banco()
    hoje = referencia or datetime.date.today()
    segunda = _inicio_da_semana(hoje)
    domingo = segunda + datetime.timedelta(days=6)

    with get_connection() as conn:
        filtro = "WHERE a.turma_id = ?" if turma_id else ""
        parametros = (turma_id,) if turma_id else ()
        aulas = conn.execute(
            f"""SELECT a.id, a.turma_id, a.dia_semana, a.hora_inicio, a.hora_fim,
                       a.plano, t.nome AS turma, m.nome AS materia,
                       (SELECT COUNT(*) FROM aula_anexos an WHERE an.aula_id = a.id)
                           AS anexos
                  FROM aulas a
                  JOIN turmas t ON t.id = a.turma_id
                  LEFT JOIN materias m ON m.id = a.materia_id
                  {filtro}
              ORDER BY a.dia_semana, a.hora_inicio""",
            parametros,
        ).fetchall()

        # O cronograma entra por DATA: cada aula da semana pode ter um conteudo
        # previsto. Uma consulta so' pra semana inteira, em vez de uma por aula.
        previstos = conn.execute(
            """SELECT i.data_prevista, i.aula_id, i.titulo
                 FROM cronograma_itens i
                 JOIN cronogramas c ON c.id = i.cronograma_id
                WHERE i.data_prevista BETWEEN ? AND ?
                  AND (? IS NULL OR c.turma_id = ?)""",
            (segunda.isoformat(), domingo.isoformat(), turma_id, turma_id),
        ).fetchall()

    por_aula_e_data = {
        (linha["aula_id"], linha["data_prevista"]): linha["titulo"]
        for linha in previstos
    }

    # Os eventos COM DATA (gestao/agenda.py). Sao eles que fazem esta semana ser
    # diferente da proxima: a grade sozinha se repete pra sempre.
    #
    # Uma consulta pro periodo inteiro, pelo mesmo motivo do cronograma acima.
    eventos = agenda.listar_eventos(
        segunda.isoformat(), domingo.isoformat(), turma_id=turma_id
    )

    eventos_por_data = {}
    for evento in eventos:
        eventos_por_data.setdefault(evento["data"], []).append(evento)

    # Aulas riscadas: (aula_id, data) que tem um evento 'cancelada'.
    #
    # Guardado como conjunto, e nao lido do dicionario acima, porque a pergunta
    # "esta aula acontece neste dia?" e' feita uma vez por aula por dia — o
    # `in` de conjunto responde direto.
    canceladas = {
        (evento["aula_id"], evento["data"])
        for evento in eventos
        if evento["tipo"] == "cancelada" and evento["aula_id"] is not None
    }

    dias = []
    for deslocamento in range(7):
        data = segunda + datetime.timedelta(days=deslocamento)
        dia_projeto = _dia_semana_do_projeto(data)
        do_dia = []
        for aula in aulas:
            if aula["dia_semana"] != dia_projeto:
                continue
            plano = (aula["plano"] or "").strip()
            previsto = por_aula_e_data.get((aula["id"], data.isoformat()))
            cancelada = (aula["id"], data.isoformat()) in canceladas
            do_dia.append(
                {
                    "aula_id": aula["id"],
                    "turma_id": aula["turma_id"],
                    "turma": aula["turma"],
                    "materia": aula["materia"],
                    "hora_inicio": aula["hora_inicio"],
                    "hora_fim": aula["hora_fim"],
                    "conteudo_previsto": previsto,
                    "tem_plano": bool(plano),
                    "anexos": aula["anexos"],
                    # A aula esta na grade mas NAO acontece neste dia (feriado,
                    # reuniao). Ela continua aparecendo, riscada: sumir faria o
                    # professor achar que errou o dia.
                    "cancelada": cancelada,
                    # O buraco que a feature existe pra apontar: ha conteudo
                    # planejado e nada preparado pra ele.
                    #
                    # Aula cancelada nao entra: cobrar material de uma aula que
                    # nao vai acontecer e' ruido puro.
                    "falta_material": (
                        bool(previsto)
                        and not aula["anexos"]
                        and not plano
                        and not cancelada
                    ),
                }
            )

        do_dia_eventos = eventos_por_data.get(data.isoformat(), [])

        dias.append(
            {
                "data": data.isoformat(),
                "dia_semana": dia_projeto,
                "rotulo": DIAS_EM_PORTUGUES[dia_projeto],
                "e_hoje": data == hoje,
                "aulas": do_dia,
                # Tudo que tem data neste dia: nota, prova, reuniao pessoal, e
                # tambem o 'cancelada' que riscou a aula acima (a tela mostra o
                # motivo ao lado do bloco riscado).
                "eventos": do_dia_eventos,
            }
        )

    # Aula cancelada nao conta no total: a pergunta que o numero responde e'
    # "quantas aulas eu dou nesta semana", e uma aula de feriado nao e' uma
    # delas.
    total = sum(
        1 for dia in dias for aula in dia["aulas"] if not aula["cancelada"]
    )
    pendencias = [
        aula for dia in dias for aula in dia["aulas"] if aula["falta_material"]
    ]

    return {
        "inicio": segunda.isoformat(),
        "fim": domingo.isoformat(),
        "turma_id": turma_id,
        "dias": dias,
        "total_de_aulas": total,
        "aulas_sem_material": len(pendencias),
        "pendencias": pendencias,
        "total_de_eventos": len(eventos),
    }
