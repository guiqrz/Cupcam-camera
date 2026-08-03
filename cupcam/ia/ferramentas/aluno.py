"""Ferramenta que CADASTRA aluno — a unica que escreve no banco, por ora."""

from cupcam.gestao import alunos as gestao_alunos
from cupcam.ia.ferramentas._comum import (
    _CAMPOS_OBRIGATORIOS,
    _achar_anexo,
    _buscar_turma_por_nome,
    _texto,
)


def _cadastrar_aluno(
    argumentos, anexos=None, gerar_embedding=None, gerar_thumb=None
):
    """Cadastra um aluno — em duas etapas: propor, depois gravar.

    `anexos` sao os arquivos que o professor mandou na mensagem. A foto NAO vem
    por voz: a IA a referencia pelo NOME DO ARQUIVO, no campo "foto". Como nome
    de arquivo quase nunca identifica a pessoa ("IMG_2024.jpg"), a declaracao
    manda a IA PERGUNTAR de quem e' cada foto antes de decidir — decisao do
    usuario em 03/08/2026. Associar errado poria o rosto de um aluno no RA de
    outro, e o erro so' apareceria semanas depois, na chamada.

    `gerar_embedding`/`gerar_thumb` sao injetaveis pro teste nao precisar de uma
    foto real nem carregar o insightface.

    Retorno, sempre um dict com "ok" (o modelo le isso pra saber o que dizer):
      - ok=False + "faltando": campos que o professor precisa informar
      - ok=False + "precisa_confirmacao" + "proposta": mostre e peca o "pode"
      - ok=False + "erro": turma/foto invalida ou falha na gravacao
      - ok=True: gravado de verdade, com "sem_foto" e "aviso"
    """
    dados = {campo: _texto(argumentos.get(campo)) for campo in _CAMPOS_OBRIGATORIOS}

    faltando = [campo for campo in _CAMPOS_OBRIGATORIOS if not dados[campo]]
    if faltando:
        return {
            "ok": False,
            "faltando": faltando,
            "erro": (
                "faltam dados obrigatórios: "
                + ", ".join(faltando)
                + ". Peça ao professor — não invente nenhum deles, "
                "principalmente o RA."
            ),
        }

    # A turma e' resolvida ANTES da confirmacao: nao faz sentido o professor
    # confirmar um cadastro que vai falhar de qualquer jeito.
    turma_id = _buscar_turma_por_nome(dados["turma"])
    if turma_id is None:
        return {
            "ok": False,
            "erro": (
                f"a turma {dados['turma']!r} não está cadastrada. Use "
                "listar_turmas para ver as que existem e confirme com o professor."
            ),
        }

    # A foto tambem e' resolvida ANTES da confirmacao: o professor precisa ver
    # QUAL arquivo vai virar o rosto daquele RA pra poder confirmar a associacao.
    nome_da_foto = _texto(argumentos.get("foto"))
    anexo = None
    if nome_da_foto:
        anexo = _achar_anexo(nome_da_foto, anexos)
        if anexo is None:
            disponiveis = [_texto(a.get("nome")) for a in anexos or []]
            return {
                "ok": False,
                "erro": (
                    f"não há nenhum anexo chamado {nome_da_foto!r} nesta "
                    + (
                        f"mensagem. Anexos recebidos: {', '.join(disponiveis)}."
                        if disponiveis
                        else "mensagem — o professor não anexou nenhuma foto."
                    )
                    + " Não invente o nome do arquivo: pergunte ao professor."
                ),
            }

    if not argumentos.get("confirmado"):
        proposta = dict(dados)
        if nome_da_foto:
            proposta["foto"] = nome_da_foto
        return {
            "ok": False,
            "precisa_confirmacao": True,
            "proposta": proposta,
            "erro": (
                "nada foi gravado ainda. Mostre estes dados ao professor "
                + (
                    "— incluindo de qual foto é o rosto — "
                    if nome_da_foto
                    else ""
                )
                + "e chame de novo com confirmado=true somente depois que ele "
                "confirmar."
            ),
        }

    # A foto vira embedding + miniatura ANTES de gravar o aluno: assim uma foto
    # ilegivel ou sem rosto recusa o cadastro inteiro, em vez de deixar o aluno
    # gravado e a foto perdida em silencio — o professor acharia que a camera
    # vai reconhece-lo, e so' descobriria na proxima aula.
    embedding = thumb = None
    if anexo is not None:
        gerar_embedding = gerar_embedding or gestao_alunos.gerar_embedding_de_bytes
        gerar_thumb = gerar_thumb or gestao_alunos.gerar_thumbnail_de_bytes
        try:
            embedding = gerar_embedding(anexo["dados"])
            thumb = gerar_thumb(anexo["dados"])
        except Exception as erro:
            return {
                "ok": False,
                "erro": (
                    f"não deu para usar a foto {nome_da_foto!r}: {erro} "
                    "O aluno NÃO foi cadastrado. Peça outra foto, com o rosto "
                    "visível e apenas uma pessoa."
                ),
            }

    try:
        # Sem foto o aluno existe e entra na chamada, mas so' e' RECONHECIDO
        # pela camera depois que alguem anexar a foto (aqui ou pela tela de
        # Administracao).
        turma_anterior = gestao_alunos.cadastrar_aluno_por_id(
            dados["ra"], dados["nome"], turma_id, embedding=embedding, thumb=thumb
        )
    except Exception as erro:
        # Devolve o erro em vez de propagar: o modelo consegue explicar a falha
        # ao professor, enquanto uma excecao aqui derrubaria a conversa inteira.
        return {"ok": False, "erro": f"não foi possível cadastrar: {erro}"}

    return {
        "ok": True,
        "ra": dados["ra"],
        "nome": dados["nome"],
        "turma": dados["turma"],
        "turma_anterior": turma_anterior,
        "sem_foto": anexo is None,
        "aviso": (
            "Aluno cadastrado sem foto: ele aparece na chamada, mas a câmera "
            "ainda não o reconhece. O professor precisa anexar a foto pela tela "
            "de Administração."
            if anexo is None
            else (
                f"Aluno cadastrado com a foto {nome_da_foto!r}: a câmera já "
                "consegue reconhecê-lo na chamada."
            )
        ),
    }
