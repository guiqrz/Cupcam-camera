from cupcam.ia_visao.estado import EstadoIaVisao
from cupcam.ia_visao.veredito import ERRO_LIMITE, ERRO_TIMEOUT, Veredito

ITEM = {"acao": "escrevendo", "atento": True, "motivo": ""}


def _veredito(erro=None, hora_da_foto=0.0):
    itens = () if erro else (ITEM,)
    return Veredito(hora_da_foto=hora_da_foto, caixas=((0, 0, 10, 10),), itens=itens, erro=erro)


def _ligada(**kwargs):
    estado = EstadoIaVisao(disponivel=True, intervalo_s=3, validade_s=15, pausa_limite_s=60, **kwargs)
    estado.alternar()
    return estado


def test_comeca_desligada_e_nao_envia():
    estado = EstadoIaVisao(disponivel=True)
    assert estado.ligada is False
    assert estado.pode_enviar(mede_engajamento=True) is False
    assert estado.texto_status(True) == "IA desligada"


def test_sem_chave_a_tecla_nao_liga():
    estado = EstadoIaVisao(disponivel=False)
    estado.alternar()
    assert estado.ligada is False
    assert estado.texto_status(True) == "IA indisponivel (sem chave)"


def test_ligada_envia_na_hora_e_respeita_o_intervalo(relogio):
    estado = _ligada()
    assert estado.pode_enviar(True) is True
    estado.registrar_envio(0.0)
    relogio["agora"] = 2.9
    assert estado.pode_enviar(True) is False
    relogio["agora"] = 3.0
    assert estado.pode_enviar(True) is True


def test_fora_do_modo_aula_nao_envia_e_avisa(relogio):
    estado = _ligada()
    assert estado.pode_enviar(mede_engajamento=False) is False
    assert estado.texto_status(False) == "IA so no modo Aula"


def test_limite_pausa_60s_e_volta_sozinha(relogio):
    estado = _ligada()
    estado.registrar_veredito(_veredito(erro=ERRO_LIMITE))
    relogio["agora"] = 59.9
    assert estado.pode_enviar(True) is False
    assert estado.texto_status(True) == "IA pausada: limite do plano gratis"
    relogio["agora"] = 60.0
    assert estado.pode_enviar(True) is True
    assert estado.texto_status(True) == "IA ligada"


def test_veredito_vale_15s_e_some(relogio):
    estado = _ligada()
    veredito = _veredito()
    estado.registrar_veredito(veredito)
    relogio["agora"] = 15.0
    assert estado.veredito_vigente() is veredito
    relogio["agora"] = 15.1
    assert estado.veredito_vigente() is None


def test_erro_comum_nao_apaga_o_veredito_anterior(relogio):
    estado = _ligada()
    bom = _veredito()
    estado.registrar_veredito(bom)
    estado.registrar_veredito(_veredito(erro=ERRO_TIMEOUT))
    assert estado.veredito_vigente() is bom


def test_veredito_que_chega_depois_de_desligar_nao_aparece(relogio):
    estado = _ligada()
    estado.alternar()  # desligou com a chamada em andamento
    estado.registrar_veredito(_veredito())
    assert estado.veredito_vigente() is None


def test_desligar_apaga_o_que_estava_na_tela(relogio):
    estado = _ligada()
    estado.registrar_veredito(_veredito())
    estado.alternar()
    estado.alternar()  # religou: o veredito velho nao volta
    assert estado.veredito_vigente() is None


def test_indisponivel_por_falha_nao_diz_que_falta_chave():
    estado = EstadoIaVisao(disponivel=False, motivo_indisponivel="ver cupcam.log")
    assert estado.texto_status(True) == "IA indisponivel (ver cupcam.log)"


def test_desligar_e_religar_com_chamada_em_andamento_descarta_a_resposta(relogio):
    estado = _ligada()
    estado.registrar_envio(0.0)
    estado.alternar()
    estado.alternar()  # religou antes da resposta (pre-desligamento) chegar
    estado.registrar_veredito(_veredito())
    assert estado.veredito_vigente() is None


def test_veredito_enviado_depois_do_religar_aparece(relogio):
    estado = _ligada()
    estado.alternar()
    estado.alternar()
    estado.registrar_envio(0.0)
    estado.registrar_veredito(_veredito())
    assert estado.veredito_vigente() is not None


def test_sair_do_modo_aula_apaga_o_que_estava_na_tela(relogio):
    estado = _ligada()
    estado.sincronizar_modo(True)
    estado.registrar_veredito(_veredito())
    assert estado.veredito_vigente() is not None
    estado.sincronizar_modo(False)
    assert estado.veredito_vigente() is None
    estado.sincronizar_modo(True)  # voltar a Aula nao ressuscita o velho
    assert estado.veredito_vigente() is None


def test_resposta_em_voo_ao_sair_do_modo_aula_e_descartada(relogio):
    estado = _ligada()
    estado.sincronizar_modo(True)
    estado.registrar_envio(0.0)
    estado.sincronizar_modo(False)
    estado.registrar_veredito(_veredito())
    estado.sincronizar_modo(True)
    assert estado.veredito_vigente() is None


def test_leitura_local_do_envio_fica_guardada():
    estado = _ligada()
    leitura = ([(0, 0, 5, 5)], ["atento"])
    estado.registrar_envio(7.0, leitura)
    assert estado.leitura_local_do_envio(7.0) == leitura
    assert estado.leitura_local_do_envio(8.0) is None


def test_resposta_de_foto_mais_velha_nao_sobrescreve_a_mais_nova(relogio):
    # Com varias chamadas no ar, a foto das 10 s pode voltar DEPOIS da das 13 s
    # (a de 10 s pegou um servidor lento). A tela nao pode voltar no tempo.
    estado = _ligada()
    estado.registrar_envio(10.0)
    relogio["agora"] = 3.0
    estado.registrar_envio(13.0)
    nova = _veredito(hora_da_foto=13.0)
    estado.registrar_veredito(nova)
    estado.registrar_veredito(_veredito(hora_da_foto=10.0))
    assert estado.veredito_vigente() is nova


def test_cada_envio_lembra_a_propria_geracao(relogio):
    # Duas fotos no ar: a de antes da tecla e' descartada, a de depois aparece.
    estado = _ligada()
    estado.registrar_envio(1.0)
    estado.alternar()
    estado.alternar()
    estado.registrar_envio(2.0)
    depois = _veredito(hora_da_foto=2.0)
    estado.registrar_veredito(depois)
    estado.registrar_veredito(_veredito(hora_da_foto=1.0))
    assert estado.veredito_vigente() is depois


def test_envios_que_nunca_voltam_nao_acumulam(relogio):
    estado = _ligada()
    for hora in range(100):
        estado.registrar_envio(float(hora))
    assert len(estado._envios) <= estado.MAXIMO_ENVIOS_LEMBRADOS
    assert estado.leitura_local_do_envio(99.0) is None  # sem leitura, mas lembrado
    assert 99.0 in estado._envios
