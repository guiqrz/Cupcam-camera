"""Ferramenta que le o conteudo registrado das aulas (feature E).

Arquivo proprio, e nao mais uma funcao em consulta.py: consulta.py responde
sobre turma e aluno (quem esta onde), esta responde sobre CONTEUDO — dominios
diferentes, e aquele arquivo ja carrega quatro ferramentas.

POR QUE ESTA FERRAMENTA NAO CHAMA IA
------------------------------------
Ela le o banco e devolve os registros. Quem redige o material e' o Cup AI, na
conversa, com esses registros na frente. Isso e' o que mantem o material
auditavel: o professor ve de onde cada parte saiu, e uma frase que nao esta
nos registros e' visivelmente invencao.

POR QUE A TRAVA AQUI E' A MAIS DURA DO PROJETO
----------------------------------------------
As outras oito ferramentas erram pra dentro: cadastram aluno errado, o
professor ve na tela e corrige. Esta erra pra FORA — o material sai do app e
vai pro aluno estudar pra prova. E o pedido ("material pra estudar") e' convite
direto a produzir algo COMPLETO, que e' exatamente o que os registros reais nao
sao: leitura do banco em 06/08/2026 achou tres de seis linhas com
fonte='nenhuma'.

Dai as duas regras que governam o retorno:

1. Aula sem registro e' DECLARADA (`aulas_sem_registro`), nunca escondida.
2. Quantidade e' quantas aulas ACONTECERAM, nao quantas tem registro. Buscar
   mais pra tras pra completar mudaria em silencio o intervalo que o professor
   pediu, e o aluno estudaria materia de duas semanas atras.
"""

from cupcam.gestao import escopo as esc
from cupcam.ia.continuidade import FONTE_SEM_MATERIAL, aulas_uteis
from cupcam.ia.ferramentas._comum import _texto, resolver_turma_por_nome
from cupcam.persistencia.banco import (
    listar_sessoes_da_turma_com_conteudo,
    listar_sessoes_por_id_com_conteudo,
)

# Quantas aulas pra tras quando o professor nao diz. Tres cobre "a materia da
# prova" sem encher o contexto do modelo.
QUANTIDADE_PADRAO = 3

# Teto. Existe por dois motivos: o prompt cresce a cada aula (custo e
# diluicao), e material que varre o semestre inteiro vira resumo generico.
QUANTIDADE_MAXIMA = 10


def _quantidade_valida(valor):
    """Inteiro entre 1 e QUANTIDADE_MAXIMA. Qualquer outra coisa vira o padrao.

    Nao levanta excecao: o modelo as vezes manda "três" ou None, e recusar a
    busca inteira por causa do parametro opcional seria pior que assumir o
    padrao — o professor pediu material, nao uma aula de tipagem.
    """
    if isinstance(valor, bool) or not isinstance(valor, int):
        return QUANTIDADE_PADRAO
    if valor < 1:
        return QUANTIDADE_PADRAO
    return min(valor, QUANTIDADE_MAXIMA)


def _sessao_ids_validos(valor):
    """Lista de ids inteiros, ou None quando nao ha pedido por anexo.

    Devolve `(ids, erro)`. Ao contrario de `_quantidade_valida`, que assume o
    padrao quando o modelo erra o tipo, aqui um valor invalido RECUSA: o padrao
    de "quantidade" e' um palpite inofensivo, mas ignorar um `sessao_ids` que
    veio torto significaria montar material de aulas diferentes das que o
    professor anexou — e ele nao teria como perceber.

    `bool` e' checado antes de `int` porque em Python `True` e' `int` e viraria
    a sessao de id 1, silenciosamente.
    """
    if valor is None:
        return None, None

    if not isinstance(valor, (list, tuple)):
        return None, {
            "ok": False,
            "erro": (
                "sessao_ids deve ser uma lista de números (os ids das aulas "
                "anexadas). Se o professor não anexou aulas, omita o campo."
            ),
        }

    ids = []
    for bruto in valor:
        if isinstance(bruto, bool) or not isinstance(bruto, int):
            return None, {
                "ok": False,
                "erro": (
                    f"sessao_ids tem um valor inválido ({bruto!r}). Use apenas "
                    "os ids numéricos das aulas anexadas — nunca invente um id."
                ),
            }
        ids.append(bruto)

    # Lista vazia e' AUSENCIA, nao pedido: o modelo manda [] com frequencia
    # quando o professor nao anexou nada, e recusar seria quebrar o caminho
    # normal por causa de um campo que ele nem devia ter mandado.
    if not ids:
        return None, None

    # Ordem preservada, duplicata fora: anexar a mesma aula duas vezes nao pode
    # repetir a materia dela no material do aluno.
    return list(dict.fromkeys(ids)), None


def _data_da_aula(registro):
    """So' a data (YYYY-MM-DD) de `sessao_iniciada_em`, que vem com horario.

    Horario nao entra: o material e' do aluno, e "aula de 06/08" e' o que ele
    reconhece. String vazia quando a sessao nao tem data — nao deveria
    acontecer (`iniciada_em` e' NOT NULL), mas quem le nao pode quebrar por
    isso.
    """
    bruto = (registro.get("sessao_iniciada_em") or "").strip()
    return bruto[:10]


def _motivo_da_ausencia(registro):
    """Por que esta aula nao tem material aproveitavel.

    Tres casos, e a distincao importa pro professor porque so' em dois deles
    ha algo que ele possa fazer na tela do relatorio:

    - sem LINHA nenhuma em conteudos_aula (`id` None): a aula nunca foi
      processada — nao ha transcricao nem quadro capturado, e as vezes nem
      chegou a rodar o registro (falha na leitura da sessao, ou aula de antes
      da feature C). E' o caso dominante no banco real (27 de 34 sessoes em
      06/08/2026).
    - linha existe, fonte 'nenhuma': foi processada e nao achou material.
    - linha existe, fonte valida, mas os campos de conteudo ficaram vazios: a
      IA rodou e nao achou o que registrar (ex.: aula que so' falou de
      chamada).

    Os dois ultimos casos o professor PODE preencher na mao; o primeiro ele
    so' pode registrar se a aula for reprocessada.
    """
    if registro.get("id") is None:
        return "aula sem transcrição nem quadro capturado"
    if (registro.get("fonte") or "").strip() == FONTE_SEM_MATERIAL:
        return "aula sem transcrição nem quadro capturado"
    return "a aula foi registrada, mas sem conteúdo pedagógico anotado"


def _buscar_conteudo_das_aulas(argumentos):
    """Conteudo registrado das ultimas N aulas de uma turma.

    Devolve as aulas COM registro e, separadamente, as que o professor pediu e
    nao tem — ver a docstring do modulo pra por que a segunda lista existe.
    """
    nome_turma = _texto(argumentos.get("turma"))
    if not nome_turma:
        return {
            "ok": False,
            "erro": "informe a turma das aulas. Não invente o nome dela.",
        }

    turma_id, turma_canonica, erro = resolver_turma_por_nome(
        nome_turma, sala=_texto(argumentos.get("sala"))
    )
    if erro:
        return erro

    sessao_ids, erro_ids = _sessao_ids_validos(argumentos.get("sessao_ids"))
    if erro_ids:
        return erro_ids

    if sessao_ids is not None:
        # Os dois caminhos sao EXCLUSIVOS. Com os dois preenchidos nao da' pra
        # saber se o professor quer as aulas que anexou ou as ultimas N — e
        # escolher um em silencio entregaria material de um intervalo que ele
        # nao pediu.
        if argumentos.get("quantidade") is not None:
            return {
                "ok": False,
                "erro": (
                    "não dá para usar 'quantidade' junto com aulas anexadas. "
                    "Use as aulas que o professor anexou, ou pergunte a ele "
                    "quantas aulas quer — nunca as duas coisas."
                ),
            }

        registros = listar_sessoes_por_id_com_conteudo(
            sessao_ids, turma_id=turma_id, professor_id=esc.professor_filtrado_atual()
        )

        # Comparar os tamanhos e' o que revela id inexistente OU sessao de
        # outra turma: os dois somem da consulta do mesmo jeito. Recusa em vez
        # de seguir com as que sobraram — material a menos, sem aviso, e' o
        # modo de falha que a feature E inteira existe pra impedir.
        if len(registros) != len(sessao_ids):
            achados = {registro.get("sessao_id") for registro in registros}
            faltando = [str(i) for i in sessao_ids if i not in achados]
            return {
                "ok": False,
                "erro": (
                    f"não encontrei estas aulas na turma {turma_canonica}: "
                    f"{', '.join(faltando)}. Confira se as aulas anexadas são "
                    "mesmo dessa turma antes de montar o material."
                ),
            }

        quantidade = len(registros)
    else:
        quantidade = _quantidade_valida(argumentos.get("quantidade"))

        # Le exatamente as N ultimas SESSOES que ACONTECERAM (nao as N ultimas
        # com linha de conteudo — listar_conteudos_da_turma faria o corte a
        # partir da linha, e uma sessao sem linha nenhuma sumiria em silencio,
        # deixando uma aula mais antiga entrar no lugar dela sem aviso). O
        # corte e' aqui, antes do filtro de aula util: e' o que impede a busca
        # de andar pra tras pra completar a conta.
        registros = listar_sessoes_da_turma_com_conteudo(
            turma_id, limite=quantidade, professor_id=esc.professor_filtrado_atual()
        )

    # Reusa o filtro da feature D de proposito. Duas regras de "aula util"
    # fariam a tela do 'onde parei' e este material discordarem sobre o que
    # existe no historico da turma.
    #
    # `limite=None` E' OBRIGATORIO AQUI — nao e' redundancia (achado no review
    # de 09/08/2026). `aulas_uteis` tem `limite=LIMITE_DE_AULAS` (5) como
    # PADRAO, pro card "onde parei" da feature D, que mostra poucas aulas.
    # Omitir o argumento ATIVA esse teto em vez de desliga-lo, e aqui o teto e'
    # `QUANTIDADE_MAXIMA` (10). O estrago nao era so' material a menos: as
    # aulas cortadas caem em `registros - uteis`, ou seja, viram
    # `aulas_sem_registro`, e o `aviso` passa a AFIRMAR ao professor que elas
    # nao tinham conteudo registrado — quando tinham. Esconder aula COM
    # registro e mentir no aviso sao as duas travas que esta ferramenta existe
    # pra sustentar, e o professor nao tem como auditar nenhuma das duas.
    #
    # `registros` ja' veio cortado nas N sessoes certas (por `limite=quantidade`
    # na consulta, ou pelos `sessao_ids` que ele anexou), entao o corte correto
    # ja aconteceu antes desta linha.
    uteis = aulas_uteis(registros, limite=None)
    # Identidade por objeto, nao pelo `id` da linha de conteudo: sessao sem
    # linha nenhuma tem `id` None, e duas delas colidiriam num set de ids.
    ids_uteis = {id(registro) for registro in uteis}

    if not uteis:
        # O texto muda com o caminho: dizer "as últimas 2 aulas" pra quem
        # anexou aulas especificas descreveria um pedido que ele nao fez.
        quais = (
            f"nenhuma das {quantidade} aulas anexadas"
            if sessao_ids is not None
            else f"nenhuma das últimas {quantidade} aulas"
        )
        return {
            "ok": False,
            "erro": (
                f"{quais} da turma {turma_canonica} tem conteúdo registrado. "
                "Diga isso ao professor e sugira que ele registre o conteúdo "
                "na tela do relatório da aula — não monte o material sem "
                "esses registros."
            ),
        }

    aulas = [
        {
            "data": _data_da_aula(registro),
            "materia": registro.get("materia"),
            "topicos": registro.get("topicos") or [],
            "resumo": (registro.get("resumo") or "").strip(),
            "ate_onde": (registro.get("ate_onde") or "").strip(),
        }
        for registro in uteis
    ]

    sem_registro = [
        {"data": _data_da_aula(registro), "motivo": _motivo_da_ausencia(registro)}
        for registro in registros
        if id(registro) not in ids_uteis
    ]

    # Materia mais frequente entre as aulas aproveitadas. So' quando UMA
    # materia domina E toda aula aproveitada tem materia conhecida: turma com
    # duas materias no intervalo nao tem "a" materia, e uma aula sem materia
    # (sessao fora da grade) e' um terco desconhecido que a media simples
    # esconderia — afirmar a materia das outras duas poria um rotulo parcial
    # no material do aluno.
    materias = [aula["materia"] for aula in aulas if aula["materia"]]
    predominante = None
    if len(materias) == len(aulas) and len(set(materias)) == 1:
        predominante = materias[0]

    resposta = {
        "ok": True,
        "turma": turma_canonica,
        "materia_predominante": predominante,
        "aulas": aulas,
        "aulas_sem_registro": sem_registro,
    }

    if sem_registro:
        # Instrucao, nao decoracao: sem esta frase o modelo trata a lista menor
        # como o intervalo inteiro e o professor nunca fica sabendo do buraco.
        origem = "aulas anexadas" if sessao_ids is not None else f"últimas {quantidade} aulas"
        resposta["aviso"] = (
            f"{len(sem_registro)} das {origem} não têm conteúdo registrado e "
            "ficaram de fora. DIGA isso ao professor, citando as datas, antes "
            "de entregar o material."
        )

    return resposta
