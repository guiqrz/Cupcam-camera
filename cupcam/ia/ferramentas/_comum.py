"""Pecas compartilhadas pelas ferramentas do Cup AI.

Existe pra o portao de confirmacao e a normalizacao de campo nao serem
reescritos em cada modulo de ferramenta: tres copias de "nunca gravar sem
confirmar" sao tres lugares onde a trava pode ser afrouxada por engano.
"""

import unicodedata
from collections import namedtuple

from cupcam.gestao import escopo as esc
from cupcam.persistencia.banco import get_connection

# Campos que o professor PRECISA fornecer. Nenhum deles tem default nem e'
# deduzido: e' o contrato de "a IA nao inventa dado de aluno".
_CAMPOS_OBRIGATORIOS = ("ra", "nome", "turma")


def _texto(valor):
    """Normaliza um campo vindo do modelo: str limpa, ou "" se ausente/vazio.

    Fala transcrita costuma trazer espaco sobrando, e o modelo as vezes manda
    None ou numero no lugar de string. String vazia (ou so' espaco) e' tratada
    como campo FALTANDO, nao como valor.
    """
    if valor is None:
        return ""
    return str(valor).strip()


def turmas_visiveis(conn):
    """Linhas (id, nome, sala_id) das turmas que a conta em curso enxerga.

    Papeis (03/10/2026): professor so' ve as turmas onde da' aula; coordenacao,
    admin e chamadas sem escopo (testes, scripts) veem todas. TODA ferramenta
    que acha turma por nome passa por aqui -- e' o que impede o professor de
    chegar, pelo chat, aos alunos e as aulas de uma turma que nao e' dele.
    """
    escopo = esc.escopo_atual()
    if escopo is None or not escopo.e_professor:
        return conn.execute("SELECT id, nome, sala_id FROM turmas ORDER BY nome").fetchall()
    return conn.execute(
        "SELECT id, nome, sala_id FROM turmas WHERE id IN "
        "(SELECT turma_id FROM aulas WHERE professor_id = ?) ORDER BY nome",
        (escopo.usuario_id,),
    ).fetchall()


def _sem_acento(texto):
    """Normaliza pra busca: o professor fala "antonio" e o banco tem "Antônio".

    Movida de consulta.py em 06/08/2026 pra ser reusada tambem na busca de
    turma por nome (resolver_turma_por_nome) — o mesmo "3a"/"3A" que ja
    ignorava maiuscula precisa ignorar acento pelo mesmo motivo.
    """
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).lower()


def _buscar_turma_por_nome(nome):
    """turma_id pelo nome EXATO (sem diferenciar maiuscula/acento). None se nao existir.

    Uso restrito: SO' a checagem de duplicata em turma.py (`_criar_turma`),
    que precisa saber se um nome especifico ja esta em uso antes de criar uma
    turma nova. Ali, match PARCIAL seria o bug — criar a turma "8A" acharia
    "Turma 8A" e recusaria a criacao de uma turma legitimamente diferente.

    Toda ferramenta que busca "a turma que o professor citou" (pra listar
    aluno, ver grade, etc.) deve usar `resolver_turma_por_nome`, que aceita
    nome parcial. Esta funcao aqui NUNCA deve virar parcial.
    """
    alvo = _sem_acento(nome)
    with get_connection() as conn:
        linhas = conn.execute("SELECT id, nome FROM turmas").fetchall()
    for linha in linhas:
        if _sem_acento(linha["nome"]) == alvo:
            return linha["id"]
    return None


# Piso do match parcial: nome informado com menos de 2 caracteres nunca
# resolve por substring (regra 1, exata, continua valendo pra qualquer
# tamanho). Ver MINOR 2 do review de 06/08/2026 — sem piso, "a" ou "2" batem
# com varias turmas de qualquer escola razoavelmente grande (no banco real
# deste professor, "a" bate com 3 e "2" com 4), e a lista de candidatas no
# erro cresce sem ajudar ninguem. E' seguro sem o piso (a ambiguidade sempre
# recusa, nunca escolhe errado) — o piso e' so' pra nao degradar a mensagem.
_TAMANHO_MINIMO_PARCIAL = 2

# Resultado de resolver_turma_por_nome: quando `erro` e' None, `turma_id` e
# `nome` estao preenchidos (o nome CANONICO do banco, nao o que o professor
# digitou); quando ha' erro, os outros dois sao None. Um helper que devolve o
# erro PRONTO, em vez de so' uma lista de candidatas, evita que os 6
# chamadores montem a mesma mensagem de "pergunte ao professor" seis vezes.
#
# O campo `nome` existe pra fechar o furo achado no review de 06/08/2026:
# a tabela de confirmacao (formatar_tabela) e o resumo que o professor le
# antes de confirmar tem que mostrar o nome REAL da turma, nao o que ele
# digitou — com match parcial, "8A" e "Turma 8A" podem ser textos diferentes,
# e formatar_tabela existe exatamente pra nao deixar a tela mentir sobre o
# que vai ser gravado (ver docstring de formatar_tabela). Custo zero: a query
# ja' traz `nome` junto de `id`.
ResultadoBuscaTurma = namedtuple("ResultadoBuscaTurma", ["turma_id", "nome", "erro"])


def _erro_de_ambiguidade(nome_pedido, candidatas):
    """Recusa pronta pro modelo quando mais de uma turma bate com o nome.

    Cada candidata sai com a SALA junto ("Turma 8A (sala_8A)"). O nome sozinho
    nao serve: `turmas.nome` nao tem UNIQUE, e o banco real do professor em
    06/08/2026 tinha duas turmas chamadas exatamente 'Turma 8A' — a mensagem
    virava "bate com: 'Turma 8A', 'Turma 8A'", que nao da ao professor nenhum
    criterio pra escolher. Sala e' o que distingue turma neste modelo (a camera
    fica fisicamente numa sala) e e' o que ele reconhece.
    """
    descritas = ", ".join(
        f"{linha['nome']!r} (sala {linha['sala_id']})" for linha in candidatas
    )
    return {
        "ok": False,
        "erro": (
            f"{nome_pedido!r} bate com mais de uma turma cadastrada: {descritas}. "
            "Pergunte ao professor qual delas é — não escolha sozinho. "
            "Quando ele responder, chame esta ferramenta de novo passando "
            "também o parâmetro 'sala' com a sala que ele disse."
        ),
    }


def resolver_turma_por_nome(nome, sugestao_extra=None, sala=None):
    """Acha a turma que o professor citou, com match parcial quando precisa.

    `sala`, quando informada, filtra as turmas ANTES de qualquer regra de nome
    (ver "Por que a sala existe", abaixo). Sala que nao existe RECUSA — nunca
    reexecuta ignorando o filtro.

    A regra, nesta ordem:

    1. Nome EXATO sempre ganha (ignorando maiuscula e acento) — mesmo que ele
       tambem fosse substring de outro nome cadastrado. Se DUAS turmas tem o
       mesmo nome exato, recusa igual ao parcial ambiguo: `turmas.nome` nao tem
       UNIQUE, e o banco real tinha duas 'Turma 8A' em 06/08/2026 — devolver a
       primeira seria escolher sozinho pela porta que ninguem trancou.
    2. Se nao ha exato, o nome informado tem pelo menos _TAMANHO_MINIMO_PARCIAL
       caracteres, E e' substring de EXATAMENTE UMA turma, essa turma resolve.
       E' o caso real de 06/08/2026: o professor pediu "material da Turma 8A",
       o modelo chamou a ferramenta com turma="8A", e a turma esta cadastrada
       como "Turma 8A" — recusar por causa disso e' pedantismo, nao seguranca
       (mesmo raciocinio do case-insensitive que ja existia).
    3. Se o nome bate com MAIS DE UMA turma por substring, a busca RECUSA e
       devolve as candidatas — nunca escolhe sozinha.
    4. Nome parcial com MENOS de _TAMANHO_MINIMO_PARCIAL caracteres nunca
       resolve por substring, mesmo se so' uma turma bater — recusa pedindo o
       nome mais completo (ver MINOR 2 do review: sem este piso, "a" bate com
       varias turmas numa escola normal, e viraria uma lista de candidatas
       enorme, ou pior, resolveria sozinho numa escola com poucas turmas).

    ## Por que o parcial ambiguo recusa em vez de escolher

    No banco real deste professor (06/08/2026) existem `'32TB - Biologia'` e
    `'32TB - Teste'`. Se o modelo chamar a ferramenta com turma="32TB", as
    DUAS batem por substring. Escolher uma na sorte (ou "a primeira") poria um
    aluno cadastrado na turma errada — e esse erro nao aparece na hora: ele so'
    aparece semanas depois, quando a chamada daquele dia mostrar um aluno que
    "nunca esteve" naquela turma. E' o mesmo principio de _buscar_aluno (que
    tambem recusa nome ambiguo) e de _achar_anexo (que recusa foto ambigua):
    quando ha' mais de uma resposta possivel, quem decide e' o professor, nao
    um palpite da ferramenta.

    ## Por que a sala existe (achado contra o Gemini real em 07/08/2026)

    A recusa por ambiguidade acima ja' citava a sala de cada candidata, mas o
    professor nao tinha como USAR essa informacao: a busca so' aceitava o nome,
    e as duas turmas do banco real se chamam exatamente 'Turma 8A'. Rodando o
    portao da feature E, o professor respondeu a pergunta do proprio sistema
    ("qual delas?") citando a sala — e recebeu a MESMA pergunta de volta. Um
    beco sem saida: o sistema pedia uma informacao que nao conseguia receber, e
    nenhuma resposta em linguagem natural resolvia.

    A sala e' o criterio certo pra isso porque e' o que distingue turma neste
    modelo (a camera fica fisicamente numa sala) e e' o que o professor
    reconhece — e' a mesma coisa que a mensagem de ambiguidade ja' mostrava a
    ele.

    O filtro roda ANTES das regras 1-4, e nao como mais uma regra: assim a sala
    restringe o universo e o que sobra passa pelas mesmas tres regras de
    sempre, valendo tanto no caminho exato quanto no parcial sem duplicar
    nenhuma delas.

    `sugestao_extra`, quando dado, e' anexado a mensagem de "turma nao
    encontrada" (nao a de ambiguidade). Existe porque uma ferramenta
    (adicionar_aulas) tem uma acao de recuperacao especifica ("crie a turma
    antes com criar_turma") que as outras nao tem — ver MINOR 1 do review.

    Retorna ResultadoBuscaTurma. `erro`, quando presente, ja vem no formato
    {"ok": False, "erro": "..."} pronto pra devolver ao modelo — os 6
    chamadores (aluno.py, consulta.py, material.py, turma.py) so' precisam
    checar `if resultado.erro: return resultado.erro`. Quando nao ha erro,
    use `resultado.nome` (nao o argumento `nome` original) em qualquer texto
    que va pra tela do professor — e' o nome canonico do banco.
    """
    alvo = _sem_acento(nome)
    with get_connection() as conn:
        linhas = turmas_visiveis(conn)

    # A sala filtra ANTES das regras de nome, entao ela restringe o universo
    # em vez de competir com o nome: o que sobra passa pelas mesmas tres regras
    # de sempre. E' o que faz a sala funcionar tanto no caminho exato quanto no
    # parcial sem duplicar nenhuma delas.
    sala_pedida = _texto(sala)
    if sala_pedida:
        alvo_sala = _sem_acento(sala_pedida)
        linhas = [
            linha for linha in linhas if _sem_acento(linha["sala_id"]) == alvo_sala
        ]
        if not linhas:
            # Recusa em vez de reexecutar sem o filtro. Ignorar a sala aqui
            # reabriria exatamente o furo que a regra de ambiguidade fecha: o
            # professor citou uma sala pensando numa turma especifica, e
            # resolver pela "que sobrou" seria escolher sozinho por ele.
            return ResultadoBuscaTurma(None, None, {
                "ok": False,
                "erro": (
                    f"não há turma cadastrada na sala {sala_pedida!r}. Confira "
                    "a sala com o professor, ou use listar_turmas para ver as "
                    "turmas que existem e em que sala cada uma fica."
                ),
            })

    exatas = [linha for linha in linhas if _sem_acento(linha["nome"]) == alvo]

    if len(exatas) == 1:
        return ResultadoBuscaTurma(exatas[0]["id"], exatas[0]["nome"], None)

    if len(exatas) > 1:
        return ResultadoBuscaTurma(None, None, _erro_de_ambiguidade(nome, exatas))

    if len(alvo) >= _TAMANHO_MINIMO_PARCIAL:
        candidatas = [linha for linha in linhas if alvo in _sem_acento(linha["nome"])]

        if len(candidatas) == 1:
            unica = candidatas[0]
            return ResultadoBuscaTurma(unica["id"], unica["nome"], None)

        if len(candidatas) > 1:
            return ResultadoBuscaTurma(None, None, _erro_de_ambiguidade(nome, candidatas))

    mensagem = (
        f"a turma {nome!r} não está cadastrada. Use listar_turmas para "
        "ver as que existem."
    )
    if sugestao_extra:
        mensagem += f" {sugestao_extra}"
    return ResultadoBuscaTurma(None, None, {"ok": False, "erro": mensagem})


def _achar_anexo(nome_pedido, anexos):
    """Acha o anexo pelo nome do arquivo, sem diferenciar maiuscula.

    A IA copia o nome do jeito que leu ("ANA.JPG" vs "ana.jpg"), e reprovar por
    causa disso seria pedantismo. None quando nao existe — e' o caso de a IA ter
    inventado um anexo que o professor nao mandou.

    ## O caso de UM anexo so'

    Quando ha exatamente uma foto na mensagem, ela e' devolvida mesmo que o
    nome nao bata. O modelo erra esse nome com frequencia: em 03/08/2026 ele
    mandava "file_0.png", e em 04/08/2026, ja com o nome real no prompt,
    mandou "input_file_0.png". Nos dois casos a foto certa estava ali, era a
    unica, e o cadastro falhava por causa do rotulo.

    Nao ha ambiguidade a resolver com uma foto so': "a foto" e' aquela. Com
    duas ou mais, o nome volta a ser exigido — ali um palpite gravaria a
    imagem de um aluno no cadastro de outro, que e' exatamente o dano que esta
    funcao existe pra impedir.
    """
    alvo = nome_pedido.lower()
    for anexo in anexos or []:
        if _texto(anexo.get("nome")).lower() == alvo:
            return anexo

    if len(anexos or []) == 1:
        return anexos[0]
    return None


def formatar_tabela(cabecalhos, linhas):
    """Monta uma tabela de largura fixa pro professor conferir antes de gravar.

    E' a ferramenta que redige, nao o modelo: numa lista de cinco alunos, deixar
    o modelo escrever a tabela e' deixa-lo omitir uma linha ou trocar um digito
    de RA sem que ninguem perceba. O texto daqui sai do MESMO dict que vai ser
    gravado.

    Levanta ValueError se alguma linha tiver numero diferente de valores que
    cabecalhos — uma coluna cortada em silencio seria a tabela mentindo sobre o
    que vai ser gravado, o mesmo dano que esta funcao tentaria impedir do lado
    do modelo. Nao ha' teste cobrindo esse caso, e erro de programacao de quem
    chama (montando a tabela errada), nao entrada do professor — entao estourar
    e' o certo.
    """
    if not linhas:
        return ""
    num_cabecalhos = len(cabecalhos)
    for i, linha in enumerate(linhas):
        if len(linha) != num_cabecalhos:
            raise ValueError(
                f"linha {i} tem {len(linha)} valores, mas cabecalhos tem "
                f"{num_cabecalhos}"
            )
    colunas = list(zip(cabecalhos, *linhas))
    larguras = [max(len(str(valor)) for valor in coluna) for coluna in colunas]
    def _linha(valores):
        partes = [
            str(valor).ljust(largura) for valor, largura in zip(valores, larguras)
        ]
        return "  ".join(partes).rstrip()
    return "\n".join([_linha(cabecalhos)] + [_linha(linha) for linha in linhas])


def pedir_confirmacao(resumo, proposta):
    """Primeira etapa de toda escrita: mostra o que sera' gravado e nao grava nada.

    ok=False de proposito — no vocabulario destas ferramentas ok=True significa
    "esta' no banco". Uma proposta que voltasse ok=True faria o modelo anunciar
    um cadastro que nao aconteceu, que e' exatamente o bug que originou o
    tool calling (02/08/2026).
    """
    return {
        "ok": False,
        "precisa_confirmacao": True,
        "resumo": resumo,
        "proposta": proposta,
        "erro": (
            "nada foi gravado ainda. Mostre o campo 'resumo' ao professor "
            "literalmente, sem reescrever nem resumir, e chame de novo com "
            "confirmado=true somente depois que ele confirmar."
        ),
    }
