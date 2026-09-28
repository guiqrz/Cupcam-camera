import json
import pytest

from cupcam import modos
from cupcam.web.estado_camera import montar_estado, escrever_estado


def _resultado(desatento=0.0, celular=0.0, atento=1.0, media=1.0):
    return {
        "media_pessoas_por_frame": media,
        "percentuais": {"atento": atento, "desatento": desatento, "usando_celular": celular},
    }


def test_monta_campos_basicos():
    estado = montar_estado(
        pid=123, turma={"id": 2, "nome": "3B"}, sessao_id=6,
        presentes=1, total=2, resultado=_resultado(), fps=9.2, mqtt=True,
    )
    assert estado["pid"] == 123
    assert estado["turma"] == {"id": 2, "nome": "3B"}
    assert estado["sessao_id"] == 6
    assert estado["chamada"] == {"presentes": 1, "total": 2}
    assert estado["fps"] == pytest.approx(9.2)
    assert estado["mqtt"] is True
    assert "atualizado_em" in estado


def test_alerta_liga_acima_de_20_pct():
    # 0.15 + 0.06 = 0.21 -> alerta
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado=_resultado(desatento=0.15, celular=0.06, atento=0.79), fps=8.0, mqtt=False,
    )
    assert estado["pct_desatento"] == 0.21
    assert estado["alerta_atencao"] is True


def test_alerta_desliga_abaixo_ou_igual_a_20_pct():
    # 0.19 -> sem alerta
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado=_resultado(desatento=0.19, celular=0.0, atento=0.81), fps=8.0, mqtt=False,
    )
    assert estado["alerta_atencao"] is False


def test_sala_sem_turma_zera_chamada():
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado=_resultado(), fps=8.0, mqtt=True,
    )
    assert estado["turma"] is None
    assert estado["sessao_id"] is None


def test_escrever_estado_gera_json_lido_de_volta(tmp_path):
    caminho = tmp_path / "estado.json"
    estado = montar_estado(
        pid=9, turma={"id": 1, "nome": "A"}, sessao_id=3,
        presentes=0, total=1, resultado=_resultado(), fps=10.0, mqtt=True,
    )
    escrever_estado(str(caminho), estado)
    lido = json.loads(caminho.read_text(encoding="utf-8"))
    assert lido["pid"] == 9
    assert lido["turma"]["nome"] == "A"


# --- modo da camera no estado ao vivo ----------------------------------------


def test_estado_sem_modo_explicito_e_aula():
    """Compatibilidade: chamada antiga (sem `modo`) segue valendo como Aula."""
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado=_resultado(), fps=8.0, mqtt=False,
    )
    assert estado["modo"] == modos.AULA
    assert estado["mede_atencao"] is True


@pytest.mark.parametrize("modo", [modos.DESCANSO, modos.PROVA])
def test_modo_sem_engajamento_marca_que_nao_mede(modo):
    """O site precisa distinguir '0% disperso' de 'nao estamos medindo'."""
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado={}, fps=8.0, mqtt=False, modo=modo,
    )
    assert estado["modo"] == modo
    assert estado["mede_atencao"] is False
    assert estado["pct_desatento"] == 0.0


def test_modo_sem_engajamento_nunca_dispara_alerta():
    """Sem medir atencao, o zero e' ausencia de dado — nao pode virar 'turma dispersa'.

    Passa percentuais altos de proposito: mesmo assim o alerta fica desligado,
    porque naquele modo esses numeros seriam sobra da ultima leitura em Aula.
    """
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado=_resultado(desatento=0.9, atento=0.1), fps=8.0, mqtt=False,
        modo=modos.DESCANSO,
    )
    assert estado["alerta_atencao"] is False


def test_modo_aula_continua_disparando_alerta():
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado=_resultado(desatento=0.9, atento=0.1), fps=8.0, mqtt=False,
        modo=modos.AULA,
    )
    assert estado["alerta_atencao"] is True


def test_resultado_vazio_nao_estoura():
    """Nos modos sem pose o agregador nunca fica pronto: o estado e' montado com {}."""
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado={}, fps=None, mqtt=False, modo=modos.PROVA,
    )
    assert estado["media_pessoas"] == 0.0
    assert estado["fps"] is None


def test_estado_traz_audio_ativo_quando_gravando():
    """O app so' pode mostrar o aviso "gravando audio" se o estado disser. Sem
    aviso visivel, seria gravacao silenciosa de uma sala com menores."""
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado=_resultado(), fps=8.0, mqtt=False, audio_ativo=True,
    )

    assert estado["audio_ativo"] is True


def test_audio_ativo_e_falso_por_padrao():
    """Chamada antiga sem o parametro nao pode virar "gravando" por acidente."""
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado=_resultado(), fps=8.0, mqtt=False,
    )

    assert estado["audio_ativo"] is False


def test_estado_traz_o_inicio_da_sessao():
    """A tela de Camera mostra ha quanto tempo a captura esta no ar, e essa conta
    so' e' possivel com o inicio da sessao no estado."""
    estado = montar_estado(
        pid=1, turma={"id": 1, "nome": "1A"}, sessao_id=7,
        presentes=0, total=0, resultado=_resultado(), fps=8.0, mqtt=False,
        iniciada_em="2026-08-15 14:02:11",
    )

    assert estado["iniciada_em"] == "2026-08-15 14:02:11"


def test_inicio_e_diferente_de_atualizado_em():
    """`atualizado_em` e' o instante DESTE ciclo, reescrito a cada segundo;
    `iniciada_em` e' quando a aula comecou. Confundir os dois faria a tela
    mostrar "ha 0 min" a aula inteira."""
    estado = montar_estado(
        pid=1, turma={"id": 1, "nome": "1A"}, sessao_id=7,
        presentes=0, total=0, resultado=_resultado(), fps=8.0, mqtt=False,
        iniciada_em="2026-08-15 14:02:11",
    )

    assert estado["iniciada_em"] != estado["atualizado_em"]


def test_sem_sessao_o_inicio_e_nulo():
    """Sala sem aula no horario nao tem inicio pra mostrar. None e' a verdade —
    um zero inventado viraria "ha 0 min" na tela."""
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado=_resultado(), fps=8.0, mqtt=False,
    )

    assert estado["iniciada_em"] is None


def test_cadastro_desatualizado_e_false_por_padrao():
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado={}, fps=None, mqtt=False,
    )
    assert estado["cadastro_desatualizado"] is False


def test_cadastro_desatualizado_quando_a_descida_falhou():
    estado = montar_estado(
        pid=1, turma=None, sessao_id=None, presentes=0, total=0,
        resultado={}, fps=None, mqtt=False, cadastro_desatualizado=True,
    )
    assert estado["cadastro_desatualizado"] is True
