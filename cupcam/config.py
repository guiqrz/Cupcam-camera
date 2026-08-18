import os
from pathlib import Path

from dotenv import load_dotenv

# Raiz do projeto = pasta que contem o pacote cupcam/. Este arquivo esta em
# cupcam/config.py, entao .parent.parent sobe de cupcam/ pra raiz. Ancorar os
# caminhos aqui faz o sistema funcionar rodado de QUALQUER diretorio de trabalho
# (cwd): antes, DB_PATH/LOG_PATH etc. eram relativos e o SQLite abria um cupcam.db
# vazio quando o processo rodava de outra pasta — os dados pareciam "sumir".
RAIZ_PROJETO = Path(__file__).resolve().parent.parent

# Carrega o .env da raiz ANTES de qualquer os.environ.get() abaixo. Este modulo e'
# importado por todos os pontos de entrada (cupcam.main e cupcam.web.api), entao e'
# o unico lugar que precisa fazer isso. Sem ele, GEMINI_API_KEY ficava no arquivo
# mas invisivel pro processo do uvicorn, e a IA respondia "chave nao configurada"
# com a chave certa em disco (diagnosticado em 02/08/2026).
# override=False: variavel ja definida no ambiente real (producao, CI) vence o
# arquivo — o .env e' conveniencia de desenvolvimento, nao fonte da verdade.
load_dotenv(RAIZ_PROJETO / ".env", override=False)

SALA_ID = "sala_32A"
CAMERA_INDEX = 0
RESOLUCAO_PROCESSAMENTO = (640, 480)
FPS_ALVO = 15
JANELA_AGREGACAO_SEGUNDOS = 5
ATUALIZACAO_AGREGACAO_SEGUNDOS = 1
YOLO_CONFIANCA_MINIMA = 0.5
YOLO_CONFIANCA_MINIMA_CELULAR = 0.65
YOLO_CLASSE_PESSOA = 0
YOLO_CLASSE_CELULAR = 67
MARGEM_CELULAR_PIXELS = 40
# Joelho, tornozelo, calcanhar e pe (25-32): nunca visiveis numa webcam de notebook
# com a pessoa sentada perto da tela — o MediaPipe so "chuta" essas posicoes, o que
# vira ruido em vez de sinal real de comportamento.
LANDMARKS_POSE_PERNAS = list(range(25, 33))
DB_PATH = str(RAIZ_PROJETO / "cupcam.db")
LOG_PATH = str(RAIZ_PROJETO / "cupcam.log")  # rotaciona automaticamente (ver _configurar_logging em main.py)
# Estado ao vivo da captura, escrito por cupcam.main a cada 1s e lido pela API
# (tela de Camera + card "aula ao vivo"). Efemero, sem imagem — so' numeros.
ESTADO_CAMERA_PATH = str(RAIZ_PROJETO / "estado_camera.json")
# PID do processo cupcam.main disparado pela API (controle de instancia unica).
CAMERA_PID_PATH = str(RAIZ_PROJETO / "camera.pid")
# Modo de operacao pedido pelo professor (aula/descanso/prova), escrito pela API
# e lido pelo main uma vez por ciclo de agregacao — ver cupcam/web/comando_modo.py.
# Efemero e apagado a cada Ligar: toda captura comeca no modo padrao.
MODO_CAMERA_PATH = str(RAIZ_PROJETO / "modo_camera.json")

# --- Audio da aula (assistente do professor) ---------------------------------
# Desligado por padrao DE PROPOSITO: gravar audio de uma sala com menores de
# idade nao pode acontecer por descuido de configuracao. O professor liga pelo
# app, e a tela de Camera mostra que esta gravando.
AUDIO_ATIVO = os.environ.get("CUPCAM_AUDIO_ATIVO", "").strip() == "1"
# WAV da sessao em andamento. Pasta gitignorada, como entrada/: audio bruto
# nunca vai pro repositorio, e o arquivo e' apagado quando a transcricao sai.
AUDIO_DIR = str(RAIZ_PROJETO / "audio")
# Modelo de IA escolhido pelo professor na tela de Configuracoes. Estado de
# runtime, como estado_camera.json — gitignorado.
IA_CONFIG_PATH = str(RAIZ_PROJETO / "ia_config.json")
# Canal API -> main pra ligar/desligar o microfone com a camera rodando, mesmo
# mecanismo de MODO_CAMERA_PATH.
COMANDO_AUDIO_PATH = str(RAIZ_PROJETO / "comando_audio.json")
# Pedido de capturar o quadro no modo Lousa, escrito pela API quando o
# professor aperta o botao — mesmo mecanismo dos dois acima. Carrega um id
# unico em vez de so' um booleano: e' isso que deixa o "ler de novo" pedir uma
# captura nova sem o main confundir com o pedido que ele ja atendeu.
COMANDO_LOUSA_PATH = str(RAIZ_PROJETO / "comando_lousa.json")
# 16 kHz mono: o que Parakeet e Whisper esperam. Gravar diferente obrigaria a
# reamostrar antes de transcrever, sem ganho de qualidade pra fala.
AUDIO_TAXA_AMOSTRAGEM = 16000
# Retencao da transcricao, decidida pelo usuario em 29/07/2026. Passado o prazo
# ficam so' os derivados revisados pelo professor.
TRANSCRICAO_DIAS_RETENCAO = 60
# Implementacao de ASR usada. Trocavel: o teste na sala real vai comparar
# parakeet com faster-whisper no MESMO audio, e o vencedor entra aqui.
MODELO_ASR = os.environ.get("CUPCAM_MODELO_ASR", "parakeet").strip()
# Guarda o WAV depois de transcrever, em vez de apaga-lo. RECURSO DE TESTE:
# serve pra escutar o audio e conferir contra o texto enquanto calibramos o
# microfone e o modelo.
#
# Desligado por padrao, e tem que continuar assim em producao: a regra de
# privacidade (CLAUDE.md, 29/07/2026) manda apagar o audio assim que a
# transcricao sai — mesmo principio da foto original do aluno. Ligar isto numa
# escola significaria acumular audio de sala com menores em disco.
MANTER_AUDIO = os.environ.get("CUPCAM_MANTER_AUDIO", "").strip() == "1"

# TEMPORARIO — REMOVER NA VERSAO DEFINITIVA (decidido pelo usuario em 31/07/2026).
#
# Dias que o WAV sobrevive DEPOIS de transcrito, pro professor ouvir a aula na
# tela de relatorio e conferir o audio contra o texto. A regra definitiva do
# projeto continua sendo a do CLAUDE.md — apagar assim que a transcricao sai,
# mesmo principio da foto original do aluno — e este prazo existe so' enquanto o
# microfone e o modelo estao sendo calibrados antes do lancamento.
#
# Diferente de MANTER_AUDIO, isto NAO e' guarda indefinida: e' prazo. Vencido,
# `apagar_wavs_orfaos` leva o arquivo na varredura normal. Pra desativar o
# recurso e voltar ao comportamento definitivo, basta 0.
#
# Valor invalido no ambiente cai em 0 (desligado), nao no padrao: numa duvida
# sobre quanto tempo guardar audio de sala, a resposta segura e' "nao guardar".
try:
    RETENCAO_AUDIO_DIAS = int(os.environ.get("CUPCAM_RETENCAO_AUDIO_DIAS", "5"))
except ValueError:
    RETENCAO_AUDIO_DIAS = 0

# Alerta ao vivo quando (desatento + usando_celular) passa deste limite (0-1).
LIMIAR_ALERTA_ATENCAO = 0.20
MQTT_HOST = "localhost"
MQTT_PORT = 1883
MQTT_QOS = 1  # "at least once" — duplicata de metrica e inofensiva, perda nao
MODELO_HOLISTIC_PATH = str(RAIZ_PROJETO / "models" / "holistic_landmarker.task")
MODELO_YOLO_PATH = str(RAIZ_PROJETO / "models" / "yolov8n.pt")
MODELO_CLASSIFICADOR_PATH = str(RAIZ_PROJETO / "models" / "body_language_pose.pkl")
LIMIAR_CONFIANCA_CLASSIFICADOR = 0.5
# Calibrado em 11/07/2026: desconhecido ~0.40, cadastrado entre 0.67 (ao vivo, luz
# variavel) e 0.85 (foto boa). 0.55 e' o meio entre o pior caso genuino e o impostor.
LIMIAR_SIMILARIDADE_ROSTO = 0.55
MOSTRAR_DEBUG = True  # abre o painel visual completo (video + barra lateral com metricas/chamada) — desligar em producao (custo extra de desenho)
# Mostra a similaridade facial de cada rosto no painel, inclusive abaixo do limiar,
# pra escolher LIMIAR_SIMILARIDADE_ROSTO olhando numeros reais (aluno cadastrado x pessoa
# desconhecida). So tem efeito quando MOSTRAR_DEBUG = True (e' desenhado no painel).
MODO_CALIBRACAO = False  # calibracao concluida em 11/07/2026 — religar so se precisar recalibrar o limiar
PASTA_ENTRADA = str(RAIZ_PROJETO / "entrada")  # fila de cadastro/gestao automatico (Fase 7) — ver cupcam/gestao/entrada.py
INTERVALO_VERIFICACAO_ENTRADA_SEGUNDOS = 10

# --- API HTTP pro site (Fase 7 opcao 2) — ver cupcam/web/api.py -------------
# Chave exigida em toda requisicao (header X-API-Key). O tunel (cloudflared)
# expoe a API na internet publica, e ela serve nome + RA de alunos — sem chave,
# qualquer pessoa com a URL leria dado pessoal. O valor real NUNCA vai pro git:
# definir a variavel de ambiente CUPCAM_API_KEY com um valor secreto.
CHAVE_DE_DESENVOLVIMENTO = "cupcam-dev-trocar-no-dia"
API_KEY = os.environ.get("CUPCAM_API_KEY", CHAVE_DE_DESENVOLVIMENTO)

# A API so' pode subir exposta com uma chave de verdade.
#
# O default acima esta neste arquivo, que esta no Git: quem clonar o repo sabe
# a senha. Isso e' inofensivo enquanto a API escuta em 127.0.0.1 e util pra nao
# exigir configuracao pra rodar local — mas vira uma API publica com senha
# conhecida no instante em que o tunel abre.
#
# A protecao e' recusar SUBIR, e nao apenas avisar: um log de aviso rola pra
# cima no terminal e some, e o sintoma (API no ar, respondendo bem) nao se
# parece em nada com um problema. Melhor falhar barulhento na largada.
#
# CUPCAM_PERMITIR_CHAVE_PADRAO=1 e' a saida deliberada, pra quem precisa expor
# um ambiente de teste de proposito. Exige uma escolha explicita.
#
# POR QUE UMA VARIAVEL E NAO DETECCAO AUTOMATICA: o tunel e' um processo
# SEPARADO (`cloudflared tunnel --url http://localhost:8000`). O uvicorn segue
# escutando em localhost e nao tem como saber que ha um tunel publicando ele —
# olhar o host de escuta acusaria "local" justamente no cenario perigoso.
# Quem abre o tunel e' quem sabe, e declara com CUPCAM_EXPOSTA=1.
EXPOSTA_NA_INTERNET = os.environ.get("CUPCAM_EXPOSTA", "").strip() == "1"


def exigir_chave_de_producao(exposta_na_internet=None):
    """Levanta RuntimeError se a API vai ser exposta com a chave de exemplo.

    Sem argumento, le CUPCAM_EXPOSTA do ambiente. O parametro existe pro teste
    exercitar os dois caminhos sem mexer em variavel de ambiente.
    """
    if exposta_na_internet is None:
        exposta_na_internet = EXPOSTA_NA_INTERNET
    if not exposta_na_internet:
        return
    if API_KEY != CHAVE_DE_DESENVOLVIMENTO:
        return
    if os.environ.get("CUPCAM_PERMITIR_CHAVE_PADRAO", "").strip() == "1":
        return

    raise RuntimeError(
        "A API esta subindo exposta na rede com a CHAVE DE DESENVOLVIMENTO, que "
        "esta publicada no repositorio. Ela serve nome e RA de alunos.\n\n"
        "Defina uma chave secreta antes de expor:\n"
        "  PowerShell:  $env:CUPCAM_API_KEY = \"<chave-secreta>\"\n"
        "  E a MESMA chave no site (variavel CUPCAM_API_KEY na Vercel).\n\n"
        "Pra gerar uma: python -c \"import secrets; print(secrets.token_urlsafe(32))\"\n\n"
        "Se a exposicao e' deliberada (ambiente de teste), defina "
        "CUPCAM_PERMITIR_CHAVE_PADRAO=1."
    )

# Faixas de cor dos cards de aula no site (engajamento_pct em 0-100).
# Valores iniciais razoaveis — ajustar quando houver dados reais de sala.
LIMIAR_STATUS_AULA_ALTO = 70      # >= 70 -> "alto" (verde)
LIMIAR_STATUS_AULA_MODERADO = 40  # >= 40 -> "moderado" (amarelo); abaixo -> "atencao" (vermelho)

# Um minuto da aula conta como "de foco" se a atencao media da turma naquele
# minuto ficou >= este valor (fracao 0-1). Alimenta o card "tempo de foco".
LIMIAR_FOCO_ATENCAO = 0.7
