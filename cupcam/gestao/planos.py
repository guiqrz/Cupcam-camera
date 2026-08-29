"""Plano de aula e anexo de material didatico.

Plano e' o texto livre que o professor escreve pra si mesmo na agenda ("comecar
pelo experimento"). Anexo e' o arquivo que acompanha a aula — slide, PDF de
exercicio, imagem.

Os dois pertencem a AULA DA GRADE (tabela `aulas`), nao a sessao gravada: sao
preparacao, existem antes de a camera ligar e continuam valendo em toda repeticao
semanal daquela aula.
"""

from datetime import datetime

from cupcam.persistencia.banco import get_connection, inicializar_banco


class AulaInexistenteError(ValueError):
    """Aula da grade nao encontrada. Vira 404 na camada web."""


def _preparar_banco():
    """Garante que a coluna `plano` e a tabela `aula_anexos` existem.

    Toda funcao publica deste modulo chama isto antes de tocar o banco, igual
    ao que turmas/aulas/alunos/materias ja fazem. A API NAO roda migracao ao
    subir: num banco criado antes destas estruturas, a consulta quebraria com
    "no such column: plano" — e o teste com fixture nao pega, porque a fixture
    chama inicializar_banco() ela mesma. Ver o mesmo defeito em lembretes.py.
    """
    inicializar_banco()


def _garantir_que_a_aula_existe(conn, aula_id):
    linha = conn.execute("SELECT id FROM aulas WHERE id = ?", (aula_id,)).fetchone()
    if linha is None:
        raise AulaInexistenteError(f"aula {aula_id} nao existe.")


def definir_plano(aula_id, texto):
    """Grava o plano da aula. Texto vazio limpa o plano.

    O texto e' aparado: espaco em volta e' ruido de digitacao. Aula sem plano
    guarda string vazia, nunca NULL — ver o comentario da coluna em banco.py.
    """
    _preparar_banco()
    with get_connection() as conn:
        _garantir_que_a_aula_existe(conn, aula_id)
        conn.execute(
            "UPDATE aulas SET plano = ? WHERE id = ?", (texto.strip(), aula_id)
        )


def salvar_anexo(aula_id, nome, tipo, conteudo):
    """Guarda (ou SUBSTITUI) o anexo da aula. Devolve o id da linha.

    Substituicao e' o comportamento certo aqui, nao um efeito colateral: o
    indice unico em aula_id permite um anexo por aula, e a tela mostra um so'.
    Enviar outro troca o que estava la'.
    """
    _preparar_banco()
    with get_connection() as conn:
        _garantir_que_a_aula_existe(conn, aula_id)
        conn.execute("DELETE FROM aula_anexos WHERE aula_id = ?", (aula_id,))
        cursor = conn.execute(
            "INSERT INTO aula_anexos (aula_id, nome, tipo, tamanho, conteudo, enviado_em) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (aula_id, nome, tipo, len(conteudo), conteudo, datetime.now().isoformat(timespec="seconds")),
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


def salvar_link(aula_id, url, nome=None):
    """Guarda (ou SUBSTITUI) o material da aula como LINK. Devolve o id.

    Substitui pelo mesmo motivo de salvar_anexo: e' UM material por aula. Um
    link novo troca o que estava la', arquivo ou link.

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
        _garantir_que_a_aula_existe(conn, aula_id)
        conn.execute("DELETE FROM aula_anexos WHERE aula_id = ?", (aula_id,))
        cursor = conn.execute(
            "INSERT INTO aula_anexos (aula_id, nome, tipo, tamanho, conteudo, url, enviado_em) "
            "VALUES (?, ?, 'link', 0, NULL, ?, ?)",
            (
                aula_id,
                rotulo,
                endereco,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        return cursor.lastrowid


def buscar_anexo(aula_id):
    """Anexo completo da aula, com o binario. None quando nao ha'.

    Quem so' precisa do NOME (a agenda) nao deve chamar isto: use a consulta da
    agenda, que traz metadado sem carregar o BLOB.
    """
    _preparar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT nome, tipo, tamanho, conteudo, url, enviado_em "
            "FROM aula_anexos WHERE aula_id = ?",
            (aula_id,),
        ).fetchone()
    return dict(linha) if linha is not None else None


def remover_anexo(aula_id):
    """Apaga o anexo da aula. Devolve True se havia algo pra apagar."""
    _preparar_banco()
    with get_connection() as conn:
        cursor = conn.execute("DELETE FROM aula_anexos WHERE aula_id = ?", (aula_id,))
        return cursor.rowcount > 0
