"""Anexos que sobrevivem ate' a confirmacao.

O bug que originou isto (04/08/2026): o professor anexou tres fotos pedindo
pra atualizar os alunos, leu o resumo, respondeu "ok" — e a ferramenta recusou
dizendo que os arquivos "nao estao anexados nesta mensagem". O portao de
confirmacao separa a acao em duas mensagens, e os anexos so' viviam na
primeira.
"""

import pytest

from cupcam.ia import anexos_pendentes


@pytest.fixture(autouse=True)
def memoria_limpa():
    """Cada teste comeca sem pendencia de outro."""
    anexos_pendentes.esquecer_tudo()
    yield
    anexos_pendentes.esquecer_tudo()


def _foto(nome="aluno.jpg"):
    return {"nome": nome, "tipo_mime": "image/jpeg", "dados": b"bytes"}


def test_sem_nada_guardado_devolve_lista_vazia():
    assert anexos_pendentes.recuperar(1) == []


def test_guarda_e_recupera_na_mensagem_seguinte():
    """O caso do bug: anexou numa mensagem, confirmou na outra."""
    anexos_pendentes.guardar(1, [_foto()])

    assert anexos_pendentes.recuperar(1) == [_foto()]


def test_conversas_nao_se_misturam():
    """Duas conversas abertas nao podem trocar fotos de alunos entre si."""
    anexos_pendentes.guardar(1, [_foto("da-conversa-1.jpg")])
    anexos_pendentes.guardar(2, [_foto("da-conversa-2.jpg")])

    assert anexos_pendentes.recuperar(1)[0]["nome"] == "da-conversa-1.jpg"
    assert anexos_pendentes.recuperar(2)[0]["nome"] == "da-conversa-2.jpg"


def test_anexo_novo_substitui_o_anterior():
    """Se o professor mandou outras fotos, sao elas que valem — nao as antigas."""
    anexos_pendentes.guardar(1, [_foto("primeira.jpg")])
    anexos_pendentes.guardar(1, [_foto("segunda.jpg")])

    guardados = anexos_pendentes.recuperar(1)
    assert [a["nome"] for a in guardados] == ["segunda.jpg"]


def test_limpar_descarta():
    """Depois de gravar, a foto sai da memoria: manter faria o proximo cadastro
    reaproveitar a imagem do aluno anterior."""
    anexos_pendentes.guardar(1, [_foto()])

    anexos_pendentes.limpar(1)

    assert anexos_pendentes.recuperar(1) == []


def test_limpar_e_idempotente():
    anexos_pendentes.limpar(999)
    anexos_pendentes.limpar(999)


def test_guardar_lista_vazia_nao_cria_pendencia():
    """Mensagem sem anexo nao pode apagar nem fabricar pendencia."""
    anexos_pendentes.guardar(1, [])

    assert anexos_pendentes.recuperar(1) == []


def test_pendente_vencido_e_descartado(monkeypatch):
    """Um professor que desistiu no meio nao deixa foto de aluno na memoria do
    servidor pelo resto do dia."""
    import time as modulo_time

    agora = {"valor": 1000.0}
    monkeypatch.setattr(modulo_time, "monotonic", lambda: agora["valor"])
    monkeypatch.setattr(anexos_pendentes.time, "monotonic", lambda: agora["valor"])

    anexos_pendentes.guardar(1, [_foto()])
    agora["valor"] += anexos_pendentes.VALIDADE_SEGUNDOS + 1

    assert anexos_pendentes.recuperar(1) == []


def test_pendente_dentro_do_prazo_sobrevive(monkeypatch):
    agora = {"valor": 1000.0}
    monkeypatch.setattr(anexos_pendentes.time, "monotonic", lambda: agora["valor"])

    anexos_pendentes.guardar(1, [_foto()])
    agora["valor"] += anexos_pendentes.VALIDADE_SEGUNDOS - 1

    assert len(anexos_pendentes.recuperar(1)) == 1


def test_prompt_diz_que_o_anexo_da_mensagem_anterior_vale():
    """Guardar os bytes nao basta: o modelo tambem precisa SABER que pode
    usa-los.

    No bug de 04/08/2026 foi o proprio assistente que respondeu "os arquivos
    nao estao anexados nesta mensagem" — e o texto do prompt dizia exatamente
    isso, que os anexos eram "desta mensagem". Corrigir so' o transporte
    deixaria o modelo continuar recusando por conta propria.
    """
    from cupcam.ia.prompt import montar_prompt_do_assistente

    prompt = montar_prompt_do_assistente("ok", anexos=["maria.jpg"]).lower()

    assert "mensagem anterior" in prompt
    assert "não foi anexado" in prompt or "nao foi anexado" in prompt
