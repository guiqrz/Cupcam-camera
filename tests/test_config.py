import pytest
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


def test_manter_audio_desligado_por_padrao():
    """Guardar o audio depois de transcrever e' recurso de TESTE. Em producao o
    WAV e' apagado (mesmo principio da foto original do aluno), entao o default
    nunca pode ser acumular audio de sala com menores em disco."""
    assert config.MANTER_AUDIO is False


# --- Guarda da chave de API (Fase 3.1: antes de expor pela internet) ---------
#
# O default de CUPCAM_API_KEY esta versionado no config.py: quem clonar o repo
# sabe a senha. Inofensivo enquanto a API escuta em 127.0.0.1, e uma API publica
# com senha conhecida no instante em que o tunel abre. A API serve nome e RA de
# alunos, entao a guarda recusa SUBIR em vez de so' avisar.

def test_chave_da_nuvem_ignora_espaco_e_quebra_de_linha_nas_pontas(monkeypatch):
    """Colar a chave no painel do Render leva junto, facil, um espaco ou Enter
    no fim — que o painel nao mostra. Sem o strip, a comparacao letra a letra
    falha e o site inteiro da 401 sem nenhuma pista (15/10/2026). A chave da
    camera ja' tinha essa protecao; a da nuvem nao."""
    import importlib

    monkeypatch.setenv("CUPCAM_API_KEY", "  chave-de-teste \r\n")
    try:
        recarregado = importlib.reload(config)
        assert recarregado.API_KEY == "chave-de-teste"
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_local_com_chave_de_desenvolvimento_pode_subir():
    """Rodar local com o default e' o fluxo normal — clonar e rodar sem
    configurar nada nao pode dar erro."""
    config.exigir_chave_de_producao(exposta_na_internet=False)


def test_exposto_com_chave_de_desenvolvimento_recusa_subir(monkeypatch):
    """O caso que a guarda existe pra impedir."""
    monkeypatch.setattr(config, "API_KEY", config.CHAVE_DE_DESENVOLVIMENTO)
    monkeypatch.delenv("CUPCAM_PERMITIR_CHAVE_PADRAO", raising=False)

    with pytest.raises(RuntimeError) as erro:
        config.exigir_chave_de_producao(exposta_na_internet=True)

    # A mensagem precisa ENSINAR a sair da situacao, nao so' reclamar: quem
    # tropeca nela esta com o tunel aberto e o site fora do ar.
    assert "CUPCAM_API_KEY" in str(erro.value)


def test_exposto_com_chave_secreta_pode_subir(monkeypatch):
    """Chave de verdade definida: e' exatamente o estado que queremos."""
    monkeypatch.setattr(config, "API_KEY", "uma-chave-secreta-de-verdade")

    config.exigir_chave_de_producao(exposta_na_internet=True)


def test_escape_explicito_permite_expor_com_a_chave_padrao(monkeypatch):
    """A saida deliberada pra quem quer expor um ambiente de teste. Existe pra
    guarda nunca virar um bloqueio que obrigue a comentar codigo."""
    monkeypatch.setattr(config, "API_KEY", config.CHAVE_DE_DESENVOLVIMENTO)
    monkeypatch.setenv("CUPCAM_PERMITIR_CHAVE_PADRAO", "1")

    config.exigir_chave_de_producao(exposta_na_internet=True)


def test_expor_sem_destino_na_nuvem_e_recusado(monkeypatch):
    """API exposta sem CUPCAM_TURSO_URL: as aulas nunca chegariam ao site.

    Regressao de 21/08/2026. A API subiu sem a variavel (apagada por engano na
    linha de comando). A camera herda o ambiente da API, entao ela tambem ficou
    sem destino: a sessao 59 encerrou, transcreveu, e ficou so' no arquivo local.
    Do lado do professor o sintoma foi "gravei a aula e ela nao aparece".

    Expor pelo tunel significa que alguem vai olhar o site. Subir assim e' um
    sucesso silencioso — a API responde, a camera grava, e o dado nao chega.
    """
    monkeypatch.setattr(config, "TURSO_URL_CONFIGURADA", False)

    with pytest.raises(RuntimeError, match="CUPCAM_TURSO_URL"):
        config.exigir_destino_na_nuvem(exposta_na_internet=True)


def test_rodar_local_sem_nuvem_continua_liberado(monkeypatch):
    """Sem tunel, rodar so' no arquivo local e' um modo legitimo — nao reclama."""
    monkeypatch.setattr(config, "TURSO_URL_CONFIGURADA", False)

    config.exigir_destino_na_nuvem(exposta_na_internet=False)


def test_expor_com_destino_configurado_passa(monkeypatch):
    """O caminho normal: tunel aberto e nuvem configurada."""
    monkeypatch.setattr(config, "TURSO_URL_CONFIGURADA", True)

    config.exigir_destino_na_nuvem(exposta_na_internet=True)
