"""Ficha de apoio do aluno: laudo e adaptacoes (feature F8).

POR QUE ESTA FEATURE EXISTE
---------------------------
Hoje o professor descobre pelo boca a boca que tem um aluno com laudo na sala,
ou nao descobre. Chega em marco sem saber. A ficha poe essa informacao onde ele
ja' olha, junto da turma.

Ideia trazida pelo professor Chris em 24/08/2026.

DADO SENSIVEL — A CATEGORIA MAIS PROTEGIDA DA LGPD
--------------------------------------------------
Laudo de saude (TDAH, TEA, PCD, dislexia) e' DADO PESSOAL SENSIVEL pelo art.
5o, II da LGPD: categoria acima do dado pessoal comum, com base legal propria e
regime mais rigoroso.

O `CLAUDE.md` deste projeto manda parar e perguntar antes de qualquer uso novo
de dado individual. Esta feature foi apresentada com os limites abaixo e
aprovada explicitamente pelo dono em 24/08/2026.

AS TRAVAS, QUE NAO PODEM SER AFROUXADAS SEM DECISAO NOVA
--------------------------------------------------------
1. NUNCA cruza com engajamento. "Aluno com TEA teve 40% de atencao" e'
   exatamente o uso que o CLAUDE.md proibe — usar dado individual de forma que
   possa prejudicar ou pressionar. Nao existe funcao aqui que junte ficha com
   comportamento, e nao pode passar a existir.
2. NUNCA sai no diario de classe. O diario carrega presenca e conteudo, so'.
3. NUNCA entra em texto gerado por IA. O conselho (F2) e o boletim (F3) recebem
   material agregado da turma; ficha e' individual e de saude, e nao chega
   nem perto do prompt.
4. NUNCA e' exportada. Nao ha rota de exportacao, e nao deve haver.
5. Quem le: professor da turma e coordenacao. Nunca outro aluno.

O QUE ESTA TABELA GUARDA — E O QUE NAO GUARDA
----------------------------------------------
Guarda o que ajuda o professor a ENSINAR: que tipo de apoio o aluno precisa e
quais adaptacoes funcionam com ele.

NAO guarda: diagnostico clinico detalhado, medicacao, historico medico, nome de
profissional que atende, nem laudo digitalizado. Isso e' prontuario, vive na
secretaria da escola, e o professor nao precisa (nem deve) ver pra dar aula.
"""

import json

from cupcam.persistencia.banco import get_connection, inicializar_banco

# Tipos de apoio reconhecidos. Lista fechada de proposito: campo livre viraria
# depositario de diagnostico clinico escrito a mao, que e' justamente o que esta
# feature nao quer guardar.
#
# "outro" existe pra ficha nao ficar impossivel de preencher quando o caso real
# nao couber na lista — sem ele, alguem escreveria o laudo dentro das
# adaptacoes.
TIPOS_DE_APOIO = (
    "tdah",
    "tea",
    "dislexia",
    "discalculia",
    "deficiencia_visual",
    "deficiencia_auditiva",
    "deficiencia_fisica",
    "altas_habilidades",
    "outro",
)

# Teto do texto das adaptacoes. Generoso pro professor descrever o que funciona,
# curto o bastante pra desencorajar historico clinico.
LIMITE_ADAPTACOES = 2000

# Teto da descricao livre do aluno (29/08/2026). Menor que o das adaptacoes de
# proposito: aqui e' pra caracterizar o aluno em poucas linhas ("chega sempre
# adiantado, trava quando a sala fica barulhenta"), nao pra narrar historico.
LIMITE_DESCRICAO = 1000


class AlunoInexistenteError(ValueError):
    """Aluno nao encontrado. Vira 404 na camada web."""


class TipoDeApoioInvalidoError(ValueError):
    """Tipo fora de TIPOS_DE_APOIO. Vira 422 na camada web."""


def _preparar_banco():
    """Garante que a tabela existe.

    Toda funcao publica chama isto antes de tocar o banco, igual a planos.py e
    lembretes.py. A API NAO roda migracao ao subir: num banco criado antes desta
    tabela, a consulta quebraria com "no such table" — e o teste com fixture nao
    pega, porque a fixture chama inicializar_banco() ela mesma.

    Nao e' hipotese: em 24/08/2026 a rota da F6 respondeu 500 em producao por
    exatamente isso, com a suite inteira verde.
    """
    inicializar_banco()


def _garantir_que_o_aluno_existe(conn, ra):
    if conn.execute("SELECT ra FROM alunos WHERE ra = ?", (ra,)).fetchone() is None:
        raise AlunoInexistenteError(f"aluno {ra} nao encontrado")


def _validar_tipos(tipos):
    """Normaliza e valida a lista de tipos de apoio."""
    if not tipos:
        return []
    limpos = []
    for tipo in tipos:
        chave = (tipo or "").strip().lower()
        if chave not in TIPOS_DE_APOIO:
            raise TipoDeApoioInvalidoError(
                f"tipo de apoio desconhecido: {tipo!r}. "
                f"Use um de: {', '.join(TIPOS_DE_APOIO)}"
            )
        if chave not in limpos:
            limpos.append(chave)
    return limpos


def definir_ficha(ra, tipos_de_apoio=None, adaptacoes=None, descricao=None):
    """Cria ou atualiza a ficha de apoio de um aluno.

    Os TRES campos sao opcionais e independentes: da' pra ter so' a descricao
    ("trava quando a sala fica barulhenta") sem nenhum tipo de apoio, que e' o
    caso do aluno sem laudo mas com uma particularidade que ajuda a ensinar.

    Ficha com os tres vazios e' apagada em vez de gravada vazia: o professor que
    limpa tudo esta dizendo "este aluno nao precisa de ficha", e guardar a linha
    vazia deixaria um rastro de que um dia precisou. Em dado sensivel, a
    ausencia tambem e' informacao.
    """
    _preparar_banco()
    tipos = _validar_tipos(tipos_de_apoio)
    texto = (adaptacoes or "").strip()[:LIMITE_ADAPTACOES]
    sobre = (descricao or "").strip()[:LIMITE_DESCRICAO]

    with get_connection() as conn:
        _garantir_que_o_aluno_existe(conn, ra)

        if not tipos and not texto and not sobre:
            conn.execute("DELETE FROM fichas_aluno WHERE aluno_ra = ?", (ra,))
            return None

        conn.execute(
            """INSERT INTO fichas_aluno
                   (aluno_ra, tipos_json, descricao, adaptacoes, atualizada_em)
               VALUES (?, ?, ?, ?, datetime('now', 'localtime'))
               ON CONFLICT(aluno_ra) DO UPDATE SET
                   tipos_json = excluded.tipos_json,
                   descricao = excluded.descricao,
                   adaptacoes = excluded.adaptacoes,
                   atualizada_em = excluded.atualizada_em""",
            (ra, _serializar(tipos), sobre, texto),
        )

    return buscar_ficha(ra)


def _serializar(tipos):
    return json.dumps(tipos, ensure_ascii=False)


def _desserializar(texto):
    try:
        valor = json.loads(texto or "[]")
    except (TypeError, ValueError):
        # Linha corrompida nao pode derrubar a tela da turma inteira — mesmo
        # criterio de _linha_de_conteudo em banco.py.
        return []
    return [t for t in valor if isinstance(t, str)] if isinstance(valor, list) else []


def buscar_ficha(ra):
    """Ficha de um aluno, ou None quando ele nao tem.

    None NAO significa "aluno sem necessidade": significa "sem ficha
    cadastrada". A tela precisa dizer isso com essas palavras — afirmar que um
    aluno nao tem necessidade de apoio a partir de uma tabela vazia seria
    inventar um diagnostico por omissao.
    """
    _preparar_banco()
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT aluno_ra, tipos_json, descricao, adaptacoes, atualizada_em "
            "FROM fichas_aluno WHERE aluno_ra = ?",
            (ra,),
        ).fetchone()

    if linha is None:
        return None
    return {
        "aluno_ra": linha["aluno_ra"],
        "tipos_de_apoio": _desserializar(linha["tipos_json"]),
        "descricao": linha["descricao"] or "",
        "adaptacoes": linha["adaptacoes"] or "",
        "atualizada_em": linha["atualizada_em"],
    }


def listar_fichas_da_turma(turma_id):
    """Fichas dos alunos de uma turma, pro professor ver antes da aula.

    Devolve SO' os alunos que tem ficha. A lista completa da turma ja' existe em
    outro lugar; misturar as duas faria a tela mostrar, lado a lado, quem tem e
    quem nao tem laudo — um mapa de diagnostico da sala, que e' o oposto do que
    esta feature quer ser.
    """
    _preparar_banco()
    with get_connection() as conn:
        linhas = conn.execute(
            """SELECT f.aluno_ra, a.nome, f.tipos_json, f.descricao,
                      f.adaptacoes, f.atualizada_em
                 FROM fichas_aluno f
                 JOIN alunos a ON a.ra = f.aluno_ra
                WHERE a.turma_id = ?
             ORDER BY a.nome""",
            (turma_id,),
        ).fetchall()

    return [
        {
            "aluno_ra": linha["aluno_ra"],
            "nome": linha["nome"],
            "tipos_de_apoio": _desserializar(linha["tipos_json"]),
            "descricao": linha["descricao"] or "",
            "adaptacoes": linha["adaptacoes"] or "",
            "atualizada_em": linha["atualizada_em"],
        }
        for linha in linhas
    ]


def remover_ficha(ra):
    """Apaga a ficha. Devolve True se havia alguma.

    Existe separada de `definir_ficha(ra)` com campos vazios porque a intencao e'
    diferente e o direito e' outro: aqui e' o titular (ou o responsavel) pedindo
    eliminacao do dado, que a LGPD garante no art. 18. Um caminho explicito e'
    mais facil de auditar do que descobrir que passar vazio tambem apaga.
    """
    _preparar_banco()
    with get_connection() as conn:
        return conn.execute(
            "DELETE FROM fichas_aluno WHERE aluno_ra = ?", (ra,)
        ).rowcount > 0
