import json
import logging
from pathlib import Path

from cupcam.config import PASTA_ENTRADA
from cupcam.gestao.alunos import cadastrar_aluno, deletar_aluno, gerar_embedding, mudar_turma
from cupcam.gestao.turmas import cadastrar_turma

logger = logging.getLogger("cupcam")

_SUBPASTAS = ("cadastrar_turma", "cadastrar_aluno", "mudar_turma", "deletar_aluno", "processados", "erros")
_EXTENSOES_FOTO = (".jpg", ".jpeg", ".png")

# Campos que a turma tinha ANTES de aula virar entidade propria. Um .json escrito
# no formato antigo ainda e' aceito (a fila de quem ja tinha arquivo pronto nao
# pode quebrar), mas o horario que ele pede nao tem mais onde ser gravado pela
# pasta entrada/ — quem cria aula agora e' a tela Coordenacao do site.
_CAMPOS_DE_HORARIO_ANTIGOS = ("dia_semana", "hora_inicio", "hora_fim")


def _garantir_estrutura(pasta_entrada):
    for subpasta in _SUBPASTAS:
        (pasta_entrada / subpasta).mkdir(parents=True, exist_ok=True)


def _achar_foto_par(caminho_json):
    for extensao in _EXTENSOES_FOTO:
        candidato = caminho_json.with_suffix(extensao)
        if candidato.exists():
            return candidato
    return None


def _campo_booleano_estrito(dados, chave, padrao=False):
    """So aceita True/False de verdade (bool do JSON) — nunca faz bool(valor).

    bool("false") e' True em Python (string nao-vazia e' sempre truthy), entao
    um erro de digitacao (escrever "false" como texto em vez do valor JSON
    false) faria confirmar_historico ser aceito por engano. Rejeitar qualquer
    tipo que nao seja bool de verdade forca o pedido pra entrada/erros/ em vez
    de assumir uma confirmacao que ninguem deu.
    """
    valor = dados.get(chave, padrao)
    if not isinstance(valor, bool):
        raise ValueError(f"campo '{chave}' precisa ser true ou false (booleano), recebido: {valor!r}")
    return valor


def _nome_no_destino(caminho_json):
    # Prefixa com a pasta de origem (cadastrar_turma, mudar_turma, etc.) pra dois
    # arquivos de operacoes diferentes com o mesmo nome nao se sobrescreverem
    # silenciosamente em processados/ ou erros/.
    return f"{caminho_json.parent.name}__{caminho_json.name}"


def _registrar_sucesso(caminho_json, mensagem, pasta_entrada):
    caminho_json.replace(pasta_entrada / "processados" / _nome_no_destino(caminho_json))
    logger.info(f"[entrada] {mensagem}")


def _registrar_erro(caminho_json, mensagem, pasta_entrada):
    destino = pasta_entrada / "erros" / _nome_no_destino(caminho_json)
    caminho_json.replace(destino)
    destino.with_suffix(".erro.txt").write_text(mensagem, encoding="utf-8")
    logger.warning(f"[entrada] {caminho_json.name} rejeitado: {mensagem}")


def _avisar_campos_de_horario_ignorados(caminho_json, dados):
    """Loga um aviso quando o .json traz horario no formato antigo de turma.

    Nao levanta erro: o cadastro segue normalmente e o arquivo vai pra
    processados/. O objetivo e' so' deixar rastro no cupcam.log de que o
    agendamento pedido nao foi criado, pra quem escreveu o arquivo saber que
    ainda precisa cadastrar a aula pela tela Coordenacao.
    """
    presentes = [campo for campo in _CAMPOS_DE_HORARIO_ANTIGOS if campo in dados]
    if presentes:
        logger.warning(
            f"[entrada] {caminho_json.name}: campo(s) {', '.join(presentes)} ignorado(s) — "
            "horario agora e' uma AULA, cadastre a aula da turma pela tela Coordenacao"
        )


def _processar_cadastrar_turma(pasta_entrada):
    for caminho in sorted((pasta_entrada / "cadastrar_turma").glob("*.json")):
        try:
            dados = json.loads(caminho.read_text(encoding="utf-8"))
            # A turma virou so' identidade (nome + sala): dia/hora sairam dela e
            # viraram AULAS. Um .json antigo que ainda traga dia_semana/hora_*
            # continua sendo aceito (rejeitar mandaria toda a fila pre-existente
            # pra erros/), mas o horario e' DESCARTADO — sem o aviso abaixo, a
            # turma nasceria sem aula nenhuma e ninguem perceberia ate a camera
            # nao achar turma em buscar_aula_atual.
            _avisar_campos_de_horario_ignorados(caminho, dados)
            turma_id = cadastrar_turma(dados["nome"], dados["sala_id"])
            _registrar_sucesso(caminho, f"turma '{dados['nome']}' cadastrada (id={turma_id})", pasta_entrada)
        except Exception as erro:
            # Excecao generica de proposito: uma falha inesperada num arquivo (ex.:
            # JSON com estrutura errada) nao pode travar os outros arquivos/pastas
            # nem ficar presa pra sempre sem ir pra erros/ (Fase 6/7 — bug real
            # encontrado em revisao de codigo, 06/07/2026).
            _registrar_erro(caminho, f"{type(erro).__name__}: {erro}", pasta_entrada)


def _processar_cadastrar_aluno(pasta_entrada):
    for caminho_json in sorted((pasta_entrada / "cadastrar_aluno").glob("*.json")):
        caminho_foto = _achar_foto_par(caminho_json)
        if caminho_foto is None:
            continue  # foto ainda nao chegou — tenta de novo no proximo ciclo

        try:
            dados = json.loads(caminho_json.read_text(encoding="utf-8"))
            embedding = gerar_embedding(str(caminho_foto))
            turma_anterior = cadastrar_aluno(dados["ra"], dados["nome"], dados["turma"], embedding)
            mensagem = f"aluno {dados['nome']} (RA {dados['ra']}) cadastrado na turma '{dados['turma']}'"
            if turma_anterior is not None:
                mensagem += f" (movido de '{turma_anterior}')"
            _registrar_sucesso(caminho_json, mensagem, pasta_entrada)
        except Exception as erro:
            _registrar_erro(caminho_json, f"{type(erro).__name__}: {erro}", pasta_entrada)
        finally:
            # A foto nunca e' arquivada, sucesso ou erro — so' o embedding persiste.
            caminho_foto.unlink(missing_ok=True)


def _processar_mudar_turma(pasta_entrada):
    for caminho in sorted((pasta_entrada / "mudar_turma").glob("*.json")):
        try:
            dados = json.loads(caminho.read_text(encoding="utf-8"))
            nome, turma_anterior = mudar_turma(dados["ra"], dados["turma_nova"])
            mensagem = f"{nome} (RA {dados['ra']}) movido de '{turma_anterior}' para '{dados['turma_nova']}'"
            _registrar_sucesso(caminho, mensagem, pasta_entrada)
        except Exception as erro:
            _registrar_erro(caminho, f"{type(erro).__name__}: {erro}", pasta_entrada)


def _processar_deletar_aluno(pasta_entrada):
    for caminho in sorted((pasta_entrada / "deletar_aluno").glob("*.json")):
        try:
            dados = json.loads(caminho.read_text(encoding="utf-8"))
            confirmar = _campo_booleano_estrito(dados, "confirmar_historico", False)
            nome = deletar_aluno(dados["ra"], confirmar_historico=confirmar)
            _registrar_sucesso(caminho, f"aluno {nome} (RA {dados['ra']}) deletado", pasta_entrada)
        except Exception as erro:
            _registrar_erro(caminho, f"{type(erro).__name__}: {erro}", pasta_entrada)


def processar_entrada():
    """Varre entrada/ procurando pedidos de cadastro/gestao e aplica sozinho.

    Chamado periodicamente por cupcam/main.py (Fase 7) — substitui rodar os
    scripts de tools/ manualmente. Cada subpasta e' uma operacao (cadastrar_turma,
    cadastrar_aluno, mudar_turma, deletar_aluno); sucesso move o .json pra
    entrada/processados/ (auditoria), falha move pra entrada/erros/ com um
    .erro.txt do lado explicando o motivo. Foto de aluno e' sempre deletada
    depois de gerar o embedding, com sucesso ou erro — nunca arquivada.
    """
    pasta_entrada = Path(PASTA_ENTRADA)
    _garantir_estrutura(pasta_entrada)
    _processar_cadastrar_turma(pasta_entrada)
    _processar_cadastrar_aluno(pasta_entrada)
    _processar_mudar_turma(pasta_entrada)
    _processar_deletar_aluno(pasta_entrada)
