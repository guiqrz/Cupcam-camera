"""Plano de aula e anexo de material didatico, POR ENCONTRO.

Plano e' o texto livre que o professor escreve pra si mesmo na agenda ("comecar
pelo experimento"). Anexo e' o arquivo que acompanha a aula — slide, PDF de
exercicio, imagem.

Os dois pertencem a um ENCONTRO — o par (aula da grade, data) —, e nao a' aula
da grade sozinha. A distincao e' o assunto deste modulo:

- `aulas` e' a GRADE: "toda terca 14h tem Biologia". Uma linha, que se repete.
- Um ENCONTRO e' uma terca especifica: 02/09, 09/09, 16/09.

Ate 01/09/2026 o plano morava em `aulas.plano` e o anexo tinha indice unico por
`aula_id`, entao o que o professor escrevia numa terca aparecia em todas elas —
e o material da terca seguinte APAGAVA o da anterior. Preparacao e' de um dia,
nao do semestre.

`data` e' OPCIONAL em toda funcao publica daqui. Sem ela, a operacao cai no
encontro daquela aula NA SEMANA CORRENTE, e e' isso que mantem as rotas antigas
(sem `?data=`) funcionando enquanto front e backend nao sobem juntos.

POR QUE SEMANA CORRENTE, e nao "proxima ocorrencia" (medido em 01/09/2026): a
LEITURA da grade ancora na semana exibida, cujo default e' a semana corrente
(ver domingo_da_semana em persistencia/consultas.py). Ancorar a ESCRITA na
proxima ocorrencia fazia as duas divergirem sempre que o dia da aula ja' tivesse
passado — numa terca, escrever o plano de uma aula de segunda gravava no dia 07
e a tela lia o dia 31, entao o professor salvava e via o campo continuar vazio.
Escrita e leitura tem que usar a MESMA ancora.
"""

from datetime import date, datetime, timedelta

from cupcam.persistencia.banco import get_connection, inicializar_banco


class AulaInexistenteError(ValueError):
    """Aula da grade nao encontrada. Vira 404 na camada web."""


class DataInvalidaError(ValueError):
    """Data fora do formato AAAA-MM-DD. Vira 400 na camada web."""


def _validar_data(data):
    """Confere o formato "AAAA-MM-DD" e devolve a string aparada.

    A data entra em chave unica e em WHERE: aceitar "2/9/26" ao lado de
    "2026-09-02" criaria dois encontros para o mesmo dia, e a tela mostraria
    um e gravaria no outro. Barrar na entrada e' mais barato que descobrir
    depois qual das duas linhas e' a boa.
    """
    texto = (data or "").strip()
    try:
        date.fromisoformat(texto)
    except ValueError as erro:
        raise DataInvalidaError(f"data invalida: {data!r} (use AAAA-MM-DD)") from erro
    return texto


def encontro_da_semana_corrente(dia_semana, hoje=None):
    """Data "AAAA-MM-DD" em que `dia_semana` cai na semana de `hoje`.

    E' o destino das chamadas SEM data — a rota antiga, que nao sabe de
    encontro. Pode ser um dia JA' PASSADO nesta semana, e e' isso mesmo: e' o
    encontro que a tela esta mostrando, e escrita e leitura precisam apontar
    pro mesmo dia (ver o cabecalho do modulo).

    Semana ancorada no DOMINGO, igual a data_do_encontro_na_semana em banco.py
    e ao domingo_da_semana em consultas.py — as tres precisam concordar, senao
    o mesmo encontro ganha duas datas.

    `dia_semana` e' 0=domingo..6=sabado (convencao do projeto e do getDay() do
    JavaScript), nao a do weekday() do Python — dai o isoweekday() % 7.
    """
    hoje = hoje or date.today()
    domingo = hoje - timedelta(days=hoje.isoweekday() % 7)
    return (domingo + timedelta(days=dia_semana)).isoformat()


def _resolver_data(conn, aula_id, data):
    """A data do encontro que a operacao deve tocar.

    Com `data`, ela mesma (validada). Sem, o encontro da aula na semana
    corrente. Levanta AulaInexistenteError quando a aula nao existe — o que faz
    esta funcao servir tambem de checagem de existencia.
    """
    linha = conn.execute(
        "SELECT dia_semana FROM aulas WHERE id = ?", (aula_id,)
    ).fetchone()
    if linha is None:
        raise AulaInexistenteError(f"aula {aula_id} nao existe.")
    if data is not None:
        return _validar_data(data)
    return encontro_da_semana_corrente(linha["dia_semana"])


def _preparar_banco():
    """Garante que a coluna `plano` e a tabela `aula_anexos` existem.

    Toda funcao publica deste modulo chama isto antes de tocar o banco, igual
    ao que turmas/aulas/alunos/materias ja fazem. A API NAO roda migracao ao
    subir: num banco criado antes destas estruturas, a consulta quebraria com
    "no such column: plano" — e o teste com fixture nao pega, porque a fixture
    chama inicializar_banco() ela mesma. Ver o mesmo defeito em lembretes.py.
    """
    inicializar_banco()


def definir_plano(aula_id, texto, data=None):
    """Grava o plano de UM ENCONTRO da aula. Texto vazio limpa o plano.

    `data` ausente = proxima ocorrencia (ver o cabecalho do modulo).

    O texto e' aparado: espaco em volta e' ruido de digitacao. Encontro sem
    plano guarda string vazia, nunca NULL — ver o comentario da coluna em
    banco.py.

    Escreve NOS DOIS lugares: na linha do encontro (`aula_conteudos`, que e' o
    que a agenda le') e em `aulas.plano` (a coluna antiga). A copia existe pra
    que uma tela ou script que ainda leia a coluna nao mostre texto velho — ela
    guarda o plano do ULTIMO encontro editado, que e' a melhor aproximacao
    possivel de "o plano desta aula" para quem nao sabe de datas.
    """
    limpo = texto.strip()
    _preparar_banco()
    with get_connection() as conn:
        dia = _resolver_data(conn, aula_id, data)
        conn.execute(
            "INSERT INTO aula_conteudos (aula_id, data, plano) VALUES (?, ?, ?) "
            "ON CONFLICT (aula_id, data) DO UPDATE SET plano = excluded.plano",
            (aula_id, dia, limpo),
        )
        conn.execute("UPDATE aulas SET plano = ? WHERE id = ?", (limpo, aula_id))


def buscar_plano(aula_id, data=None):
    """O plano de um encontro. String vazia quando nao ha' nada escrito.

    Vazio e' o padrao correto e nao um erro: a maior parte dos encontros nunca
    recebe plano, e e' isso que faz cada semana nascer limpa.
    """
    _preparar_banco()
    with get_connection() as conn:
        dia = _resolver_data(conn, aula_id, data)
        linha = conn.execute(
            "SELECT plano FROM aula_conteudos WHERE aula_id = ? AND data = ?",
            (aula_id, dia),
        ).fetchone()
    return (linha["plano"] if linha is not None else "") or ""


def salvar_anexo(aula_id, nome, tipo, conteudo, data=None):
    """Guarda (ou SUBSTITUI) o anexo de UM ENCONTRO. Devolve o id da linha.

    Substituicao e' o comportamento certo aqui, nao um efeito colateral: o
    indice unico em (aula_id, data) permite um anexo por ENCONTRO, e a tela
    mostra um so'. Enviar outro no MESMO dia troca o que estava la'; enviar
    num dia diferente nao encosta no anterior — era exatamente esse o defeito
    ate 01/09/2026, quando a chave era so' `aula_id`.
    """
    _preparar_banco()
    with get_connection() as conn:
        dia = _resolver_data(conn, aula_id, data)
        conn.execute(
            "DELETE FROM aula_anexos WHERE aula_id = ? AND data = ?", (aula_id, dia)
        )
        cursor = conn.execute(
            "INSERT INTO aula_anexos (aula_id, data, nome, tipo, tamanho, conteudo, enviado_em) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                aula_id,
                dia,
                nome,
                tipo,
                len(conteudo),
                conteudo,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        return cursor.lastrowid


class LinkInvalidoError(ValueError):
    """URL de material que nao serve (esquema fora de http/https, vazia, longa)."""


# Espelha ESQUEMAS_DE_LINK e LIMITE_URL em gestao/agenda.py: a regra do link e'
# a mesma nas duas telas, e divergir faria o mesmo endereco ser aceito num lugar
# e recusado no outro.
ESQUEMAS_DE_LINK = ("http://", "https://")
LIMITE_URL = 2000
LIMITE_NOME_DO_LINK = 200


def salvar_link(aula_id, url, nome=None, data=None):
    """Guarda (ou SUBSTITUI) o material de UM ENCONTRO como LINK. Devolve o id.

    Substitui pelo mesmo motivo de salvar_anexo: e' UM material por ENCONTRO.
    Um link novo troca o que estava naquele dia, arquivo ou link.

    So' http/https: a URL volta pra tela dentro de um href, e um `javascript:`
    ali executaria no navegador do professor. A trava fica na GRAVACAO — filtrar
    ao mostrar depende de todo lugar que mostra lembrar de filtrar.
    """
    endereco = (url or "").strip()
    if not endereco:
        raise LinkInvalidoError("o link e' obrigatorio")
    if len(endereco) > LIMITE_URL:
        raise LinkInvalidoError(f"o link passa de {LIMITE_URL} caracteres")
    if not endereco.lower().startswith(ESQUEMAS_DE_LINK):
        raise LinkInvalidoError("o link precisa comecar com http:// ou https://")

    rotulo = (nome or "").strip()
    if not rotulo:
        # Sem nome, o dominio diz mais que "link": "docs.google.com" ja' conta
        # ao professor o que ele vai abrir.
        rotulo = endereco.split("://", 1)[-1].split("/", 1)[0] or "link"
    rotulo = rotulo[:LIMITE_NOME_DO_LINK]

    _preparar_banco()
    with get_connection() as conn:
        dia = _resolver_data(conn, aula_id, data)
        conn.execute(
            "DELETE FROM aula_anexos WHERE aula_id = ? AND data = ?", (aula_id, dia)
        )
        cursor = conn.execute(
            "INSERT INTO aula_anexos (aula_id, data, nome, tipo, tamanho, conteudo, url, enviado_em) "
            "VALUES (?, ?, ?, 'link', 0, NULL, ?, ?)",
            (
                aula_id,
                dia,
                rotulo,
                endereco,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        return cursor.lastrowid


def buscar_anexo(aula_id, data=None):
    """Anexo completo de um encontro, com o binario. None quando nao ha'.

    Quem so' precisa do NOME (a agenda) nao deve chamar isto: use a consulta da
    agenda, que traz metadado sem carregar o BLOB.

    SEM `data`, ha' um segundo caminho depois do encontro da semana corrente:
    se aquele dia nao tem anexo, devolve o MAIS RECENTE da aula. Isto e' pro link antigo
    (`/aulas/12/anexo`, sem data) que ja' esta na mao do professor ou num
    e-mail: sem a busca de reserva, ele passaria a devolver 404 assim que a
    semana virasse. Com `data` explicita nao ha' reserva nenhuma — pedir um dia
    e receber outro seria pior que receber nada.
    """
    _preparar_banco()
    with get_connection() as conn:
        dia = _resolver_data(conn, aula_id, data)
        linha = conn.execute(
            "SELECT nome, tipo, tamanho, conteudo, url, enviado_em "
            "FROM aula_anexos WHERE aula_id = ? AND data = ?",
            (aula_id, dia),
        ).fetchone()
        if linha is None and data is None:
            linha = conn.execute(
                "SELECT nome, tipo, tamanho, conteudo, url, enviado_em "
                "FROM aula_anexos WHERE aula_id = ? ORDER BY data DESC, id DESC LIMIT 1",
                (aula_id,),
            ).fetchone()
    return dict(linha) if linha is not None else None


def remover_anexo(aula_id, data=None):
    """Apaga o anexo de um encontro. Devolve True se havia algo pra apagar.

    SEM `data`, apaga so' o da semana corrente — nunca os outros encontros.
    Um DELETE sem data apagaria o semestre inteiro de material do professor
    por causa de um clique numa semana so'.
    """
    _preparar_banco()
    with get_connection() as conn:
        dia = _resolver_data(conn, aula_id, data)
        cursor = conn.execute(
            "DELETE FROM aula_anexos WHERE aula_id = ? AND data = ?", (aula_id, dia)
        )
        return cursor.rowcount > 0
