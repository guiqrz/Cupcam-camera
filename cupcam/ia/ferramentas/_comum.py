"""Pecas compartilhadas pelas ferramentas do Cup AI.

Existe pra o portao de confirmacao e a normalizacao de campo nao serem
reescritos em cada modulo de ferramenta: tres copias de "nunca gravar sem
confirmar" sao tres lugares onde a trava pode ser afrouxada por engano.
"""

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


def _buscar_turma_por_nome(nome):
    """turma_id pelo nome, sem diferenciar maiuscula. None se nao existir.

    Case-insensitive porque o professor fala "3a" e a turma esta cadastrada como
    "3A" — recusar por causa disso seria pedantismo, nao seguranca.
    """
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id FROM turmas WHERE lower(nome) = lower(?)", (nome,)
        ).fetchone()
    return linha["id"] if linha else None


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
