"""Painel visual do CUPCAM (Fase 8, Frente A).

Junta, numa unica janela do OpenCV, o video ao vivo com as caixas de deteccao
(esquerda) e uma barra lateral escura com as metricas coletivas, o FPS, o status
do MQTT e a chamada da turma (direita). Substitui o antigo _desenhar_debug, que
so' sobrepunha caixas cruas no frame.

Por que uma classe e nao uma funcao solta: o painel precisa lembrar contexto que
nao muda a cada frame (sala, turma, sessao) e o instante em que a sessao comecou,
pra calcular a duracao. Guardar isso no construtor evita passar tudo em todo frame.

Regra de privacidade do projeto: NENHUM frame/imagem e' salvo em disco — o painel
so' desenha na memoria e joga na janela; nada e' gravado.
"""

import time

import cv2
import numpy as np

from cupcam import modos

# --- Constantes de layout (nada de numero magico espalhado pelo desenho) ---

LARGURA_LATERAL = 320  # largura, em pixels, da barra lateral ao lado do video
COR_FUNDO_LATERAL = (30, 30, 30)  # cinza bem escuro (BGR), pra contrastar com texto claro
MARGEM_X = 14  # recuo horizontal do texto dentro da lateral
MARGEM_TOPO = 28  # y da primeira linha da lateral
ESPACO_LINHA = 24  # distancia vertical entre linhas de texto simples

# Cores por rotulo de comportamento — mesmas do main.py antigo (_CORES_ROTULO),
# em BGR (o padrao do OpenCV). Ficam aqui porque agora e' o painel quem desenha.
CORES_ROTULO = {
    "atento": (0, 200, 0),         # verde
    "desatento": (0, 165, 255),    # laranja
    "usando_celular": (0, 0, 255), # vermelho
    "indeterminado": (160, 160, 160),  # cinza
}
COR_PADRAO_ROTULO = (255, 255, 255)  # branco, pra qualquer rotulo desconhecido
COR_CELULAR = (255, 0, 255)  # magenta
COR_RA = (255, 255, 0)  # amarelo-ciano, pro RA reconhecido sobre o video
COR_CANDIDATO = (200, 200, 200)  # cinza claro, pro candidato abaixo do limiar (calibracao)

COR_TEXTO = (255, 255, 255)  # branco, texto padrao da lateral
COR_OK = (0, 200, 0)  # verde, status positivo (MQTT ok)
COR_INATIVO = (160, 160, 160)  # cinza, status neutro/desligado
COR_AVISO = (0, 255, 255)  # amarelo, avisos (modo calibracao)
COR_IA_ATENTO = (0, 220, 120)  # verde, acao da IA que conta como atencao
COR_IA_DESATENTO = (60, 60, 255)  # vermelho, acao da IA que nao conta

# Barras de percentual por classe
LARGURA_MAX_BARRA = 280  # largura, em pixels, da barra 100%
ALTURA_BARRA = 16
COR_FUNDO_BARRA = (70, 70, 70)  # trilho escuro atras da barra preenchida
MAX_RAS_LISTADOS = 6  # quantos RAs presentes listar antes de resumir em "+K outros"

FONTE = cv2.FONT_HERSHEY_SIMPLEX

# --- Janela ---

NOME_DA_JANELA = "CUPCAM - Painel"
# NORMAL = redimensionavel: maximizada, a imagem ESCALA junto. Sem namedWindow o
# imshow cria a janela no modo AUTOSIZE, presa ao tamanho da imagem (960x480), e
# maximizar so' aumentava o cinza em volta (relatado em 01/10/2026).
# KEEPRATIO = escala sem distorcer o video; a imagem e' 2:1, quase a proporcao
# da tela maximizada, entao sobra no maximo uma fresta.
FLAGS_DA_JANELA = cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO
JANELA_NORMAL = cv2.WINDOW_NORMAL  # valor de WND_PROP_FULLSCREEN pra sair da tela cheia
TECLA_TELA_CHEIA = ord("f")
# i = liga/desliga a IA de visao (cupcam/ia_visao). O painel so' anota o pedido;
# quem decide se pode ligar (chave, modo) e' o EstadoIaVisao, no main.
TECLA_IA = ord("i")


class Painel:
    """Desenha o painel completo do CUPCAM numa unica janela do OpenCV.

    Uso tipico no loop principal:
        painel = Painel(SALA_ID, nome_turma=..., sessao_id=...)
        ...
        if painel.desenhar(frame, dados):  # True = usuario apertou 'q'
            break
        ...
        painel.fechar()  # no finally
    """

    def __init__(self, sala_id, nome_turma=None, sessao_id=None):
        self.sala_id = sala_id
        self.nome_turma = nome_turma
        self.sessao_id = sessao_id
        # monotonic() e' imune a ajustes do relogio do sistema — ideal pra medir
        # duracao decorrida (nao queremos que um acerto de horario "pule" a duracao).
        self._inicio = time.monotonic()
        # A janela nasce no primeiro desenhar (precisa do tamanho do canvas).
        self._janela_criada = False
        self._tela_cheia = False
        self._pedido_ia = False

    def desenhar(self, frame, dados):
        """Desenha o frame + barra lateral e mostra a janela. Devolve True se o
        usuario apertou 'q' (pedido de saida).

        `dados` e' um dict com as chaves documentadas na Frente A: boxes, rotulos,
        boxes_celulares, reconhecimentos, resultado, ras_presentes, total_esperado,
        fps, mqtt_conectado, modo_calibracao. Chaves opcionais: acoes_ia (lista
        alinhada a boxes, item dict ou None) e status_ia (texto da lateral). O painel nunca muta o dict nem o frame
        original alem do desenho (o video ja e' descartavel a cada iteracao).
        """
        self._desenhar_sobre_video(frame, dados)
        lateral = self._montar_lateral(frame.shape[0], dados)

        # hstack cola video (esquerda) e lateral (direita) numa imagem so' — uma
        # janela unica e' mais simples de gerenciar que duas (posicao, foco, fechar).
        canvas = np.hstack((frame, lateral))
        if not self._janela_criada:
            cv2.namedWindow(NOME_DA_JANELA, FLAGS_DA_JANELA)
            # Abre no tamanho da imagem, como antes; dai' em diante o professor
            # maximiza ou aperta f, e a imagem acompanha.
            cv2.resizeWindow(NOME_DA_JANELA, canvas.shape[1], canvas.shape[0])
            self._janela_criada = True
        cv2.imshow(NOME_DA_JANELA, canvas)

        tecla = cv2.waitKey(1) & 0xFF
        if tecla == TECLA_TELA_CHEIA:
            self._alternar_tela_cheia()
        elif tecla == TECLA_IA:
            self._pedido_ia = True
        return tecla == ord("q")

    def consumir_pedido_ia(self):
        """True uma vez depois da tecla i. Separado do retorno de desenhar pra
        nao mudar o contrato "True = sair" que o main e os testes ja' usam."""
        pedido = self._pedido_ia
        self._pedido_ia = False
        return pedido

    def _alternar_tela_cheia(self):
        """f = tela cheia de verdade (sem barra de titulo nem do Windows); f de novo volta."""
        self._tela_cheia = not self._tela_cheia
        valor = cv2.WINDOW_FULLSCREEN if self._tela_cheia else JANELA_NORMAL
        cv2.setWindowProperty(NOME_DA_JANELA, cv2.WND_PROP_FULLSCREEN, valor)

    def fechar(self):
        """Fecha a janela do OpenCV. Chamado no finally do main, so' se o painel
        chegou a ser criado."""
        cv2.destroyAllWindows()

    # --- Video (lado esquerdo) ---

    def _desenhar_sobre_video(self, frame, dados):
        boxes = dados["boxes"]
        rotulos = dados["rotulos"]
        reconhecimentos = dados["reconhecimentos"]
        modo_calibracao = dados["modo_calibracao"]

        for (x1, y1, x2, y2), rotulo in zip(boxes, rotulos):
            if rotulo is None:
                # Pessoa que acabou de aparecer: a pose roda em segundo plano e
                # o rotulo dela ainda nao chegou. Caixa neutra, sem texto — um
                # "atento" herdado de outra pessoa seria pior que nada.
                cv2.rectangle(frame, (x1, y1), (x2, y2), COR_INATIVO, 1)
                continue
            cor = CORES_ROTULO.get(rotulo, COR_PADRAO_ROTULO)
            cv2.rectangle(frame, (x1, y1), (x2, y2), cor, 2)
            # max(..., 15): se a caixa comeca colada no topo, o texto acima ficaria
            # fora do frame — empurramos pra baixo pra continuar visivel.
            cv2.putText(frame, rotulo, (x1, max(y1 - 10, 15)), FONTE, 0.6, cor, 2)

        # reconhecimentos e' None antes do primeiro ciclo de reconhecimento. Depois
        # dele, o main leva o ultimo resultado pras caixas atuais por sobreposicao
        # (cupcam/vision/casamento.py); caixa sem par vem como None e fica sem texto.
        if reconhecimentos is not None:
            for (x1, y1, x2, y2), det in zip(boxes, reconhecimentos):
                if det is None:
                    continue
                texto, cor = self._texto_identidade(det, modo_calibracao)
                if texto is not None:
                    cv2.putText(frame, texto, (x1, y2 + 20), FONTE, 0.6, cor, 2)

        for (x1, y1, x2, y2) in dados["boxes_celulares"]:
            cv2.rectangle(frame, (x1, y1), (x2, y2), COR_CELULAR, 2)

        # Acao da IA DENTRO da caixa, no topo: o rotulo local fica acima e a
        # identidade abaixo, entao as tres leituras nunca se sobrepoem.
        acoes_ia = dados.get("acoes_ia")
        if acoes_ia:
            for (x1, y1, x2, y2), item in zip(boxes, acoes_ia):
                if item is None:
                    continue
                cor = COR_IA_ATENTO if item["atento"] else COR_IA_DESATENTO
                cv2.putText(frame, f"IA: {item['acao']}", (x1 + 4, y1 + 22), FONTE, 0.55, cor, 2)

    def _texto_identidade(self, det, modo_calibracao):
        """Monta o texto de identidade que vai abaixo da caixa da pessoa.

        - reconhecido (ra != None): "RA {ra}", e em modo calibracao "RA {ra} (0.62)".
        - nao reconhecido mas com rosto comparado (calibracao): "? {candidato} (0.41)"
          em cinza — e' assim que o usuario ve a nota real de quem ficou abaixo do
          limiar, pra decidir onde por o LIMIAR_SIMILARIDADE_ROSTO.
        - sem rosto detectado: nada (retorna None).
        """
        ra = det["ra"]
        similaridade = det["similaridade"]
        ra_candidato = det["ra_candidato"]

        if ra is not None:
            if modo_calibracao and similaridade is not None:
                return f"RA {ra} ({similaridade:.2f})", COR_RA
            return f"RA {ra}", COR_RA

        if modo_calibracao and ra_candidato is not None and similaridade is not None:
            return f"? {ra_candidato} ({similaridade:.2f})", COR_CANDIDATO

        return None, None

    # --- Barra lateral (lado direito) ---

    def _montar_lateral(self, altura, dados):
        """Cria a imagem da barra lateral (altura x LARGURA_LATERAL) e escreve nela
        de cima pra baixo. Devolve a imagem pronta pro hstack."""
        lateral = np.zeros((altura, LARGURA_LATERAL, 3), dtype=np.uint8)
        lateral[:] = COR_FUNDO_LATERAL

        y = MARGEM_TOPO

        # Cabecalho: identificacao fixa da camera/turma.
        y = self._linha(lateral, f"CUPCAM  {self.sala_id}", y, escala=0.7, cor=COR_TEXTO, espessura=2)
        turma = self.nome_turma if self.nome_turma else "sem turma agendada"
        y = self._linha(lateral, turma, y, escala=0.5, cor=COR_INATIVO)
        y += 6

        # Duracao da sessao (MM:SS desde o construtor).
        y = self._linha(lateral, f"Duracao: {self._duracao_formatada()}", y)

        # FPS medio (1 casa) — "--" enquanto nao ha medida.
        fps = dados["fps"]
        texto_fps = f"{fps:.1f}" if fps is not None else "--"
        y = self._linha(lateral, f"FPS: {texto_fps}", y)

        # Status do MQTT — verde/ok ou cinza/offline.
        if dados["mqtt_conectado"]:
            y = self._linha(lateral, "MQTT: ok", y, cor=COR_OK)
        else:
            y = self._linha(lateral, "MQTT: offline", y, cor=COR_INATIVO)

        y = self._linha(lateral, f"Pessoas agora: {len(dados['boxes'])}", y)

        # Modo da camera (ver cupcam/modos.py). `.get` porque o painel tambem e'
        # usado por testes/chamadas antigas que nao passam a chave.
        modo = dados.get("modo", modos.PADRAO)
        mede_atencao = modos.grava_engajamento(modo)
        y = self._linha(
            lateral,
            f"Modo: {modos.DESCRICOES[modo]['rotulo']}",
            y,
            cor=COR_TEXTO if mede_atencao else COR_AVISO,
        )
        status_ia = dados.get("status_ia")
        if status_ia:
            if status_ia == "IA ligada":
                cor_ia = COR_OK
            elif status_ia.startswith(("IA pausada", "IA indisponivel", "IA so")):
                cor_ia = COR_AVISO
            else:
                cor_ia = COR_INATIVO
            y = self._linha(lateral, status_ia, y, cor=cor_ia)
        y += 6

        if mede_atencao:
            # Barras de percentual por classe (do ultimo resultado do agregador).
            y = self._desenhar_barras(lateral, dados["resultado"], y)
        else:
            # Sem classificacao de pose nao ha percentual pra desenhar. Dizer
            # isso e' melhor que mostrar as barras congeladas da ultima leitura
            # do modo Aula, que pareceriam dado ao vivo.
            y = self._linha(lateral, "Atencao nao medida", y, cor=COR_INATIVO)
        y += 6

        # Chamada — so' quando ha turma agendada (total_esperado nao e' None).
        y = self._desenhar_chamada(lateral, dados, y)

        # Aviso de calibracao (rodape, acima do "q = sair").
        if dados["modo_calibracao"]:
            self._linha(lateral, "MODO CALIBRACAO", altura - 44, cor=COR_AVISO, espessura=2)

        self._linha(lateral, "q = sair  f = tela cheia  i = IA", altura - 16, cor=COR_INATIVO)

        return lateral

    def _duracao_formatada(self):
        decorrido = int(time.monotonic() - self._inicio)
        return f"{decorrido // 60:02d}:{decorrido % 60:02d}"

    def _desenhar_barras(self, lateral, resultado, y):
        """Desenha uma barra horizontal por classe presente nos percentuais.
        Sem resultado (ou percentuais vazios) mostra 'aguardando dados...'."""
        percentuais = resultado["percentuais"] if resultado else {}
        if not percentuais:
            return self._linha(lateral, "aguardando dados...", y, cor=COR_INATIVO)

        # Ordena da maior pra menor proporcao — leitura mais natural (o que domina primeiro).
        for rotulo, proporcao in sorted(percentuais.items(), key=lambda item: -item[1]):
            cor = CORES_ROTULO.get(rotulo, COR_PADRAO_ROTULO)
            self._linha(lateral, f"{rotulo} {proporcao:.0%}", y, escala=0.45)
            topo_barra = y + 4
            # Trilho de fundo (100%) + preenchimento proporcional por cima.
            cv2.rectangle(
                lateral,
                (MARGEM_X, topo_barra),
                (MARGEM_X + LARGURA_MAX_BARRA, topo_barra + ALTURA_BARRA),
                COR_FUNDO_BARRA,
                -1,
            )
            largura_preenchida = int(LARGURA_MAX_BARRA * max(0.0, min(1.0, proporcao)))
            if largura_preenchida > 0:
                cv2.rectangle(
                    lateral,
                    (MARGEM_X, topo_barra),
                    (MARGEM_X + largura_preenchida, topo_barra + ALTURA_BARRA),
                    cor,
                    -1,
                )
            y = topo_barra + ALTURA_BARRA + ESPACO_LINHA

        desatencao_total = percentuais.get("desatento", 0.0) + percentuais.get("usando_celular", 0.0)
        y = self._linha(lateral, f"Desatencao total: {desatencao_total:.0%}", y, escala=0.5)
        return y

    def _desenhar_chamada(self, lateral, dados, y):
        """Presentes N/M + lista de RAs. Ausente quando nao ha turma (total_esperado None)."""
        total_esperado = dados["total_esperado"]
        if total_esperado is None:
            return y

        ras_presentes = sorted(dados["ras_presentes"])
        y = self._linha(
            lateral,
            f"Presentes: {len(ras_presentes)}/{total_esperado}",
            y,
            escala=0.55,
            espessura=2,
        )

        # Lista limitada — muitos alunos estourariam a lateral; o excedente vira
        # uma linha-resumo "+K outros" pra caber sem cortar informacao importante.
        visiveis = ras_presentes[:MAX_RAS_LISTADOS]
        for ra in visiveis:
            y = self._linha(lateral, f"  {ra}", y, escala=0.45, cor=COR_OK)
        restantes = len(ras_presentes) - len(visiveis)
        if restantes > 0:
            y = self._linha(lateral, f"  +{restantes} outros", y, escala=0.45, cor=COR_INATIVO)

        return y

    def _linha(self, imagem, texto, y, escala=0.5, cor=COR_TEXTO, espessura=1):
        """Escreve uma linha de texto na lateral e devolve o y da proxima linha.
        Centraliza o espacamento num lugar so' pra o layout ficar consistente."""
        cv2.putText(imagem, texto, (MARGEM_X, y), FONTE, escala, cor, espessura)
        return y + ESPACO_LINHA
