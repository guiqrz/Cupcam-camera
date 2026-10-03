"""Eventos com DATA da agenda do professor.

POR QUE ESTE MODULO EXISTE
--------------------------
A tabela `aulas` nao tem data. Ela guarda dia da semana (0-6), hora e materia:
e' um horario que SE REPETE, nao um calendario. Isso basta pra responder "que
aula eu tenho nas segundas", mas nao responde nada sobre um dia ESPECIFICO —
e por isso navegar entre semanas mostrava o mesmo dado toda semana.

AS DUAS CAMADAS
---------------
    aulas           a REGRA   -- "toda segunda, 14h, Biologia"
    agenda_eventos  a EXCECAO -- "nesta segunda (12/09) tem prova"

A grade NAO e' copiada pra ca'. Materializar cada aula de cada data viraria
centenas de linhas por bimestre, e mudar o horario da turma obrigaria a
reescrever todas elas. A grade continua sendo uma regra que se aplica; aqui
mora so' o que FOGE dela num dia.

OS QUATRO TIPOS
---------------
    nota       aparece no dia, nao mexe na grade      ("trazer o projetor")
    prova      destaca o dia                          ("prova do 3o bimestre")
    cancelada  risca a aula da grade naquele dia      (feriado, reuniao)
    extra      acrescenta aula que nao esta na grade   (reposicao)

EVENTO PESSOAL
--------------
`turma_id` NULL e' um evento que nao pertence a turma nenhuma ("reuniao 16h").
Ele aparece na visao consolidada e em nenhuma turma especifica — a agenda do
professor tambem tem o que nao e' aula.
"""

import datetime

from cupcam.gestao import escopo as esc
from cupcam.persistencia.banco import get_connection, inicializar_banco

# Os unicos tipos aceitos. Lista fechada de proposito: cada um tem um efeito
# DIFERENTE na tela (riscar, destacar, acrescentar), e um tipo desconhecido
# vindo do banco nao teria como ser desenhado.
TIPOS = ("nota", "prova", "cancelada", "extra")

# Tipos que falam de uma AULA da grade, e por isso exigem `aula_id`.
#
# 'cancelada' sem aula nao tem o que riscar, e viraria um evento invisivel: o
# professor marcaria o feriado, nada mudaria na tela, e ele so' descobriria no
# dia. Melhor recusar na entrada.
TIPOS_QUE_EXIGEM_AULA = ("cancelada",)

LIMITE_TITULO = 120
LIMITE_DESCRICAO = 2000

# Um anexo e' UM ARQUIVO OU UM LINK (29/08/2026). Aqui mora a parte do link.
LIMITE_URL = 2000
LIMITE_NOME_DO_ANEXO = 200

# So' http e https. A lista e' fechada por SEGURANCA, nao por comodidade: a URL
# volta pra tela dentro de um href, e um `javascript:` ali executaria no
# navegador do professor. Recusar no gravar e' a unica trava que vale — filtrar
# na hora de mostrar depende de todo lugar que mostra lembrar de filtrar.
ESQUEMAS_DE_LINK = ("http://", "https://")


class ErroDeAgenda(ValueError):
    """Entrada invalida. A API traduz em 422 com a mensagem."""


def _validar_data(valor):
    """Aceita 'AAAA-MM-DD' e devolve o `date`. Recusa qualquer outra forma.

    Validar aqui, e nao so' na API: a data e' a chave de leitura da agenda
    inteira (o indice `idx_agenda_eventos_data`), e uma linha com data torta
    nunca mais apareceria em consulta nenhuma — sumiria em silencio.
    """
    if not isinstance(valor, str) or not valor.strip():
        raise ErroDeAgenda("a data e' obrigatoria (formato AAAA-MM-DD)")
    try:
        return datetime.date.fromisoformat(valor.strip())
    except ValueError:
        raise ErroDeAgenda("data precisa estar no formato AAAA-MM-DD") from None


def _validar_tipo(valor):
    if valor not in TIPOS:
        aceitos = ", ".join(TIPOS)
        raise ErroDeAgenda(f"tipo precisa ser um destes: {aceitos}")
    return valor


def _validar_titulo(valor):
    titulo = (valor or "").strip()
    if not titulo:
        raise ErroDeAgenda("o titulo e' obrigatorio")
    if len(titulo) > LIMITE_TITULO:
        raise ErroDeAgenda(f"o titulo passa de {LIMITE_TITULO} caracteres")
    return titulo


def _validar_descricao(valor):
    descricao = (valor or "").strip()
    if len(descricao) > LIMITE_DESCRICAO:
        raise ErroDeAgenda(f"a descricao passa de {LIMITE_DESCRICAO} caracteres")
    return descricao


def _validar_url(valor):
    """URL de anexo-link: obrigatoria, http(s), dentro do limite."""
    url = (valor or "").strip()
    if not url:
        raise ErroDeAgenda("o link e' obrigatorio")
    if len(url) > LIMITE_URL:
        raise ErroDeAgenda(f"o link passa de {LIMITE_URL} caracteres")
    if not url.lower().startswith(ESQUEMAS_DE_LINK):
        raise ErroDeAgenda("o link precisa comecar com http:// ou https://")
    return url


def _nome_do_link(valor, url):
    """Nome que aparece na lista. Vazio cai no dominio do proprio link."""
    nome = (valor or "").strip()
    if nome:
        return nome[:LIMITE_NOME_DO_ANEXO]
    # Sem nome, o dominio diz mais que "link": "docs.google.com" ja' conta ao
    # professor o que ele vai abrir.
    sem_esquema = url.split("://", 1)[-1]
    return (sem_esquema.split("/", 1)[0] or "link")[:LIMITE_NOME_DO_ANEXO]


def anexar_link(evento_id, url, nome=None):
    """Anexa um LINK ao evento. Devolve o id do anexo, ou None se o evento sumiu.

    O par arquivo/link e' exclusivo e o CHECK do banco garante isso: aqui
    `conteudo` vai NULL de proposito. `tamanho` 0 e' honesto — nao ha bytes
    guardados; o que existe e' um endereco.
    """
    endereco = _validar_url(url)
    rotulo = _nome_do_link(nome, endereco)

    inicializar_banco()
    with get_connection() as conn:
        existe = conn.execute(
            "SELECT 1 FROM agenda_eventos WHERE id = ?", (evento_id,)
        ).fetchone()
        if not existe:
            return None
        cursor = conn.execute(
            """INSERT INTO agenda_anexos
                   (evento_id, nome, tipo, tamanho, conteudo, url, enviado_em)
               VALUES (?, ?, 'link', 0, NULL, ?, ?)""",
            (
                evento_id,
                rotulo,
                endereco,
                datetime.datetime.now().isoformat(timespec="seconds"),
            ),
        )
        return cursor.lastrowid


def listar_anexos(evento_id):
    """Anexos do evento, arquivos e links juntos, do mais antigo pro mais novo.

    NAO traz a coluna `conteudo`: a lista e' pra desenhar a tela, e carregar o
    BLOB de cada anexo pra mostrar um nome seria trafegar megabytes a' toa. O
    download busca o conteudo por id, quando o professor clica.
    """
    inicializar_banco()
    with get_connection() as conn:
        linhas = conn.execute(
            """SELECT id, nome, tipo, tamanho, url, enviado_em
                 FROM agenda_anexos
                WHERE evento_id = ?
             ORDER BY id""",
            (evento_id,),
        ).fetchall()
    return [
        {
            "id": linha["id"],
            "nome": linha["nome"],
            "tipo": linha["tipo"],
            "tamanho": linha["tamanho"],
            "url": linha["url"],
            # O discriminante que a tela usa pra decidir icone e acao do clique.
            # Explicito, e nao deduzido de `url != null` no front: uniao
            # discriminada evita que cada tela invente sua propria regra.
            "eh_link": linha["url"] is not None,
            "enviado_em": linha["enviado_em"],
        }
        for linha in linhas
    ]


def _garantir_coerencia(conn, tipo, turma_id, aula_id):
    """Recusa combinacoes que a tela nao saberia desenhar.

    Sao tres regras, e cada uma existe por um sintoma diferente:

    1. 'cancelada' PRECISA de aula — sem ela nao ha o que riscar.
    2. A aula precisa existir, e precisa ser DA TURMA informada: cancelar a
       aula de outra turma riscaria um bloco que o professor nem esta vendo.
    3. A turma precisa existir. Sem esta checagem o evento ficaria orfao e
       sumiria da tela sem erro nenhum.
    """
    if tipo in TIPOS_QUE_EXIGEM_AULA and aula_id is None:
        raise ErroDeAgenda(
            f"evento do tipo '{tipo}' precisa dizer qual aula (aula_id)"
        )

    if turma_id is not None:
        existe = conn.execute(
            "SELECT 1 FROM turmas WHERE id = ?", (turma_id,)
        ).fetchone()
        if not existe:
            raise ErroDeAgenda(f"turma {turma_id} nao encontrada")

    if aula_id is not None:
        aula = conn.execute(
            "SELECT turma_id FROM aulas WHERE id = ?", (aula_id,)
        ).fetchone()
        if not aula:
            raise ErroDeAgenda(f"aula {aula_id} nao encontrada")
        if turma_id is not None and aula["turma_id"] != turma_id:
            raise ErroDeAgenda(
                f"a aula {aula_id} nao e' da turma {turma_id}"
            )


def _linha_em_dicionario(linha):
    return {
        "id": linha["id"],
        "turma_id": linha["turma_id"],
        "aula_id": linha["aula_id"],
        "data": linha["data"],
        "tipo": linha["tipo"],
        "titulo": linha["titulo"],
        "descricao": linha["descricao"],
        "criado_em": linha["criado_em"],
        "anexos": linha["anexos"] if "anexos" in linha.keys() else 0,
    }


def listar_eventos(inicio, fim, turma_id=None, incluir_pessoais=True, escopo=None):
    """Eventos entre `inicio` e `fim` (inclusive), em ordem de data e hora.

    UMA consulta pro periodo inteiro, nunca uma por dia. Contra o Turso cada
    comando custa ~1,8 s: sete consultas pra desenhar uma semana seriam 12 s de
    espera — foi assim que a lentidao de 21/08/2026 aconteceu.

    `incluir_pessoais` traz junto os eventos sem turma. Ligado por padrao
    porque, olhando uma semana, o professor quer ver a reuniao das 16h ao lado
    das aulas; a tela de UMA turma e' que pode querer desligar.

    `escopo` (papeis, 03/10/2026): so' os eventos de quem pede. None = todos.
    """
    inicializar_banco()
    de = _validar_data(inicio)
    ate = _validar_data(fim)
    if ate < de:
        raise ErroDeAgenda("o fim do periodo vem antes do inicio")

    condicoes = ["e.data BETWEEN ? AND ?"]
    parametros = [de.isoformat(), ate.isoformat()]

    if turma_id is not None:
        if incluir_pessoais:
            condicoes.append("(e.turma_id = ? OR e.turma_id IS NULL)")
        else:
            condicoes.append("e.turma_id = ?")
        parametros.append(turma_id)
    elif not incluir_pessoais:
        condicoes.append("e.turma_id IS NOT NULL")

    if escopo is not None:
        clausula, extra = esc.filtro_do_criador(escopo, "e.professor_id")
        condicoes.append(clausula)
        parametros.extend(extra)

    with get_connection() as conn:
        linhas = conn.execute(
            f"""SELECT e.*,
                       (SELECT COUNT(*) FROM agenda_anexos an
                         WHERE an.evento_id = e.id) AS anexos
                  FROM agenda_eventos e
                 WHERE {' AND '.join(condicoes)}
              ORDER BY e.data, e.id""",
            parametros,
        ).fetchall()

    return [_linha_em_dicionario(linha) for linha in linhas]


def buscar_evento(evento_id):
    """Um evento pelo id, ou None."""
    inicializar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            """SELECT e.*,
                      (SELECT COUNT(*) FROM agenda_anexos an
                        WHERE an.evento_id = e.id) AS anexos
                 FROM agenda_eventos e
                WHERE e.id = ?""",
            (evento_id,),
        ).fetchone()
    return _linha_em_dicionario(linha) if linha else None


def criar_evento(data, tipo, titulo, turma_id=None, aula_id=None, descricao="",
                 professor_id=None):
    """Cria um evento e devolve o id.

    `turma_id` None e' evento PESSOAL — ver o cabecalho do modulo.
    `professor_id`: quem criou (qualquer papel). None = sem dono (da administracao).
    """
    inicializar_banco()
    dia = _validar_data(data)
    tipo = _validar_tipo(tipo)
    titulo = _validar_titulo(titulo)
    descricao = _validar_descricao(descricao)

    with get_connection() as conn:
        _garantir_coerencia(conn, tipo, turma_id, aula_id)
        cursor = conn.execute(
            """INSERT INTO agenda_eventos
                   (turma_id, aula_id, data, tipo, titulo, descricao, criado_em,
                professor_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                turma_id,
                aula_id,
                dia.isoformat(),
                tipo,
                titulo,
                descricao,
                datetime.datetime.now().isoformat(timespec="seconds"),
                professor_id,
            ),
        )
        return cursor.lastrowid


def editar_evento(evento_id, data, tipo, titulo, turma_id=None, aula_id=None,
                  descricao=""):
    """Substitui os campos do evento. Devolve False se ele nao existe.

    Substituicao TOTAL, como o PUT das outras rotas do projeto: omitir um campo
    o limpa. Quem chama sempre manda tudo.
    """
    inicializar_banco()
    dia = _validar_data(data)
    tipo = _validar_tipo(tipo)
    titulo = _validar_titulo(titulo)
    descricao = _validar_descricao(descricao)

    with get_connection() as conn:
        existe = conn.execute(
            "SELECT 1 FROM agenda_eventos WHERE id = ?", (evento_id,)
        ).fetchone()
        if not existe:
            return False

        _garantir_coerencia(conn, tipo, turma_id, aula_id)
        conn.execute(
            """UPDATE agenda_eventos
                  SET turma_id = ?, aula_id = ?, data = ?, tipo = ?,
                      titulo = ?, descricao = ?
                WHERE id = ?""",
            (
                turma_id,
                aula_id,
                dia.isoformat(),
                tipo,
                titulo,
                descricao,
                evento_id,
            ),
        )
        return True


def apagar_evento(evento_id):
    """Apaga o evento. Devolve False se ele nao existia.

    Os anexos vao junto pelo ON DELETE CASCADE do schema — mas o SQLite so'
    honra a chave estrangeira com `PRAGMA foreign_keys = ON`, que get_connection
    ja' liga. O DELETE explicito abaixo cobre o banco que estiver sem o pragma:
    anexo orfao seria BLOB ocupando espaco pra sempre, invisivel na tela.
    """
    inicializar_banco()
    with get_connection() as conn:
        existe = conn.execute(
            "SELECT 1 FROM agenda_eventos WHERE id = ?", (evento_id,)
        ).fetchone()
        if not existe:
            return False
        conn.execute("DELETE FROM agenda_anexos WHERE evento_id = ?", (evento_id,))
        conn.execute("DELETE FROM agenda_eventos WHERE id = ?", (evento_id,))
        return True
