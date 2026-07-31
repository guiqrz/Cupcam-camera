import wave

from cupcam.audio import pos_sessao
from cupcam.audio.transcricao import ErroDeTranscricao


class _Espia:
    """Guarda o que cada callback recebeu, pro teste conferir o ciclo de vida."""

    def __init__(self):
        self.iniciou = []
        self.concluiu = []
        self.falhou = []

    def iniciar(self, sessao_id, duracao_seg=None):
        self.iniciou.append((sessao_id, duracao_seg))
        return 77  # id da transcricao

    def concluir(self, **kwargs):
        self.concluiu.append(kwargs)

    def falhar(self, transcricao_id, erro):
        self.falhou.append((transcricao_id, str(erro)))


def _processar(wav, espia, transcrever):
    return pos_sessao.processar_audio_da_sessao(
        9, str(wav),
        transcrever=transcrever,
        iniciar=espia.iniciar,
        concluir=espia.concluir,
        falhar=espia.falhar,
    )


def test_sucesso_conclui_a_transcricao_e_apaga_o_wav(tmp_path):
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    resultado = _processar(
        wav, espia,
        lambda c: {"texto": "aula sobre mitose", "modelo": "falso", "trechos": []},
    )

    assert resultado == 77
    # duracao None porque o "WAV" do teste e' um punhado de bytes, nao um WAV
    # legivel — o que importa aqui e' que o iniciar RECEBE o argumento.
    assert espia.iniciou == [(9, None)]
    assert espia.concluiu[0]["texto"] == "aula sobre mitose"
    assert espia.falhou == []
    # O audio e' apagado assim que a transcricao sai — mesmo principio que o
    # projeto ja aplica a foto original do aluno.
    assert not wav.exists()


def test_falha_na_transcricao_marca_falhou_e_mantem_o_wav(tmp_path):
    """A linha vira 'falhou' com o motivo, e o WAV FICA — e' o que torna o botao
    "tentar de novo" da tela possivel."""
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    def quebrado(caminho):
        raise ErroDeTranscricao("modelo nao carregou")

    resultado = _processar(wav, espia, quebrado)

    assert resultado is None
    assert espia.falhou == [(77, "modelo nao carregou")]
    assert espia.concluiu == []
    assert wav.exists()


def test_falha_ao_gravar_no_banco_mantem_o_wav(tmp_path):
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    def concluir_quebrado(**kwargs):
        raise RuntimeError("banco travado")

    espia.concluir = concluir_quebrado

    resultado = _processar(
        wav, espia, lambda c: {"texto": "x", "modelo": "f", "trechos": []}
    )

    assert resultado is None
    assert wav.exists()


def test_wav_ausente_nao_cria_linha_nenhuma(tmp_path):
    """Sem audio nao ha transcricao pra rastrear: criar a linha faria a tela
    dizer "transcrevendo" pra uma aula que nunca gravou nada."""
    espia = _Espia()

    resultado = pos_sessao.processar_audio_da_sessao(
        9, str(tmp_path / "nao_existe.wav"),
        transcrever=lambda c: {"texto": "x", "modelo": "f", "trechos": []},
        iniciar=espia.iniciar, concluir=espia.concluir, falhar=espia.falhar,
    )

    assert resultado is None
    assert espia.iniciou == []


def test_texto_vazio_marca_falhou_com_motivo_claro(tmp_path):
    """Aula em silencio agora VIRA linha, com motivo — antes sumia sem rastro e o
    professor nao sabia se o microfone tinha funcionado."""
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    resultado = _processar(
        wav, espia, lambda c: {"texto": "   ", "modelo": "falso", "trechos": []}
    )

    assert resultado is None
    assert espia.concluiu == []
    assert len(espia.falhou) == 1
    assert "fala" in espia.falhou[0][1].lower()
    assert not wav.exists()  # nao ha o que tentar de novo: o audio nao tinha fala


def test_manter_audio_preserva_o_wav_apos_transcrever(tmp_path, monkeypatch):
    """Com MANTER_AUDIO ligado, o WAV sobrevive ao sucesso — pro usuario poder
    escutar o audio e conferir contra o texto durante os testes."""
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", True)
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    resultado = _processar(
        wav, espia, lambda c: {"texto": "aula", "modelo": "falso", "trechos": []}
    )

    assert resultado == 77
    assert wav.exists()


def test_manter_audio_tambem_preserva_quando_nao_ha_fala(tmp_path, monkeypatch):
    """Audio sem fala reconhecida tambem fica: durante um teste, e' justamente
    esse o arquivo que o usuario quer escutar pra entender por que deu vazio.

    Com a linha de estado (Task 1), esse caso agora tambem marca a transcricao
    como falhou com o motivo — o WAV sobreviver nao muda isso, sao as duas
    coisas acontecendo juntas: rastro no banco E arquivo preservado.
    """
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", True)
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()

    resultado = _processar(
        wav, espia, lambda c: {"texto": "   ", "modelo": "falso", "trechos": []}
    )

    assert resultado is None
    assert wav.exists()
    assert len(espia.falhou) == 1
    assert "fala" in espia.falhou[0][1].lower()


def test_duracao_do_wav_chega_no_iniciar(tmp_path):
    """A duracao vai pro banco JA na abertura da linha, nao so' na conclusao.

    E' o unico estado ('transcrevendo') em que o prazo de timeout consulta a
    duracao. Enquanto ela nascia NULL, `duracao * FATOR_TIMEOUT_TRANSCRICAO` era
    sempre zero e toda transcricao caia no piso de 600s — uma aula de 90 min,
    que deveria ter 15h de folga, era dada como falha em 10 min.

    Aqui o WAV e' de verdade (2s de silencio) justamente pra `_duracao_do_wav`
    ter o que medir.
    """
    wav = tmp_path / "sessao-9.wav"
    with wave.open(str(wav), "wb") as arquivo:
        arquivo.setnchannels(1)
        arquivo.setsampwidth(2)
        arquivo.setframerate(16000)
        arquivo.writeframes(b"\x00\x00" * 16000 * 2)  # 2 segundos
    espia = _Espia()

    _processar(wav, espia, lambda c: {"texto": "aula", "modelo": "f", "trechos": []})

    assert espia.iniciou == [(9, 2)]


# ---------------------------------------------------------------------------
# Varredura de WAVs orfaos (achado de privacidade, 31/07/2026)
# ---------------------------------------------------------------------------


def _turma_e_sessao(encerrada=True):
    """Cria turma + sessao no banco de teste. Devolve o id da sessao."""
    from cupcam.persistencia import banco

    with banco.get_connection() as conn:
        turma_id = conn.execute(
            "INSERT INTO turmas (nome, sala_id) VALUES (?, ?)", ("3A", "sala_32A")
        ).lastrowid
    sessao_id = banco.iniciar_sessao(turma_id)
    if encerrada:
        banco.encerrar_sessao(sessao_id)
    return sessao_id


def _wav(diretorio, nome, conteudo=b"audio da aula"):
    caminho = diretorio / nome
    caminho.write_bytes(conteudo)
    return caminho


def test_wav_orfao_de_sessao_encerrada_e_apagado(banco_temporario, tmp_path):
    """O caso REAL que motivou a correcao: em 31/07/2026 havia um sessao-20.wav
    de 2,4 MB parado no disco ha um dia, sem nenhuma linha em `transcricoes`.

    O processo de transcricao tinha morrido entre iniciar e concluir, entao
    nenhum dos tres caminhos de processar_audio_da_sessao rodou. Audio de sala de
    aula acumulando em disco contraria o principio de privacidade do CLAUDE.md.
    """
    sessao_id = _turma_e_sessao()
    wav = _wav(tmp_path, f"sessao-{sessao_id}-1.wav")

    assert pos_sessao.apagar_wavs_orfaos(str(tmp_path)) == 1
    assert not wav.exists()


def test_wav_de_sessao_em_andamento_nao_e_apagado(banco_temporario, tmp_path):
    """Protecao 1: a aula pode estar gravando neste exato instante — apagar o
    arquivo aberto pelo gravador seria destruir a aula em curso."""
    sessao_id = _turma_e_sessao(encerrada=False)
    wav = _wav(tmp_path, f"sessao-{sessao_id}-1.wav")

    assert pos_sessao.apagar_wavs_orfaos(str(tmp_path)) == 0
    assert wav.exists()


def test_wav_de_transcricao_rodando_dentro_do_prazo_nao_e_apagado(
    banco_temporario, tmp_path
):
    """Protecao 2, a mais critica: existe um processo VIVO transcrevendo este
    audio. Apagar o WAV aqui destruiria justamente o insumo do "tentar de novo",
    e a tela mostraria "transcrevendo" pra um arquivo que ja nao existe.

    O criterio de prazo e' o mesmo de _estado_efetivo, pra as duas visoes nunca
    divergirem: 5400s de aula x fator 10 = 15h de folga.
    """
    from cupcam.persistencia import banco

    sessao_id = _turma_e_sessao()
    banco.iniciar_transcricao(sessao_id, duracao_seg=5400)
    wav = _wav(tmp_path, f"sessao-{sessao_id}-1.wav")

    assert pos_sessao.apagar_wavs_orfaos(str(tmp_path)) == 0
    assert wav.exists()


def test_wav_de_transcricao_presa_e_vencida_e_apagado(banco_temporario, tmp_path):
    """A orfa VENCIDA e' o caso que libera o arquivo: ninguem esta processando, e
    a tela ja mostra essa transcricao como falha."""
    from cupcam.persistencia import banco

    sessao_id = _turma_e_sessao()
    transcricao_id = banco.iniciar_transcricao(sessao_id, duracao_seg=85)
    with banco.get_connection() as conn:
        # 85s x 10 = 850s de prazo; 2h atras esta muito vencido.
        conn.execute(
            "UPDATE transcricoes SET gerada_em = datetime('now','localtime','-2 hours') "
            "WHERE id = ?",
            (transcricao_id,),
        )
    wav = _wav(tmp_path, f"sessao-{sessao_id}-1.wav")

    assert pos_sessao.apagar_wavs_orfaos(str(tmp_path)) == 1
    assert not wav.exists()


def test_wav_de_transcricao_que_falhou_e_preservado(banco_temporario, tmp_path):
    """Protecao 3: o WAV e' o insumo do botao "tentar de novo" da tela. Ele some
    pela expiracao dos 60 dias, junto com a linha — nunca por esta varredura."""
    from cupcam.persistencia import banco

    sessao_id = _turma_e_sessao()
    transcricao_id = banco.iniciar_transcricao(sessao_id, duracao_seg=85)
    banco.falhar_transcricao(transcricao_id, "modelo nao carregou")
    wav = _wav(tmp_path, f"sessao-{sessao_id}-1.wav")

    assert pos_sessao.apagar_wavs_orfaos(str(tmp_path)) == 0
    assert wav.exists()


def test_varredura_alcanca_o_nome_antigo_sem_sufixo(banco_temporario, tmp_path):
    """O orfao real encontrado no disco (sessao-20.wav) tem o nome ANTERIOR a
    numeracao por trecho. A varredura precisa alcanca-lo, senao o arquivo que
    motivou a correcao continuaria la."""
    sessao_id = _turma_e_sessao()
    wav = _wav(tmp_path, f"sessao-{sessao_id}.wav")

    assert pos_sessao.apagar_wavs_orfaos(str(tmp_path)) == 1
    assert not wav.exists()


def test_varredura_respeita_manter_audio(banco_temporario, tmp_path, monkeypatch):
    """MANTER_AUDIO existe pro usuario escutar o audio e conferir contra o texto
    durante a calibracao. Varrer por baixo da flag tiraria o arquivo que ele quer."""
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", True)
    sessao_id = _turma_e_sessao()
    wav = _wav(tmp_path, f"sessao-{sessao_id}-1.wav")

    assert pos_sessao.apagar_wavs_orfaos(str(tmp_path)) == 0
    assert wav.exists()


def test_varredura_ignora_arquivo_fora_do_padrao(banco_temporario, tmp_path):
    """Nao apagamos o que nao sabemos identificar: um arquivo que nao segue o
    padrao de nome nao e' nosso."""
    _turma_e_sessao()
    intruso = _wav(tmp_path, "sessao-nao-numerica.wav")
    outro = _wav(tmp_path, "anotacoes.txt")

    assert pos_sessao.apagar_wavs_orfaos(str(tmp_path)) == 0
    assert intruso.exists()
    assert outro.exists()


def test_wav_de_um_trecho_nao_e_apagado_pelo_estado_de_outro(
    banco_temporario, tmp_path
):
    """Uma aula com o microfone religado tem VARIOS trechos, cada um com sua
    propria transcricao. `buscar_transcricao_da_sessao` devolve so' a mais
    recente, entao decidir por sessao apagaria o WAV de um trecho com base no
    estado de outro.

    Aqui: trecho 1 falhou (o WAV e' o insumo do "tentar de novo" e tem que
    ficar), trecho 2 ficou pronto (WAV ja apagado no fluxo feliz). Se a
    varredura olhasse so' a transcricao mais recente ('pronta'), levaria junto o
    audio do trecho 1, que ninguem mais conseguiria reprocessar.
    """
    from cupcam.persistencia import banco

    sessao_id = _turma_e_sessao()
    primeira = banco.iniciar_transcricao(sessao_id, duracao_seg=85)
    banco.falhar_transcricao(primeira, "modelo nao carregou")
    segunda = banco.iniciar_transcricao(sessao_id, duracao_seg=85)
    banco.concluir_transcricao(
        segunda, texto="segundo periodo", modelo="parakeet", duracao_seg=85, trechos=[]
    )
    wav_do_trecho_1 = _wav(tmp_path, f"sessao-{sessao_id}-1.wav")

    assert pos_sessao.apagar_wavs_orfaos(str(tmp_path)) == 0
    assert wav_do_trecho_1.exists()
