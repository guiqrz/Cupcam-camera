"""Leitura do quadro pelo Gemini (modo Lousa).

Todos os testes daqui usam duble. Isso NAO valida contrato de API — a licao ja
custou dois bugs neste projeto (role="tool" recusado, nome de arquivo ausente),
os dois com a suite verde. A validacao contra o Gemini real e' passo separado.
"""

import pytest

from cupcam.ia import chat as chat_ia
from cupcam.ia import lousa as lousa_ia
from cupcam.ia.prompt import montar_prompt_da_lousa
from cupcam.persistencia import banco


@pytest.fixture
def sessao(banco_temporario):
    """Uma sessao com turma, pra pendurar as lousas."""
    with banco.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", ("3B", "sala_3B")
        )
        turma_id = cursor.lastrowid
    return banco.iniciar_sessao(turma_id)


@pytest.fixture(autouse=True)
def chave_no_ambiente(monkeypatch):
    """A leitura so' acontece com chave configurada."""
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")


def test_ler_lousa_grava_o_texto_e_marca_pronta(sessao, monkeypatch):
    lousa_id = banco.registrar_lousa(sessao, b"jpeg")
    monkeypatch.setattr(
        chat_ia, "enviar_imagem", lambda *a, **k: "Mitose: prófase, metáfase"
    )

    lousa = lousa_ia.ler_lousa(lousa_id)

    assert lousa["estado"] == banco.ESTADO_LOUSA_PRONTA
    assert lousa["texto"] == "Mitose: prófase, metáfase"


def test_leitura_e_idempotente(sessao, monkeypatch):
    """Abrir a tela duas vezes nao pode custar duas chamadas ao modelo."""
    lousa_id = banco.registrar_lousa(sessao, b"jpeg")
    chamadas = []

    def registrar(*a, **k):
        chamadas.append(1)
        return "texto do quadro"

    monkeypatch.setattr(chat_ia, "enviar_imagem", registrar)

    lousa_ia.ler_lousa(lousa_id)
    lousa_ia.ler_lousa(lousa_id)

    assert len(chamadas) == 1


def test_falha_do_modelo_guarda_o_motivo_e_preserva_a_imagem(sessao, monkeypatch):
    """A imagem continua guardada: o quadro foi capturado de verdade, e o que
    falhou foi so' a leitura. Perder o registro por uma cota estourada seria a
    troca errada."""
    lousa_id = banco.registrar_lousa(sessao, b"jpeg-original")

    def explodir(*a, **k):
        raise RuntimeError("cota esgotada")

    monkeypatch.setattr(chat_ia, "enviar_imagem", explodir)

    lousa = lousa_ia.ler_lousa(lousa_id)

    assert lousa["estado"] == banco.ESTADO_LOUSA_FALHOU
    assert "cota esgotada" in lousa["erro"]
    assert lousa["imagem"] == b"jpeg-original"


def test_falha_nao_derruba_a_chamada(sessao, monkeypatch):
    """Erro do modelo vira estado no banco, nao excecao pra rota: a tela mostra
    'nao foi possivel ler' em vez de um 500."""
    lousa_id = banco.registrar_lousa(sessao, b"jpeg")
    monkeypatch.setattr(
        chat_ia, "enviar_imagem", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
    )

    lousa_ia.ler_lousa(lousa_id)  # nao pode levantar


def test_sem_chave_nao_marca_como_falha(sessao, monkeypatch):
    """Falta de chave nao e' defeito da imagem.

    Marcar 'falhou' aqui congelaria a lousa nesse estado, e o professor teria
    que capturar o quadro de novo depois de configurar o servidor — mas o
    quadro ja teria sido apagado.
    """
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    lousa_id = banco.registrar_lousa(sessao, b"jpeg")

    lousa = lousa_ia.ler_lousa(lousa_id)

    assert lousa["estado"] == banco.ESTADO_LOUSA_LENDO
    assert lousa["erro"] is None


def test_lousa_inexistente_levanta(sessao):
    """Id inventado merece 404 na rota, nao uma falha silenciosa."""
    with pytest.raises(ValueError):
        lousa_ia.ler_lousa(9999)


def test_ler_pendentes_processa_so_o_que_falta(sessao, monkeypatch):
    lida = banco.registrar_lousa(sessao, b"jpeg-1")
    banco.concluir_lousa(lida, "ja lida", "modelo-x")
    banco.registrar_lousa(sessao, b"jpeg-2")
    chamadas = []
    monkeypatch.setattr(
        chat_ia,
        "enviar_imagem",
        lambda *a, **k: chamadas.append(1) or "texto novo",
    )

    lousa_ia.ler_lousas_pendentes(sessao)

    assert len(chamadas) == 1
    lousas = banco.listar_lousas_da_sessao(sessao)
    assert [linha["texto"] for linha in lousas] == ["ja lida", "texto novo"]


def test_falha_inesperada_nao_deixa_a_lousa_presa_em_lendo(sessao, monkeypatch):
    """Em segundo plano nao ha ninguem pra receber a excecao.

    Sem o except, um erro fora do previsto (banco travado, bug nosso) morreria
    no log e a lousa ficaria em 'lendo' pra sempre — com a tela fazendo polling
    eterno por um texto que nunca chega.
    """
    lousa_id = banco.registrar_lousa(sessao, b"jpeg")

    def explodir_feio(lousa_id):
        raise RuntimeError("algo que ninguem previu")

    monkeypatch.setattr(lousa_ia, "ler_lousa", explodir_feio)

    lousa_ia.ler_lousas_pendentes(sessao)  # nao pode levantar

    assert banco.buscar_lousa(lousa_id)["estado"] == banco.ESTADO_LOUSA_FALHOU


def test_ler_pendentes_nao_devolve_as_imagens(sessao, monkeypatch):
    """A tela mostra o texto e busca cada JPEG pela rota propria — trazer os
    bytes aqui inflaria a resposta com dado que ninguem ia usar."""
    banco.registrar_lousa(sessao, b"jpeg")
    monkeypatch.setattr(chat_ia, "enviar_imagem", lambda *a, **k: "texto")

    lousa_ia.ler_lousas_pendentes(sessao)
    lousas = banco.listar_lousas_da_sessao(sessao)

    assert "imagem" not in lousas[0]


def test_uma_falha_nao_impede_as_outras_lousas(sessao, monkeypatch):
    """Cada lousa guarda seu proprio estado."""
    primeira = banco.registrar_lousa(sessao, b"jpeg-1")
    segunda = banco.registrar_lousa(sessao, b"jpeg-2")
    respostas = iter([RuntimeError("falhou a primeira"), "texto da segunda"])

    def enviar(*a, **k):
        resposta = next(respostas)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    monkeypatch.setattr(chat_ia, "enviar_imagem", enviar)

    lousa_ia.ler_lousas_pendentes(sessao)

    assert banco.buscar_lousa(primeira)["estado"] == banco.ESTADO_LOUSA_FALHOU
    assert banco.buscar_lousa(segunda)["estado"] == banco.ESTADO_LOUSA_PRONTA


# --- o prompt ----------------------------------------------------------------


def test_prompt_manda_transcrever_sem_interpretar():
    """O professor precisa distinguir o que ele escreveu do que o modelo diria."""
    prompt = montar_prompt_da_lousa().lower()

    assert "não interprete" in prompt or "nao interprete" in prompt
    assert "não corrija" in prompt or "nao corrija" in prompt


def test_prompt_proibe_inventar_quadro_vazio():
    """A classe de falha que ja mordeu este projeto duas vezes: sem nada pra
    ler, o modelo produz o texto plausivel em vez de dizer que nao ha nada."""
    prompt = montar_prompt_da_lousa().lower()

    assert "vazio" in prompt
    assert "invente" in prompt or "inventar" in prompt


def test_prompt_marca_o_ilegivel_em_vez_de_adivinhar():
    prompt = montar_prompt_da_lousa().lower()

    assert "ilegível" in prompt or "ilegivel" in prompt
    assert "adivinh" in prompt


def test_prompt_nao_pede_para_descrever_pessoas():
    """A foto pode conter aluno no enquadramento (excecao aceita em 04/08/2026).
    O modelo nao pode transformar isso em descricao de pessoa."""
    prompt = montar_prompt_da_lousa().lower()

    assert "não descreva" in prompt or "nao descreva" in prompt
    assert "pessoas" in prompt


# --- chat.enviar_imagem ------------------------------------------------------


def test_enviar_imagem_manda_os_bytes_com_o_mime(monkeypatch):
    """Os bytes vao inline na requisicao, no formato que _enviar_ao_gemini
    espera — mesma costura pela qual o cadastro por voz manda a foto."""
    recebido = {}

    def enviar_falso(prompt, modelo, chave, arquivos=None):
        recebido["arquivos"] = arquivos
        return "texto"

    chat_ia.enviar_imagem(
        "prompt", imagem=b"jpeg", tipo_mime="image/jpeg", modelo="m", enviar=enviar_falso
    )

    assert recebido["arquivos"] == [{"dados": b"jpeg", "tipo_mime": "image/jpeg"}]


def test_enviar_imagem_sem_imagem_levanta(monkeypatch):
    with pytest.raises(chat_ia.ErroDeChat):
        chat_ia.enviar_imagem("prompt", imagem=b"", tipo_mime="image/jpeg")


def test_enviar_imagem_sem_chave_levanta(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(chat_ia.ErroDeChat):
        chat_ia.enviar_imagem("prompt", imagem=b"jpeg", tipo_mime="image/jpeg")
