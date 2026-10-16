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
# 30 desde 28/09/2026. O 15 antigo era um TETO nosso, nao da webcam: medida com
# o backend padrao do OpenCV ela entrega 29,6-30,0 fps a 640x480 (os 16,8 fps de
# 13/09 batem com o backend DSHOW, e com pouca luz a webcam tambem alonga a
# exposicao e perde quadro — sala iluminada importa). Com pose e rosto fora do
# loop (PROCESSAMENTO_EM_SEGUNDO_PLANO), o que sobra por frame e' YOLO + desenho.
FPS_ALVO = 30
# Pose e reconhecimento facial rodam em threads proprias, e a webcam e' lida
# numa terceira (ver cupcam/concorrencia.py e cupcam/capture/leitor_continuo.py).
# False volta ao loop em fila de antes — e' o que os testes do main usam, pra
# terem resultado deterministico frame a frame.
PROCESSAMENTO_EM_SEGUNDO_PLANO = True
JANELA_AGREGACAO_SEGUNDOS = 5
ATUALIZACAO_AGREGACAO_SEGUNDOS = 1
# Roda a pose (MediaPipe + classificador) 1 frame a cada N, em vez de em todos.
#
# POR QUE (medido em 06/09/2026, depois de ligar a GPU): o MediaPipe custa
# ~55 ms POR PESSOA e escala LINEAR — ele roda uma pessoa por vez, em laco
# Python, e em CPU. Com a GPU ligada o YOLO caiu pra 23 ms e o MediaPipe virou o
# gargalo de longe:
#
#   1 pessoa    54 ms de pose   frame ~96 ms    10,4 FPS
#   10 pessoas  550 ms          frame ~592 ms    1,7 FPS
#   20 pessoas  1.091 ms        frame ~1.132 ms  0,9 FPS   <- sala real
#
# Nao da' pra resolver ligando a GPU nele: o wheel do MediaPipe pro Windows e'
# compilado SEM suporte a GPU (`delegate=GPU` levanta "GPU processing is
# disabled in build flags", e a versao 1.0.1 tem a mesma marca no binario).
#
# POR QUE PULAR NAO ESTRAGA A MEDIDA: engajamento nao muda a 15 Hz — postura de
# aluno muda na escala de segundos. E o agregador usa janela DESLIZANTE POR
# TIMESTAMP (nao por contagem de frames), entao pular frames reduz o numero de
# amostras por janela sem deslocar a media: com 5s de janela e 1 a cada 3
# frames, ainda entram ~25 leituras por pessoa por janela.
#
# 3 e' conservador de proposito: divide o custo da pose por 3 e mantem uma
# amostragem de ~5 Hz, muito acima da velocidade em que a postura muda. Subir
# pra 5 dividiria por 5, mas convem medir na sala real antes.
#
# O YOLO continua rodando em TODO frame: e' ele que desenha as caixas do painel
# e detecta celular, e a 23 ms ja nao e' o problema.
#
# Desde 28/09/2026 a pose roda em segundo plano: a cada N frames o loop OFERECE
# o frame, e se a analise anterior ainda nao terminou a oferta e' descartada.
# A 30 fps isso da' no maximo ~10 leituras/s; com a sala cheia a propria pose
# limita o ritmo, sem nunca travar o video.
POSE_1_FRAME_A_CADA = 3
YOLO_CONFIANCA_MINIMA = 0.5
# Celular com a capinha virada pra camera nao mostra tela, e o YOLO (COCO tem
# "cell phone" quase sempre de frente) despenca pra 0.05-0.65 — mas ACERTA a
# caixa: eram 176 de 506 amostras reais descartadas com o celular na mao. O
# limiar so pode ser baixo porque TAMANHO_MINIMO_CELULAR_PIXELS barra o falso
# positivo do cenario; os dois andam juntos, nao mexer em um sozinho.
YOLO_CONFIANCA_MINIMA_CELULAR = 0.40
# Lado menor minimo pra caixa GRANDE, que passa com a confianca frouxa acima.
# Celular a um braco da camera cai sempre nesta faixa.
TAMANHO_MINIMO_CELULAR_PIXELS = 80
# Piso absoluto do lado menor: abaixo disto nada e' aceito, com qualquer
# confianca. E' este piso, e nao mais os 80px, que segura o fantasma em 0%.
#
# Medido em 1841 amostras (19/08, 4 distancias): as caixas com lado menor < 40px
# tinham confianca MAXIMA de 0.33 — faixa do falso positivo do cenario (39x19px),
# nenhum celular real mora ai. Confirmado pela sessao de maos vazias: baixar o
# piso pra 35px ou 30px nao ganha NENHUM frame real a mais (511 nos tres casos)
# e so' deixa fantasma entrar. Nao afrouxar.
TAMANHO_MINIMO_ABSOLUTO_CELULAR_PIXELS = 40
# Confianca exigida da caixa MEDIA (entre o piso absoluto e os 80px). O corte
# seco de 80px descartava celular real a distancia de sala: caixas de ~52x103px
# com confianca mediana 0.84 iam pro lixo. Tamanho sozinho nao separa os dois
# grupos; tamanho + confianca separa.
#
# Calibrado contra DUAS sessoes de camera real (19/08), a segunda gravada de
# maos vazias justamente pra medir o fantasma — sem ela so' daria pra otimizar
# metade da equacao:
#
#   exigencia | celular real aceito | fantasma aceito
#      0.60   |        511          |       0
#      0.45   |        630          |       0   <- escolhido
#      0.40   |        681          |       3
#
# O fantasma tem confianca mediana 0.105 e MAXIMA 0.548 nas 223 caixas que o
# YOLO inventou sem celular no quadro. 0.45 fica com folga acima do ruido comum
# e ainda assim zera o falso positivo; 0.40 ja' cruza a cauda da distribuicao.
CONFIANCA_MINIMA_CELULAR_MEDIO = 0.45
YOLO_CLASSE_PESSOA = 0
YOLO_CLASSE_CELULAR = 67
# Quao longe do pulso o celular ainda conta como "na mao", medido em multiplos
# do tamanho do proprio celular (nao em pixels: a mesma mao a 1m e a 2m da
# camera da distancias muito diferentes, e o celular tambem muda de tamanho —
# a razao cancela a escala). Medido em 506 amostras de camera real: 40px fixos
# pegavam 64% do celular na mao e 30% de um falso positivo do cenario; o fator
# 1.0 pega 89% e 3%.
FATOR_DISTANCIA_CELULAR = 1.0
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


def _detectar_device_yolo():
    """Escolhe onde o YOLO roda: GPU quando ela existe DE VERDADE, senao CPU.

    O YOLO passa por ultralytics/PyTorch, nao pelo onnxruntime — entao quem
    manda aqui e' `torch.cuda`, e instalar `onnxruntime-gpu` nao mudaria nada
    (diagnosticado em 18/08/2026).

    A deteccao e' automatica de proposito: a mesma base roda no notebook com
    RTX 3050 e no servidor da nuvem sem GPU nenhuma, e o segundo caso nao pode
    quebrar. `YOLO_DEVICE` no ambiente vence a deteccao, pra forcar CPU quando
    for preciso comparar medicao ou contornar driver problematico.

    Importa torch aqui dentro, e nao no topo: `config` e' importado por TODO
    ponto de entrada, inclusive a API na nuvem, e o torch custa segundos pra
    subir. Quem nao usa visao nao paga esse preco.
    """
    escolha_manual = os.environ.get("YOLO_DEVICE", "").strip()
    if escolha_manual:
        return escolha_manual
    try:
        import torch

        return "cuda:0" if torch.cuda.is_available() else "cpu"
    except Exception:
        # torch ausente ou quebrado nao pode derrubar o config inteiro: sem ele
        # o YOLO tambem nao sobe, e o erro certo aparece la, com contexto.
        return "cpu"


YOLO_DEVICE = _detectar_device_yolo()
MODELO_CLASSIFICADOR_PATH = str(RAIZ_PROJETO / "models" / "body_language_pose.pkl")
# Calibrado em 19/08/2026, quando o classificador passou de 3 para 2 classes.
# Com 2 classes a maior probabilidade e' sempre >= 0.5, entao o valor antigo (0.5)
# nunca barrava nada e o rotulo 'indeterminado' por baixa confianca virou letra
# morta. Medido na validacao por pessoa: 0.60 sobe o acerto de 84,2% para 86,2%
# ao custo de 10,5% dos frames virarem indeterminado. Acima disso a cobertura cai
# mais rapido que o ganho de acerto.
LIMIAR_CONFIANCA_CLASSIFICADOR = 0.60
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
# .strip(): espaco ou Enter colado sem querer no painel do Render (invisivel la')
# fazia a comparacao falhar e o site inteiro dar 401 (15/10/2026).
API_KEY = os.environ.get("CUPCAM_API_KEY", CHAVE_DE_DESENVOLVIMENTO).strip()

# Chave SEPARADA pra instancia que roda no notebook (20/08/2026).
#
# Desde que a API foi pro Render, existem DUAS instancias no ar ao mesmo tempo:
#
#   - a da NUVEM, que le o banco no Turso e serve 50 das 61 rotas;
#   - a do NOTEBOOK, exposta por tunel, que existe so' pelas rotas de camera —
#     ligar/desligar a captura e ler o estado ao vivo. Elas disparam um processo
#     e leem um arquivo LOCAIS, entao nenhuma nuvem consegue atende-las.
#
# Por que nao a mesma chave nos dois: a do notebook viaja por um tunel publico
# que sobe e desce todo dia de aula, e fica no ambiente de uma maquina de uso
# pessoal. Se ela vazar com o valor unico, quem a pegar le o banco inteiro na
# nuvem — nome e RA de todo aluno da escola.
#
# E ela nao abre o banco NEM PELO NOTEBOOK: o alcance dela para nas rotas
# /camera/*, que so' ligam e desligam a captura. Sem esse limite as duas chaves
# seriam burocracia — protegeriam o Render e deixariam a mesma porta aberta do
# outro lado. Quem aplica o limite e' `exigir_chave`, em cupcam/web/api.py.
#
# Vazia (o padrao) desliga o segundo caminho por completo: quem nao definiu a
# variavel segue com UMA chave, exatamente como antes desta mudanca.
CAMERA_API_KEY = os.environ.get("CUPCAM_CAMERA_API_KEY", "").strip()


def ha_chave_de_camera():
    """A chave separada da camera esta configurada e e' utilizavel?

    A chave de desenvolvimento nunca conta: aceita-la daria, de graca, uma
    credencial publicada no repositorio a uma instancia exposta na internet.

    Nao decide se uma requisicao passa — quem faz isso e' `exigir_chave`, que
    tambem checa se a ROTA e' de camera e mantem a comparacao constant-time.
    """
    return bool(CAMERA_API_KEY) and CAMERA_API_KEY != CHAVE_DE_DESENVOLVIMENTO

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


# Lida aqui, e nao importada de persistencia.banco, porque config nao deve
# depender da camada de banco (banco.py ja importa config). E' a mesma variavel
# que ha_nuvem() consulta la'.
TURSO_URL_CONFIGURADA = bool(os.environ.get("CUPCAM_TURSO_URL", "").strip())


def exigir_destino_na_nuvem(exposta_na_internet=None):
    """Levanta RuntimeError se a API vai ser exposta sem destino na nuvem.

    POR QUE EXISTE (21/08/2026): a API subiu sem CUPCAM_TURSO_URL. A camera
    HERDA o ambiente da API (`os.environ.copy()` no Popen de camera_control),
    entao ela tambem ficou sem destino. A sessao 59 encerrou e transcreveu
    normalmente, gravou tudo no arquivo local, e nunca chegou ao site — os dois
    pontos de sincronizacao viram `ha_nuvem()` falso e desistiram calados.

    Expor pelo tunel e' declarar que alguem vai olhar o site. Nesse cenario,
    subir sem destino e' um sucesso silencioso: a API responde 200, a camera
    grava, e o professor abre o relatorio e nao acha a aula que acabou de dar.

    Sem tunel a exigencia nao se aplica: rodar so' no arquivo local, olhando
    pelo notebook, e' um modo legitimo do sistema.

    Sem argumento, le CUPCAM_EXPOSTA do ambiente. O parametro existe pro teste
    exercitar os dois caminhos sem mexer em variavel de ambiente.
    """
    if exposta_na_internet is None:
        exposta_na_internet = EXPOSTA_NA_INTERNET
    if not exposta_na_internet:
        return
    if TURSO_URL_CONFIGURADA:
        return

    raise RuntimeError(
        "A API esta subindo exposta (pelo tunel) mas CUPCAM_TURSO_URL nao esta "
        "definida. O site le da nuvem: sem ela, as aulas gravadas ficam SO' no "
        "arquivo local e nao aparecem no site.\n\n"
        "A camera herda o ambiente desta API, entao ela tambem ficaria sem "
        "destino.\n\n"
        "Defina as duas variaveis antes de subir:\n"
        "  PowerShell:  $env:CUPCAM_TURSO_URL = \"<url-do-turso>\"\n"
        "               $env:CUPCAM_TURSO_TOKEN = \"<token>\"\n\n"
        "Elas ja' estao gravadas de forma permanente nesta maquina — este erro "
        "quase sempre significa que alguem as limpou nesta sessao do terminal "
        "(o que se faz pra rodar a suite de testes)."
    )

# Faixas de cor dos cards de aula no site (engajamento_pct em 0-100).
# Valores iniciais razoaveis — ajustar quando houver dados reais de sala.
LIMIAR_STATUS_AULA_ALTO = 70      # >= 70 -> "alto" (verde)
LIMIAR_STATUS_AULA_MODERADO = 40  # >= 40 -> "moderado" (amarelo); abaixo -> "atencao" (vermelho)

# Um minuto da aula conta como "de foco" se a atencao media da turma naquele
# minuto ficou >= este valor (fracao 0-1). Alimenta o card "tempo de foco".
LIMIAR_FOCO_ATENCAO = 0.7

# --- IA de visao na janela da camera (05/10/2026, so' demo) ---
# O Gemini olha os recortes das pessoas e escreve o que cada uma faz. So' existe
# com o painel aberto, comeca SEMPRE desligada e liga pela tecla i. Fase C: nada
# disso vai pro banco — so' a tela e o log de comparacao abaixo. Ver
# docs/superpowers/specs/2026-10-05-ia-visao-camera-design.md.
# 3.5-flash-lite: medido 05/10, 1,7 s por analise sem 503; o 3.1 teve mais 503/timeout.
IA_VISAO_MODELO = "gemini-3.5-flash-lite"
# Plano gratis do 3.5-flash-lite: 15 pedidos/min e 500/dia (painel do AI Studio,
# 05/10/2026), e timeout tambem conta como pedido. 3 s = 20/min deu 429 no teste
# na mao (pausa de 60 s sem IA); 5 s = 12/min deixa folga. Por dia: 20 min de
# IA ligada gastam ~240 pedidos — umas 2 demos, contando os testes.
IA_VISAO_INTERVALO_S = 5
# Demo tem 1-3 pessoas; o teto segura tokens (e o limite do plano gratis) se
# aparecer gente ao fundo.
IA_VISAO_MAX_PESSOAS = 12
# A API recusa menos de 10 s (400 "Minimum allowed deadline is 10s", medido).
# Os picos de 22-35 s da prova eram 503 + o retry automatico do SDK: resposta
# velha nao serve pra camera ao vivo, entao desiste e manda foto nova.
IA_VISAO_TEMPO_MAXIMO_MS = 10000
# Fotos no ar ao mesmo tempo (cupcam/ia_visao/grupo.py). 10 s de timeout / 5 s
# entre fotos = no maximo 3 no ar; com 1 so', cada timeout parava a janela por
# 10 s (teste na mao 05/10: 7 de 15 chamadas). Nao aumenta a taxa: continua 1
# foto a cada IA_VISAO_INTERVALO_S.
IA_VISAO_CHAMADAS_SIMULTANEAS = 3
IA_VISAO_VALIDADE_S = 15
IA_VISAO_PAUSA_LIMITE_S = 60
# Ao lado do cupcam.log pelo mesmo motivo: artefato de execucao, nao codigo.
# So' texto (hora da foto, rotulo local, acao da IA) — nunca imagem, nome ou RA.
IA_VISAO_LOG_PATH = str(RAIZ_PROJETO / "ia_visao_comparacao.jsonl")
