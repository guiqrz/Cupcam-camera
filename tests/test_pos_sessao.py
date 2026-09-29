import datetime
import os

import pytest
import wave

from cupcam.audio import pos_sessao
from cupcam.audio.transcricao import ErroDeTranscricao


@pytest.fixture(autouse=True)
def _sem_retencao_temporaria(monkeypatch):
    """Desliga a retencao de audio em TODOS os testes deste arquivo por padrao.

    RETENCAO_AUDIO_DIAS (31/07/2026) e' um recurso TEMPORARIO: segura o WAV
    alguns dias pro professor ouvir a aula. O resto deste arquivo verifica o
    ciclo de vida DEFINITIVO do audio — a regra permanente do CLAUDE.md, "o WAV
    e' apagado assim que a transcricao sai".

    Sem esta fixture, o padrao de 5 dias faria esses testes passarem a afirmar o
    comportamento temporario, e a unica prova automatizada da regra permanente
    desapareceria justamente quando o recurso saisse. Os testes da retencao
    sobrescrevem o valor explicitamente.
    """
    monkeypatch.setattr(pos_sessao, "RETENCAO_AUDIO_DIAS", 0)


class _Espia:
    """Guarda o que cada callback recebeu, pro teste conferir o ciclo de vida."""

    def __init__(self):
        self.iniciou = []
        self.concluiu = []
        self.falhou = []

    def iniciar(self, sessao_id, duracao_seg=None, gravacao_iniciada_em=None):
        self.iniciou.append((sessao_id, duracao_seg))
        # Guardado a parte pra os testes antigos continuarem comparando a tupla
        # (sessao_id, duracao) sem saber desta coluna.
        self.gravacao_iniciada_em = gravacao_iniciada_em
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


# --- Retencao temporaria de audio (31/07/2026) ----------------------------
#
# Estes testes cobrem um recurso TEMPORARIO: guardar o WAV alguns dias pro
# professor ouvir a aula na tela de relatorio. Quando ele sair, na versao
# definitiva, este bloco inteiro sai junto.


def _envelhecer(caminho, dias):
    """Recua o mtime do arquivo, simulando um WAV gravado ha N dias."""
    import datetime
    import os

    quando = (datetime.datetime.now() - datetime.timedelta(days=dias)).timestamp()
    os.utime(caminho, (quando, quando))


def test_wav_recente_fica_protegido_dentro_da_janela(tmp_path, monkeypatch):
    """O audio de uma aula ja transcrita continua ouvivel por RETENCAO_AUDIO_DIAS.

    Sem isto o WAV some no instante em que a transcricao fica pronta, e nao ha o
    que ouvir na tela — que e' o pedido do usuario em 31/07/2026.
    """
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", False)
    monkeypatch.setattr(pos_sessao, "RETENCAO_AUDIO_DIAS", 5)

    caminho = tmp_path / "sessao-77-1.wav"
    caminho.write_bytes(b"RIFF")
    _envelhecer(caminho, dias=2)

    assert pos_sessao._dentro_da_retencao(str(caminho)) is True


def test_wav_vencido_sai_da_protecao(tmp_path, monkeypatch):
    """Passado o prazo, o audio deixa de ser protegido.

    O contrapeso do teste acima: retencao com PRAZO, nao guarda indefinida.
    Audio de sala com menores acumulando em disco e' o que o CLAUDE.md proibe.
    """
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", False)
    monkeypatch.setattr(pos_sessao, "RETENCAO_AUDIO_DIAS", 5)

    caminho = tmp_path / "sessao-78-1.wav"
    caminho.write_bytes(b"RIFF")
    _envelhecer(caminho, dias=6)

    assert pos_sessao._dentro_da_retencao(str(caminho)) is False


def test_retencao_zero_desliga_o_recurso_por_completo(tmp_path, monkeypatch):
    """Prazo 0 restaura o comportamento definitivo: apagar na hora.

    E' o interruptor de saida — quando o recurso temporario for removido, o
    sistema volta ao ciclo de vida do CLAUDE.md sem mais nenhuma mudanca.
    """
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", False)
    monkeypatch.setattr(pos_sessao, "RETENCAO_AUDIO_DIAS", 0)

    caminho = tmp_path / "sessao-79-1.wav"
    caminho.write_bytes(b"RIFF")
    _envelhecer(caminho, dias=0)

    assert pos_sessao._dentro_da_retencao(str(caminho)) is False


def test_arquivo_sem_mtime_legivel_nao_fica_protegido(tmp_path, monkeypatch):
    """Sem conseguir ler a data, o prazo e' dado por vencido.

    Na duvida vale a regra permanente de privacidade, nao a excecao temporaria:
    proteger um arquivo cuja idade nao da' pra saber seria guarda indefinida
    disfarcada.
    """
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", False)
    monkeypatch.setattr(pos_sessao, "RETENCAO_AUDIO_DIAS", 5)

    assert pos_sessao._dentro_da_retencao(str(tmp_path / "nao-existe.wav")) is False


def test_transcricao_pronta_preserva_o_wav_dentro_da_janela(tmp_path, monkeypatch):
    """Ponta a ponta: apos transcrever com sucesso, o WAV continua no disco.

    Este e' o caminho que o professor percorre. Antes da retencao, o `_apagar`
    no fim de `processar_audio_da_sessao` levava o arquivo embora na hora.
    """
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", False)
    monkeypatch.setattr(pos_sessao, "RETENCAO_AUDIO_DIAS", 5)

    caminho = _wav(tmp_path, "sessao-80-1.wav")
    espia = _Espia()

    _processar(
        caminho, espia, lambda c: {"texto": "bom dia", "modelo": "fake", "trechos": []}
    )

    assert espia.concluiu, "a transcricao deveria ter concluido"
    assert caminho.exists(), "o WAV deveria sobreviver dentro da janela de retencao"


def test_transcricao_pronta_apaga_o_wav_com_retencao_desligada(tmp_path, monkeypatch):
    """Com o prazo em 0, o ciclo de vida definitivo volta a valer.

    Prova que a retencao e' a UNICA coisa segurando o arquivo — nao houve
    mudanca permanente no fluxo feliz.
    """
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", False)
    monkeypatch.setattr(pos_sessao, "RETENCAO_AUDIO_DIAS", 0)

    caminho = _wav(tmp_path, "sessao-81-1.wav")
    espia = _Espia()

    _processar(
        caminho, espia, lambda c: {"texto": "bom dia", "modelo": "fake", "trechos": []}
    )

    assert not caminho.exists(), "sem retencao, o WAV tem que sumir na hora"


def _wav_real(caminho, segundos, taxa=16000):
    """WAV valido de `segundos` de silencio, pra _duracao_do_wav ler de verdade."""
    with wave.open(str(caminho), "wb") as arquivo:
        arquivo.setnchannels(1)
        arquivo.setsampwidth(2)
        arquivo.setframerate(taxa)
        arquivo.writeframes(b"\x00\x00" * taxa * segundos)
    return caminho


def test_inicio_da_gravacao_e_o_fim_menos_a_duracao(tmp_path):
    """A ancora que liga a transcricao ao engajamento.

    Os trechos da transcricao tem tempo RELATIVO ("do segundo 40 ao 52") e o
    engajamento e' gravado com horario de RELOGIO. Sem saber quando o microfone
    abriu, os dois nunca se cruzam — e a IA nao consegue dizer "a turma dispersou
    enquanto voce explicava X".

    Como a transcricao roda depois da aula, num processo separado, o instante e'
    deduzido do arquivo: mtime (quando fechou) menos a duracao.
    """
    caminho = _wav_real(tmp_path / "sessao-90-1.wav", segundos=30)

    # Fecha o arquivo num horario conhecido pra conta ser verificavel.
    fechou_em = datetime.datetime(2026, 8, 2, 14, 30, 0)
    os.utime(caminho, (fechou_em.timestamp(), fechou_em.timestamp()))

    inicio = pos_sessao._inicio_da_gravacao(str(caminho), duracao_seg=30)

    assert inicio == "2026-08-02 14:29:30", (
        "30s de audio fechado as 14:30:00 comecou as 14:29:30"
    )


def test_sem_duracao_nao_inventa_ancora(tmp_path):
    """WAV ilegivel devolve None, e None significa 'nao da' pra cruzar'.

    Chutar uma ancora seria pior que nao ter: a IA cruzaria a fala do professor
    com a atencao de outro momento da aula e afirmaria isso com confianca.
    """
    caminho = _wav(tmp_path, "sessao-91-1.wav", conteudo=b"nao sou um wav")

    assert pos_sessao._inicio_da_gravacao(str(caminho), duracao_seg=None) is None


def test_ancora_chega_no_banco_pelo_caminho_de_producao(tmp_path, monkeypatch):
    """O valor precisa CHEGAR no iniciar_transcricao, nao so' ser calculavel."""
    monkeypatch.setattr(pos_sessao, "MANTER_AUDIO", True)

    caminho = _wav_real(tmp_path / "sessao-92-1.wav", segundos=10)
    fechou_em = datetime.datetime(2026, 8, 2, 9, 15, 20)
    os.utime(caminho, (fechou_em.timestamp(), fechou_em.timestamp()))

    espia = _Espia()
    _processar(
        caminho, espia, lambda c: {"texto": "bom dia", "modelo": "fake", "trechos": []}
    )

    assert espia.gravacao_iniciada_em == "2026-08-02 09:15:10", (
        "o inicio da gravacao tem que chegar em iniciar_transcricao"
    )


# --- registro de conteudo (feature C) ----------------------------------------


def test_registra_o_conteudo_depois_de_concluir(tmp_path):
    caminho = str(_wav(tmp_path, "sessao-7-1.wav"))
    chamadas = []

    pos_sessao.processar_audio_da_sessao(
        7,
        caminho,
        transcrever=lambda _: {
            "texto": "falei sobre mitose", "modelo": "parakeet", "trechos": []
        },
        iniciar=lambda *a, **k: 1,
        concluir=lambda **k: None,
        falhar=lambda *a: None,
        registrar=lambda sessao_id: chamadas.append(sessao_id),
    )

    assert chamadas == [7]


def test_falha_no_registro_nao_perde_a_transcricao(tmp_path):
    """O registro e' acessorio: uma cota estourada no Gemini nao pode fazer a
    transcricao que acabou de dar certo ser dada como falha."""
    caminho = str(_wav(tmp_path, "sessao-7-1.wav"))
    concluidas = []

    def registrar_que_explode(sessao_id):
        raise RuntimeError("429 quota exceeded")

    resultado = pos_sessao.processar_audio_da_sessao(
        7,
        caminho,
        transcrever=lambda _: {
            "texto": "falei sobre mitose", "modelo": "parakeet", "trechos": []
        },
        iniciar=lambda *a, **k: 1,
        concluir=lambda **k: concluidas.append(k),
        falhar=lambda *a: None,
        registrar=registrar_que_explode,
    )

    assert resultado == 1
    assert len(concluidas) == 1


def test_nao_registra_quando_a_transcricao_falhou(tmp_path):
    """Sem transcricao concluida, quem registra e' o main (pela lousa)."""
    caminho = str(_wav(tmp_path, "sessao-7-1.wav"))
    chamadas = []

    pos_sessao.processar_audio_da_sessao(
        7,
        caminho,
        transcrever=lambda _: (_ for _ in ()).throw(RuntimeError("modelo quebrou")),
        iniciar=lambda *a, **k: 1,
        concluir=lambda **k: None,
        falhar=lambda *a: None,
        registrar=lambda sessao_id: chamadas.append(sessao_id),
    )

    assert chamadas == []


# --- Falha tambem sobe pra nuvem (28/09/2026) --------------------------------
#
# A sessao ja' foi publicada como 'transcrevendo' antes de transcrever. Se o
# 'falhou' ficasse so' no notebook, o site mostraria "transcrevendo" pra sempre
# — visto na sessao 65 (aula com o microfone mudo: "nenhuma fala reconhecida").


@pytest.fixture
def subidas(monkeypatch):
    import cupcam.persistencia.sincronizacao as sincronizacao

    chamadas = []

    def espia(sessao_ids=None):
        chamadas.append(sessao_ids)
        return {"sessoes": 1}

    monkeypatch.setattr(sincronizacao, "subir_sem_falhar", espia)
    return chamadas


def _quebrado(caminho):
    raise ErroDeTranscricao("modelo nao carregou")


def _concluir_quebrado(**kwargs):
    raise RuntimeError("banco travado")


@pytest.mark.parametrize(
    "transcrever, quebrar_concluir",
    [
        (lambda c: {"texto": "   ", "modelo": "f", "trechos": []}, False),
        (_quebrado, False),
        (lambda c: {"texto": "x", "modelo": "f", "trechos": []}, True),
    ],
    ids=["sem-fala", "erro-ao-transcrever", "erro-ao-gravar"],
)
def test_falha_sobe_pra_nuvem_pra_tela_nao_ficar_em_transcrevendo(
    tmp_path, subidas, transcrever, quebrar_concluir
):
    wav = tmp_path / "sessao-9.wav"
    wav.write_bytes(b"audio")
    espia = _Espia()
    if quebrar_concluir:
        espia.concluir = _concluir_quebrado

    assert _processar(wav, espia, transcrever) is None

    assert len(espia.falhou) == 1
    # 1a subida publica 'transcrevendo'; a ULTIMA precisa levar o 'falhou'.
    assert subidas == [[9], [9]]


# --- Transcricao sobe ANTES do conteudo (29/09/2026) --------------------------
#
# O resumo depende do Gemini, que pode insistir por ~35s quando esta
# sobrecarregado. A transcricao pronta nao pode ficar presa atras dele.


def _sucesso_registrando(tmp_path, eventos, subidas, conteudo_id):
    wav = tmp_path / "sessao-9-1.wav"
    wav.write_bytes(b"audio")

    def registrar(sessao_id):
        eventos.append(("registrou", len(subidas)))
        return conteudo_id

    pos_sessao.processar_audio_da_sessao(
        9,
        str(wav),
        transcrever=lambda c: {"texto": "falei de mitose", "modelo": "p", "trechos": []},
        iniciar=lambda *a, **k: 1,
        concluir=lambda **k: None,
        falhar=lambda *a: None,
        registrar=registrar,
    )


def test_transcricao_sobe_antes_de_pedir_o_resumo(tmp_path, subidas):
    eventos = []
    _sucesso_registrando(tmp_path, eventos, subidas, conteudo_id=5)

    # Quando o resumo comecou, ja' tinham subido o 'transcrevendo' E a transcricao.
    assert eventos == [("registrou", 2)]
    # E o conteudo novo subiu numa terceira viagem.
    assert subidas == [[9], [9], [9]]


def test_sem_conteudo_novo_nao_sobe_de_novo(tmp_path, subidas):
    eventos = []
    _sucesso_registrando(tmp_path, eventos, subidas, conteudo_id=None)

    assert subidas == [[9], [9]]
