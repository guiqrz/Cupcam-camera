"""Ferramenta que CADASTRA aluno(s) — a unica que escreve no banco, por ora."""

from cupcam.gestao import alunos as gestao_alunos
from cupcam.ia.ferramentas._comum import (
    _CAMPOS_OBRIGATORIOS,
    _achar_anexo,
    _buscar_turma_por_nome,
    _texto,
    formatar_tabela,
    pedir_confirmacao,
)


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

    turma_id = _buscar_turma_por_nome(dados["turma"])
    if turma_id is None:
        return None, (
            f"a turma {dados['turma']!r} não está cadastrada. Use listar_turmas "
            "para ver as que existem e confirme com o professor."
        )
    dados["turma_id"] = turma_id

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
