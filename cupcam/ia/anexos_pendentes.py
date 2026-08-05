"""Anexos que sobrevivem ate' a confirmacao, por conversa.

Existe por causa de um bug real, visto no uso em 04/08/2026: o professor
anexou tres fotos pedindo pra atualizar os alunos, o assistente respondeu com o
resumo e pediu confirmacao, ele respondeu "ok" — e a ferramenta recusou dizendo
que os arquivos "nao estao anexados nesta mensagem".

A causa e' a costura de dois desenhos que nao se conheciam: o portao de
confirmacao separa a acao em DUAS mensagens, e os anexos sempre viveram apenas
na mensagem em que foram enviados. Na segunda, nao havia mais foto nenhuma.

## Por que memoria, e nao o banco

`conversa_mensagens.anexos` guarda so' o ROTULO do arquivo, nunca o conteudo —
e isso e' regra do projeto, nao detalhe: persistir a foto enviada contraria o
mesmo principio que descarta a foto original do aluno depois de gerar o
embedding (ver CLAUDE.md, Privacidade).

Entao os bytes ficam em memoria do processo, presos a' conversa, e saem assim
que a acao e' confirmada ou o professor muda de assunto. Nunca tocam disco.

## Consequencias aceitas

- Reiniciar a API perde os pendentes. O professor reanexa; e' o mesmo custo de
  hoje, e nao vale persistir foto de aluno em disco pra evitar isso.
- Sao guardados por conversa, entao duas conversas nao se misturam.
"""

import time

# Quanto tempo um anexo pendente sobrevive sem ser usado. Cinco minutos cobre
# folgado "anexei, li o resumo, confirmei" — e um professor que desistiu no meio
# nao deixa foto de aluno na memoria do servidor pelo resto do dia.
VALIDADE_SEGUNDOS = 300

# {conversa_id: {"arquivos": [...], "em": timestamp}}
_pendentes = {}


def guardar(conversa_id, arquivos):
    """Guarda os anexos desta mensagem como pendentes da conversa.

    Chamado a cada mensagem COM anexo. Uma nova substitui a anterior: se o
    professor mandou outras fotos, sao elas que valem agora.
    """
    if not arquivos:
        return
    _pendentes[conversa_id] = {"arquivos": list(arquivos), "em": time.monotonic()}


def recuperar(conversa_id):
    """Anexos pendentes da conversa, ou lista vazia.

    Vencidos sao descartados na leitura em vez de por um limpador em segundo
    plano: sem thread nem agendador, e o efeito pro professor e' o mesmo.
    """
    pendente = _pendentes.get(conversa_id)
    if pendente is None:
        return []
    if time.monotonic() - pendente["em"] > VALIDADE_SEGUNDOS:
        _pendentes.pop(conversa_id, None)
        return []
    return pendente["arquivos"]


def limpar(conversa_id):
    """Descarta os pendentes da conversa. Idempotente.

    Chamado quando a acao foi executada: manter a foto depois disso seria
    guardar dado de aluno sem motivo — e faria um "cadastre a Maria" seguinte
    reaproveitar a foto do aluno anterior.
    """
    _pendentes.pop(conversa_id, None)


def esquecer_tudo():
    """Descarta todos os pendentes. Usado pelos testes pra nao vazar estado
    entre casos — em producao cada conversa limpa a sua."""
    _pendentes.clear()
