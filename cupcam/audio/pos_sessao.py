"""Depois que a sessao encerra: transcreve, grava no banco, apaga o audio.

Roda FORA do loop de visao, em processo separado. Se rodasse dentro do main,
disputaria CPU e memoria com YOLO + MediaPipe exatamente durante a aula — e a
captura, que ja esta em producao, nao pode regredir por causa de feature nova.

Regra do ciclo de vida do audio:
- sucesso  -> apaga o WAV (mesmo principio da foto original do aluno)
- falha    -> MANTEM o WAV, pra tentar de novo, marca a linha como falhou e loga
- sem fala -> apaga o WAV e marca a linha como falhou (nao ha o que tentar de novo)

Nenhum desses tres caminhos roda quando o PROCESSO MORRE no meio (kill, queda de
energia, reboot): o `except` nunca chega a executar e o WAV fica no disco pra
sempre. Por isso existe `apagar_wavs_orfaos` — a varredura que fecha esse furo.
"""

import datetime
import glob
import logging
import os
import re
import time
import wave

from cupcam.audio import transcricao as modulo_transcricao
from cupcam.config import MANTER_AUDIO, RETENCAO_AUDIO_DIAS

logger = logging.getLogger("cupcam")

# Casa tanto o nome novo por trecho (sessao-12-3.wav) quanto o antigo sem sufixo
# (sessao-12.wav), que ainda existe em disco nas maquinas que rodaram a versao
# anterior — um orfao com o nome velho tambem precisa ser varrido.
_PADRAO_WAV_DE_SESSAO = re.compile(r"^sessao-(\d+)(?:-\d+)?\.wav$")


def _duracao_do_wav(caminho):
    """Duracao em segundos, ou None se o arquivo nao for um WAV legivel.

    Duracao e' informacao ACESSORIA: sem ela a transcricao ainda vale. Por isso
    qualquer defeito no arquivo vira None em vez de excecao.

    EOFError entra na lista junto com wave.Error porque o modulo `wave` levanta
    EOFError (nao wave.Error) num arquivo cortado no meio — o caso real de uma
    queda de energia durante a aula. Deixar escapar mataria o pos-sessao inteiro
    e o audio nunca seria transcrito.
    """
    try:
        with wave.open(caminho) as arquivo:
            taxa = arquivo.getframerate()
            return int(arquivo.getnframes() / taxa) if taxa else None
    except (wave.Error, EOFError, OSError):
        return None


def _inicio_da_gravacao(caminho, duracao_seg):
    """Instante em que o microfone abriu, deduzido do proprio WAV.

    A transcricao roda num processo SEPARADO, depois da aula — ele nao tem o
    objeto do gravador nem o relogio do momento da captura. O que sobra em
    disco e' o arquivo: a data de modificacao e' quando a gravacao FECHOU, e
    subtrair a duracao devolve quando ela abriu.

    Nao e' estimativa grosseira: o WAV e' escrito de uma vez em `parar()`, entao
    a mtime cai no fim da captura, e a duracao vem do proprio cabecalho do
    arquivo. O erro fica na casa do tempo de escrita — desprezivel diante dos
    ~15s entre duas leituras de engajamento.

    Devolve None quando nao da' pra saber (arquivo ilegivel, duracao
    desconhecida). None e' resultado honesto: melhor a IA dizer que nao consegue
    cruzar do que cruzar com uma ancora inventada.
    """
    if duracao_seg is None:
        return None
    try:
        fechou_em = datetime.datetime.fromtimestamp(os.path.getmtime(caminho))
    except OSError:
        return None
    abriu_em = fechou_em - datetime.timedelta(seconds=duracao_seg)
    return abriu_em.strftime("%Y-%m-%d %H:%M:%S")


def processar_audio_da_sessao(
    sessao_id,
    caminho_wav,
    transcrever=None,
    iniciar=None,
    concluir=None,
    falhar=None,
    registrar=None,
):
    """Transcreve o audio da sessao. Devolve o id da transcricao, ou None.

    O ciclo de vida mudou em 30/07/2026: a linha nasce em 'transcrevendo' ANTES
    de o modelo rodar, e vira 'pronta' ou 'falhou' depois. Antes ela so' existia
    no sucesso, e a tela nao tinha como distinguir "processando" de "esta aula
    nao teve audio".

    Os callbacks sao injetaveis pro teste rodar sem modelo de centenas de MB e
    sem banco. Em producao ficam None e o modulo usa os de verdade. `registrar`
    e' o registro de conteudo da feature C — roda depois de a transcricao ficar
    pronta, porque e' dela que ele se alimenta.
    """
    from cupcam.ia.registro_aula import registrar_conteudo_da_sessao
    from cupcam.persistencia.sincronizacao import subir_sem_falhar
    from cupcam.persistencia.banco import (
        concluir_transcricao,
        falhar_transcricao,
        iniciar_transcricao,
    )

    transcrever = transcrever or modulo_transcricao.transcrever
    iniciar = iniciar or iniciar_transcricao
    concluir = concluir or concluir_transcricao
    falhar = falhar or falhar_transcricao
    registrar = registrar or registrar_conteudo_da_sessao

    if not os.path.exists(caminho_wav):
        # Sem audio nao ha o que rastrear: criar a linha faria a tela dizer
        # "transcrevendo" pra uma aula que nunca gravou nada.
        logger.warning(f"[audio] nada a transcrever: {caminho_wav} nao existe")
        return None

    duracao = _duracao_do_wav(caminho_wav)

    try:
        # A duracao vai JA no iniciar (nao so' no concluir): e' ela que dimensiona
        # o prazo de timeout enquanto o estado e' 'transcrevendo'. Sem ela, uma
        # aula longa era dada como perdida em 10 min e a tela oferecia um
        # "tentar de novo" que rodaria um segundo processo sobre o mesmo WAV.
        transcricao_id = iniciar(
            sessao_id, duracao, gravacao_iniciada_em=_inicio_da_gravacao(caminho_wav, duracao)
        )
    except Exception as erro:
        logger.warning(f"[audio] falha ao abrir a transcricao da sessao {sessao_id}: {erro!r}")
        return None

    # SOBE AGORA, com a linha ainda em 'transcrevendo' (21/08/2026).
    #
    # Sem esta subida a aula com audio so' chegava ao site quando TUDO
    # terminava — carregar o modelo (~670 MB), transcrever, chamar o Gemini pro
    # conteudo. Minutos em que o professor abria o relatorio e nao via a aula
    # que acabara de dar, sem nada explicando a ausencia.
    #
    # A tela ja' sabe mostrar 'transcrevendo' ("Transcrevendo o áudio… Esta tela
    # atualiza sozinha", com o ponto pulsando e recarga automatica): o que
    # faltava era o estado CHEGAR nela. Uma aula visivel dizendo "estou
    # processando" e' melhor que uma aula ausente.
    #
    # sem_falhar porque a rede aqui nao pode derrubar a transcricao: se falhar,
    # a subida do fim sobe esta sessao junto, que e' o comportamento de antes.
    try:
        if subir_sem_falhar([sessao_id]) is not None:
            logger.info(
                f"[turso] sessao {sessao_id} publicada como 'transcrevendo' — "
                "a aula ja' aparece no site enquanto o audio e' processado"
            )
    except Exception as erro:
        logger.warning(f"[turso] nao deu pra publicar o estado 'transcrevendo': {erro!r}")

    inicio = time.perf_counter()
    try:
        resultado = transcrever(caminho_wav)
    except Exception as erro:
        # WAV preservado de proposito: e' o que torna o "tentar de novo" possivel.
        logger.warning(f"[audio] falha ao transcrever a sessao {sessao_id}: {erro!r}")
        _marcar_falha(falhar, transcricao_id, erro)
        _publicar_falha(subir_sem_falhar, sessao_id)
        return None

    # Cronometro por etapa (29/09/2026): a aula 66 levou ~75s so' pra
    # transcrever 87s de audio, contra 7,5s medidos isolados no mesmo WAV.
    # Sem o tempo no log nao da' pra saber qual etapa pesou.
    gasto = time.perf_counter() - inicio
    logger.info(
        f"[audio] sessao {sessao_id}: {duracao or 0:.0f}s de audio transcritos em "
        f"{gasto:.1f}s (inclui carregar o modelo)"
    )

    if not resultado.get("texto", "").strip():
        logger.info(f"[audio] sessao {sessao_id} sem fala reconhecida; audio descartado")
        _marcar_falha(falhar, transcricao_id, "nenhuma fala reconhecida no audio")
        _publicar_falha(subir_sem_falhar, sessao_id)
        _apagar(caminho_wav)
        return None

    try:
        concluir(
            transcricao_id=transcricao_id,
            texto=resultado["texto"],
            modelo=resultado["modelo"],
            duracao_seg=duracao,
            trechos=resultado["trechos"],
        )
    except Exception as erro:
        logger.warning(
            f"[audio] falha ao gravar a transcricao da sessao {sessao_id}: {erro!r}"
        )
        _marcar_falha(falhar, transcricao_id, erro)
        _publicar_falha(subir_sem_falhar, sessao_id)
        return None

    _apagar(caminho_wav)

    # A transcricao SOBE ANTES do conteudo (29/09/2026). O resumo depende do
    # Gemini, que agora insiste ate ~35s quando esta sobrecarregado (ver
    # ia/conteudo.py) — segurar a transcricao pronta atras dele deixaria o
    # professor olhando "transcrevendo" a toa. Custa uma subida a mais.
    _subir_e_logar(subir_sem_falhar, sessao_id, "apos transcrever")

    # Registro do conteudo (feature C): a transcricao esta pronta e o texto ja
    # esta no banco, entao esta e' a hora. Try/except proprio pelo mesmo motivo
    # dos insights no main: o registro e' acessorio, e uma falha aqui nao pode
    # fazer a transcricao que acabou de dar certo parecer perdida.
    inicio = time.perf_counter()
    try:
        conteudo_id = registrar(sessao_id)
    except Exception as erro:
        conteudo_id = None
        logger.warning(
            f"[conteudo] falha ao registrar o conteudo da sessao {sessao_id}: {erro!r}"
        )
    logger.info(
        f"[conteudo] sessao {sessao_id}: resumo tratado em {time.perf_counter() - inicio:.1f}s"
    )

    # A SEGUNDA subida desta aula, so' se o conteudo nasceu: o main ja' subiu a
    # sessao quando ela encerrou, e o conteudo nasce aqui, neste processo
    # separado. Sem conteudo novo nao ha o que levar.
    if conteudo_id is not None:
        _subir_e_logar(subir_sem_falhar, sessao_id, "com o conteudo")

    logger.info(f"[audio] sessao {sessao_id} transcrita (transcricao {transcricao_id})")
    return transcricao_id


def apagar_wavs_orfaos(diretorio, agora=None):
    """Apaga WAVs de aulas ja encerradas que nenhum fluxo veio buscar. Devolve quantos.

    POR QUE EXISTE: os tres caminhos de `processar_audio_da_sessao` so' rodam se o
    processo chegar ate eles. Se ele morre entre `iniciar_transcricao` e
    `concluir_transcricao` — kill, queda de energia, reboot — o `except` nunca
    executa e o WAV fica no disco indefinidamente. Nao era hipotese: em 31/07/2026
    havia um `sessao-20.wav` de 2,4 MB parado ha um dia, sem linha na tabela.

    Audio de sala de aula acumulando em disco contraria o principio de privacidade
    do CLAUDE.md — "o WAV e' apagado assim que a transcricao sai, mesmo principio
    da foto original do aluno". Uma varredura fecha o furo sem cron nem processo
    extra, no mesmo gancho de `apagar_transcricoes_expiradas`.

    O QUE NAO APAGA (nesta ordem de protecao):
    1. WAV de sessao AINDA ABERTA — a aula pode estar gravando neste instante.
    2. WAV de transcricao em 'transcrevendo' DENTRO do prazo — ha um processo vivo
       trabalhando nele. O prazo e' o mesmo criterio de `_estado_efetivo`
       (duracao x FATOR_TIMEOUT_TRANSCRICAO, com piso), pra as duas visoes nunca
       divergirem: apagar aqui o audio de algo que a tela mostra como
       "transcrevendo" destruiria justamente o que permite o "tentar de novo".
    3. WAV de transcricao 'falhou' — o WAV E' o insumo do botao "tentar de novo".
       Ele some pela expiracao dos 60 dias, junto com a linha, nao por esta varredura.
    4. WAV dentro de RETENCAO_AUDIO_DIAS — recurso TEMPORARIO de 31/07/2026 pro
       professor ouvir a aula na tela de relatorio. Diferente das outras tres,
       esta protecao VENCE sozinha: passados os dias, o arquivo e' varrido
       normalmente. Sai daqui quando o recurso sair.

    As protecoes 2 e 3 olham TODAS as transcricoes da sessao, nao so' a mais
    recente: com o microfone religado no meio da aula, uma sessao tem varios
    trechos e varias transcricoes, e o banco nao guarda qual linha veio de qual
    arquivo. Decidir pela mais recente apagaria o WAV de um trecho que falhou so'
    porque um trecho posterior ficou pronto. Na duvida sobre a correspondencia,
    preserva-se o audio da sessao inteira — o erro caro aqui e' apagar demais.

    Ou seja: sobra pra apagar o audio que nenhum fluxo reclama — sessao encerrada
    sem linha nenhuma, ou so' com orfas vencidas que ninguem esta processando.
    """
    from cupcam.persistencia.banco import ESTADO_TRANSCREVENDO, get_connection
    from cupcam.persistencia.consultas import (
        FATOR_TIMEOUT_TRANSCRICAO,
        TIMEOUT_MINIMO_TRANSCRICAO_SEG,
    )

    if MANTER_AUDIO:
        # Mesma logica do _apagar: a flag de teste existe pra o usuario escutar o
        # audio depois. Varrer por baixo dela tiraria o arquivo que ele quer ouvir.
        return 0

    agora = agora or datetime.datetime.now()
    apagados = 0

    for caminho in sorted(glob.glob(os.path.join(diretorio, "sessao-*.wav"))):
        encontrado = _PADRAO_WAV_DE_SESSAO.match(os.path.basename(caminho))
        if encontrado is None:
            # Arquivo que nao segue o padrao nao e' nosso: nao apagamos o que
            # nao sabemos identificar.
            continue
        sessao_id = int(encontrado.group(1))

        with get_connection() as conn:
            sessao = conn.execute(
                "SELECT encerrada_em FROM sessoes WHERE id = ?", (sessao_id,)
            ).fetchone()
            transcricoes = conn.execute(
                "SELECT duracao_seg, gerada_em, estado FROM transcricoes "
                "WHERE sessao_id = ?",
                (sessao_id,),
            ).fetchall()

        if sessao is None:
            # Sessao inexistente (banco trocado/limpo): o audio nao tem mais dono
            # nem como ser transcrito. Guardar audio de sala sem finalidade e'
            # exatamente o que a regra de privacidade proibe.
            pass
        elif sessao["encerrada_em"] is None:
            continue  # Protecao 1: aula em andamento, pode estar gravando agora.

        # Protecao 4 (TEMPORARIA): dentro da janela de retencao o audio fica pro
        # professor ouvir na tela de relatorio. Sem isto a varredura levaria
        # justamente o arquivo que `_apagar` acabou de preservar.
        if _dentro_da_retencao(caminho, agora):
            continue

        # Protecoes 2 e 3: basta UMA transcricao da sessao ainda precisar de
        # audio pra o arquivo ficar. Ver a nota sobre trechos na docstring.
        if any(
            _transcricao_viva(
                t, agora, FATOR_TIMEOUT_TRANSCRICAO, TIMEOUT_MINIMO_TRANSCRICAO_SEG,
                ESTADO_TRANSCREVENDO,
            )
            for t in transcricoes
        ):
            continue

        _apagar(caminho)
        if not os.path.exists(caminho):
            apagados += 1
            logger.info(f"[audio] WAV orfao da sessao {sessao_id} apagado: {caminho}")

    return apagados


def _transcricao_viva(transcricao, agora, fator, piso, estado_transcrevendo):
    """True quando algum fluxo ainda tem uso legitimo pro WAV.

    Vale pra transcricao que ainda roda dentro do prazo E pra que falhou (cujo
    WAV alimenta o "tentar de novo"). So' a orfa VENCIDA libera o arquivo.
    """
    if transcricao["estado"] != estado_transcrevendo:
        # 'pronta' ja apagou o WAV no fluxo feliz; 'falhou' preserva de proposito.
        return transcricao["estado"] != "pronta"

    prazo = max((transcricao["duracao_seg"] or 0) * fator, piso)
    try:
        inicio = datetime.datetime.strptime(
            transcricao["gerada_em"], "%Y-%m-%d %H:%M:%S"
        )
    except (ValueError, TypeError):
        # Timestamp ilegivel: na duvida, PRESERVA. Apagar audio por causa de um
        # campo corrompido e' o erro caro; manter o arquivo mais um ciclo nao e'.
        return True
    return (agora - inicio).total_seconds() <= prazo


def _subir_e_logar(subir, sessao_id, momento):
    """Sobe a aula pro Turso e registra quantas linhas foram. `sem_falhar`: nunca levanta."""
    inicio = time.perf_counter()
    enviadas = subir([sessao_id])
    if enviadas is not None:
        logger.info(
            f"[turso] aula enviada {momento} a sessao {sessao_id}: "
            f"{sum(enviadas.values())} linhas em {time.perf_counter() - inicio:.1f}s"
        )


def _publicar_falha(subir, sessao_id):
    """Leva o 'falhou' pra nuvem.

    A sessao ja' subiu como 'transcrevendo' antes de transcrever. Sem esta
    subida, o site mostrava "transcrevendo" pra sempre numa aula cuja
    transcricao ja' tinha falhado no notebook — visto em 28/09/2026 na sessao
    65 (microfone mudo, "nenhuma fala reconhecida"). Nunca levanta: e' o mesmo
    `sem_falhar` do resto do arquivo.
    """
    if subir([sessao_id]) is None:
        logger.warning(f"[turso] a falha da transcricao da sessao {sessao_id} nao subiu agora")


def _marcar_falha(falhar, transcricao_id, erro):
    """Registra a falha sem deixar um erro AQUI mascarar o erro original.

    Se o proprio banco estiver fora, o log ja tem o motivo verdadeiro — perder o
    rastro dele por causa de uma excecao secundaria seria pior.
    """
    try:
        falhar(transcricao_id, erro)
    except Exception as erro_ao_falhar:
        logger.warning(f"[audio] nao consegui marcar a falha: {erro_ao_falhar!r}")


def _dentro_da_retencao(caminho, agora=None):
    """True enquanto o WAV ainda esta na janela pro professor ouvir a aula.

    TEMPORARIO — sai na versao definitiva junto com RETENCAO_AUDIO_DIAS (ver
    cupcam/config.py). Com o prazo em 0 devolve sempre False e o ciclo de vida
    volta a ser o do CLAUDE.md: o audio some assim que a transcricao sai.

    O relogio e' o mtime do ARQUIVO, nao a data da transcricao no banco. E' o
    unico dado que existe sem consultar o banco, o que mantem esta funcao
    utilizavel tanto no `_apagar` (fluxo feliz) quanto na varredura de orfaos —
    e vale tambem pro WAV cuja linha na tabela nunca chegou a existir.

    Arquivo sem mtime legivel resolve pra False: na duvida sobre a idade, vale a
    regra PERMANENTE de privacidade, nao esta excecao temporaria. Proteger um
    arquivo cuja idade nao da' pra saber seria guarda indefinida disfarcada.
    """
    if RETENCAO_AUDIO_DIAS <= 0:
        return False
    agora = agora or datetime.datetime.now()
    try:
        gravado_em = datetime.datetime.fromtimestamp(os.path.getmtime(caminho))
    except OSError:
        return False
    return (agora - gravado_em).days < RETENCAO_AUDIO_DIAS


def _apagar(caminho):
    """Apaga o WAV, a menos que MANTER_AUDIO ou a retencao temporaria o segurem.

    MANTER_AUDIO e' flag de TESTE (ver cupcam/config.py): serve pra escutar o
    audio e conferir contra o texto enquanto o microfone e o modelo sao
    calibrados. Em producao fica desligada.

    RETENCAO_AUDIO_DIAS e' o recurso TEMPORARIO de 31/07/2026 (ouvir a aula na
    tela de relatorio): segura o arquivo por alguns dias em vez de apagar na
    hora. Diferente de MANTER_AUDIO, tem PRAZO — `apagar_wavs_orfaos` volta e
    leva o arquivo quando ele vence.
    """
    if MANTER_AUDIO:
        logger.info(f"[audio] CUPCAM_MANTER_AUDIO ligado: {caminho} preservado")
        return
    if _dentro_da_retencao(caminho):
        logger.info(
            f"[audio] {caminho} preservado por ate {RETENCAO_AUDIO_DIAS} dias "
            "pro professor ouvir (recurso temporario)"
        )
        return
    try:
        os.remove(caminho)
    except OSError as erro:
        logger.warning(f"[audio] nao consegui apagar {caminho}: {erro!r}")
