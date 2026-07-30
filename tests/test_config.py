from cupcam import config


def test_audio_desligado_por_padrao():
    """Consentimento: gravar audio de uma sala com menores nao pode ser o default.
    O professor liga conscientemente."""
    assert config.AUDIO_ATIVO is False


def test_retencao_de_transcricao_e_60_dias():
    assert config.TRANSCRICAO_DIAS_RETENCAO == 60


def test_taxa_de_amostragem_16k_para_asr():
    """Parakeet e Whisper esperam 16 kHz mono. Gravar em 44.1k obrigaria a
    reamostrar antes de transcrever."""
    assert config.AUDIO_TAXA_AMOSTRAGEM == 16000
