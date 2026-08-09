"""Ferramenta que CADASTRA aluno(s) — a unica que escreve no banco, por ora."""

from cupcam.gestao import alunos as gestao_alunos
from cupcam.ia.ferramentas._comum import (
    _CAMPOS_OBRIGATORIOS,
    _achar_anexo,
    _texto,
    formatar_tabela,
    pedir_confirmacao,
    resolver_turma_por_nome,
)
from cupcam.persistencia.banco import get_connection


def _validar_um(item, anexos):
    """Confere um item do lote. Devolve (dados, erro) — erro None quando esta' ok.

    Roda pra TODOS antes de gravar qualquer um: campo faltando e' erro do
    professor, e descobrir isso no meio da lista deixaria metade gravada por um
    dado que ele podia ter corrigido antes.
    """
    dados = {campo: _texto(item.get(campo)) for campo in _CAMPOS_OBRIGATORIOS}
    faltando = [campo for campo in _CAMPOS_OBRIGATORIOS if not dados[campo]]
    if faltando:
        return None, (
            "faltam dados obrigatórios em um dos alunos: "
            + ", ".join(faltando)
            + ". Peça ao professor — não invente nenhum deles, principalmente o RA."
        )

    # `sala` vem por ALUNO (do `item`, nao do lote) pelo mesmo motivo que
    # `turma` vem: um lote pode misturar turmas, entao um desempate valido pra
    # um aluno nao vale pros outros.
    turma_id, turma_canonica, erro = resolver_turma_por_nome(
        dados["turma"], sala=_texto(item.get("sala"))
    )
    if erro:
        return None, erro["erro"]
    dados["turma_id"] = turma_id
    # Nome CANONICO, nao o que o professor digitou: com match parcial, "8A" e
    # "Turma 8A" podem ser textos diferentes, e este dict alimenta a tabela de
    # confirmacao (formatar_tabela) — ela existe exatamente pra mostrar o que
    # SERA gravado, nao o que foi digitado (ver IMPORTANT 2 do review de
    # 06/08/2026).
    dados["turma"] = turma_canonica

    nome_da_foto = _texto(item.get("foto"))
    dados["foto"] = nome_da_foto
    dados["anexo"] = None
    if nome_da_foto:
        anexo = _achar_anexo(nome_da_foto, anexos)
        if anexo is None:
            disponiveis = [_texto(a.get("nome")) for a in anexos or []]
            return None, (
                f"não há nenhum anexo chamado {nome_da_foto!r} nesta "
                + (
                    f"mensagem. Anexos recebidos: {', '.join(disponiveis)}."
                    if disponiveis
                    else "mensagem — o professor não anexou nenhuma foto."
                )
                + " Não invente o nome do arquivo: pergunte ao professor."
            )
        dados["anexo"] = anexo

    return dados, None


def _cadastrar_alunos(argumentos, anexos=None, gerar_embedding=None, gerar_thumb=None):
    """Cadastra um ou varios alunos — propor, depois gravar.

    Substituiu a versao de um aluno so': duas ferramentas quase iguais fariam o
    modelo escolher errado, e uma lista de um item da' a mesma tela de antes.

    A lista inteira e' validada ANTES de gravar; depois cada aluno e' gravado
    isoladamente, e uma falha (foto ilegivel, RA duplicado) nao derruba os
    outros — escolha do usuario em 03/08/2026, pra um RA digitado errado nao
    obrigar a reenviar a lista toda.

    `anexos` sao os arquivos que o professor mandou na mensagem. A foto NAO vem
    por voz: a IA a referencia pelo NOME DO ARQUIVO, no campo "foto" de cada
    aluno da lista.

    `gerar_embedding`/`gerar_thumb` sao injetaveis pro teste nao precisar de uma
    foto real nem carregar o insightface.

    Retorno, sempre um dict com "ok" (o modelo le isso pra saber o que dizer):
      - ok=False + "erro": lote vazio, ou campo/turma/anexo invalido em algum
        aluno — nada foi gravado
      - ok=False + "precisa_confirmacao" + "resumo" + "proposta": mostre e peca
        o "pode" antes de chamar de novo com confirmado=true
      - ok=True: gravou o que deu, com "gravados", "falharam" e "aviso"
    """
    itens = argumentos.get("alunos") or []
    if not itens:
        return {
            "ok": False,
            "erro": "nenhum aluno na lista. Peça ao professor os dados de quem cadastrar.",
        }

    validados = []
    for item in itens:
        dados, erro = _validar_um(item or {}, anexos)
        if erro:
            return {"ok": False, "erro": erro}
        validados.append(dados)

    if not argumentos.get("confirmado"):
        linhas = [
            [dados["ra"], dados["nome"], dados["turma"], dados["foto"] or "(sem foto)"]
            for dados in validados
        ]
        resumo = (
            f"Vou cadastrar {len(validados)} aluno(s):\n\n"
            + formatar_tabela(["RA", "NOME", "TURMA", "FOTO"], linhas)
        )
        proposta = [
            {chave: dados[chave] for chave in ("ra", "nome", "turma", "foto")}
            for dados in validados
        ]
        return pedir_confirmacao(resumo, proposta)

    gerar_embedding = gerar_embedding or gestao_alunos.gerar_embedding_de_bytes
    gerar_thumb = gerar_thumb or gestao_alunos.gerar_thumbnail_de_bytes

    gravados = []
    falharam = []
    for dados in validados:
        embedding = thumb = None
        if dados["anexo"] is not None:
            # A foto vira embedding ANTES do INSERT: foto ilegivel recusa ESTE
            # aluno inteiro, em vez de grava-lo sem foto em silencio — o
            # professor acharia que a camera vai reconhece-lo.
            try:
                embedding = gerar_embedding(dados["anexo"]["dados"])
                thumb = gerar_thumb(dados["anexo"]["dados"])
            except Exception as erro:
                falharam.append({
                    "ra": dados["ra"],
                    "nome": dados["nome"],
                    "motivo": (
                        f"não deu para usar a foto {dados['foto']!r}: {erro} "
                        "Peça outra, com o rosto visível e apenas uma pessoa."
                    ),
                })
                continue

        try:
            gestao_alunos.cadastrar_aluno_por_id(
                dados["ra"], dados["nome"], dados["turma_id"],
                embedding=embedding, thumb=thumb,
            )
        except Exception as erro:
            falharam.append({
                "ra": dados["ra"], "nome": dados["nome"], "motivo": str(erro),
            })
            continue

        gravados.append({
            "ra": dados["ra"],
            "nome": dados["nome"],
            "turma": dados["turma"],
            "sem_foto": dados["anexo"] is None,
        })

    return {
        "ok": True,
        "gravados": gravados,
        "falharam": falharam,
        "aviso": (
            "Diga ao professor APENAS os alunos que estão em 'gravados'. Os de "
            "'falharam' não foram cadastrados — mostre o motivo de cada um. "
            "Aluno gravado com sem_foto=true aparece na chamada, mas a câmera "
            "ainda não o reconhece: a foto precisa ser anexada pela tela de "
            "Administração."
        ),
    }


def _editar_aluno(argumentos, anexos=None, gerar_embedding=None, gerar_thumb=None):
    """Edita nome, turma e/ou foto de um aluno. O RA NUNCA muda.

    Campo omitido significa "nao mexer", nunca "apagar" — a mesma semantica do
    acao_foto="manter" de gestao/alunos.py.

    Recusar ra_novo e' explicito, e nao um esquecimento: o RA e' chave em
    chamada/presenca/historico, e troca-lo por voz desamarraria a presenca ja'
    gravada do aluno a quem ela pertence. Correcao de RA so' pela tela de
    Administracao, onde o professor ve' o registro inteiro.
    """
    if _texto(argumentos.get("ra_novo")):
        return {
            "ok": False,
            "erro": (
                "não é possível trocar o RA por aqui: ele é a chave do aluno na "
                "chamada e no histórico de presença. Se o RA está errado, o "
                "professor precisa corrigir pela tela de Administração."
            ),
        }

    ra = _texto(argumentos.get("ra"))
    if not ra:
        return {
            "ok": False,
            "erro": "informe o RA do aluno a editar. Use buscar_aluno se não souber.",
        }

    with get_connection() as conn:
        atual = conn.execute(
            """
            SELECT alunos.nome, alunos.turma_id, turmas.nome AS turma
            FROM alunos JOIN turmas ON turmas.id = alunos.turma_id
            WHERE alunos.ra = ?
            """,
            (ra,),
        ).fetchone()
    if atual is None:
        return {
            "ok": False,
            "erro": f"nenhum aluno cadastrado com o RA {ra!r}. Confira com buscar_aluno.",
        }

    nome_novo = _texto(argumentos.get("nome")) or atual["nome"]
    turma_nova = _texto(argumentos.get("turma"))
    turma_id = atual["turma_id"]
    if turma_nova:
        # A sala qualifica a turma NOVA (o destino da troca), nao a atual: a
        # atual ja' vem resolvida por `atual["turma_id"]`.
        turma_id, turma_canonica, erro = resolver_turma_por_nome(
            turma_nova, sala=_texto(argumentos.get("sala"))
        )
        if erro:
            return erro
        # Nome CANONICO no lugar do digitado: e' o que entra na tabela "DE/
        # PARA" que o professor confirma antes da troca (mesmo motivo do
        # IMPORTANT 2 do review de 06/08/2026 em _validar_um).
        turma_nova = turma_canonica

    nome_da_foto = _texto(argumentos.get("foto"))
    anexo = None
    if nome_da_foto:
        anexo = _achar_anexo(nome_da_foto, anexos)
        if anexo is None:
            disponiveis = [_texto(a.get("nome")) for a in anexos or []]
            return {
                "ok": False,
                "erro": (
                    f"não há nenhum anexo chamado {nome_da_foto!r} nesta mensagem"
                    + (f". Anexos recebidos: {', '.join(disponiveis)}." if disponiveis else ".")
                    + " Não invente o nome do arquivo."
                ),
            }

    mudancas = []
    if nome_novo != atual["nome"]:
        mudancas.append(["nome", atual["nome"], nome_novo])
    if turma_nova and turma_id != atual["turma_id"]:
        mudancas.append(["turma", atual["turma"], turma_nova])
    if anexo is not None:
        mudancas.append(["foto", "(a atual)", nome_da_foto])

    if not mudancas:
        return {
            "ok": False,
            "erro": (
                "nada a alterar: os valores informados são iguais aos atuais. "
                "Pergunte ao professor o que ele quer mudar."
            ),
        }

    if not argumentos.get("confirmado"):
        resumo = (
            f"Vou alterar o aluno {atual['nome']} (RA {ra}):\n\n"
            + formatar_tabela(["CAMPO", "DE", "PARA"], mudancas)
        )
        return pedir_confirmacao(resumo, {"ra": ra, "mudancas": mudancas})

    embedding = thumb = None
    acao_foto = "manter"
    if anexo is not None:
        gerar_embedding = gerar_embedding or gestao_alunos.gerar_embedding_de_bytes
        gerar_thumb = gerar_thumb or gestao_alunos.gerar_thumbnail_de_bytes
        try:
            embedding = gerar_embedding(anexo["dados"])
            thumb = gerar_thumb(anexo["dados"])
            acao_foto = "nova"
        except Exception as erro:
            # Nada e' alterado: gravar o nome novo e perder a foto deixaria o
            # professor achando que a troca inteira deu certo.
            return {
                "ok": False,
                "erro": (
                    f"não deu para usar a foto {nome_da_foto!r}: {erro} Nada foi "
                    "alterado. Peça outra foto, com o rosto visível."
                ),
            }

    try:
        gestao_alunos.editar_aluno(
            ra, nome_novo, turma_id,
            embedding=embedding, thumb=thumb, acao_foto=acao_foto,
        )
    except Exception as erro:
        return {"ok": False, "erro": f"não foi possível editar: {erro}"}

    return {
        "ok": True,
        "ra": ra,
        "alteracoes": mudancas,
        "aviso": "Diga ao professor exatamente o que mudou, campo por campo.",
    }
