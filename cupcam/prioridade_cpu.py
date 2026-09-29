"""Tira este processo do "modo de eficiencia" (EcoQoS) do Windows.

POR QUE (medido em 28/09/2026): no plano de energia Equilibrado, o Windows 11
trata processo sem janela em foco como "em segundo plano" e o empurra pros
nucleos de eficiencia em clock baixo. A captura e' exatamente esse caso — a API
a dispara e o professor fica olhando o navegador. Medido no mesmo notebook,
mesmo modelo, mesma entrada:

    reconhecimento de 1 rosto (insightface)   1.555 ms  ->  44 ms   (35x)
    multiplicacao 600x600 no numpy               37 ms  ->  1,7 ms (22x)

Um processo que so' dormia 5s antes de medir ja caia na limitacao — ela nao
depende de biblioteca nenhuma, e' o sistema. A correcao oficial e'
`SetProcessInformation(ProcessPowerThrottling)` com StateMask 0 ("nao me
limite"), da propria kernel32: sem dependencia nova, sem admin.

So' vale pro processo que chama — filho nao herda. Por isso cada ponto de
entrada que faz trabalho pesado chama por conta propria.
"""

import ctypes
import logging
import sys

logger = logging.getLogger("cupcam")

# Constantes da API do Windows (processthreadsapi.h).
_PROCESS_POWER_THROTTLING = 4  # PROCESS_INFORMATION_CLASS.ProcessPowerThrottling
_VERSAO_ESTRUTURA = 1  # PROCESS_POWER_THROTTLING_CURRENT_VERSION
_LIMITAR_VELOCIDADE = 0x1  # PROCESS_POWER_THROTTLING_EXECUTION_SPEED
# Sem isto o Windows tambem afrouxa a resolucao do timer do processo em segundo
# plano, e o time.sleep() do limitador de FPS passa a dormir mais que o pedido.
_IGNORAR_RESOLUCAO_TIMER = 0x4  # PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION


def desligar_limitacao_de_energia():
    """Pede ao Windows pra nao limitar a CPU deste processo. Devolve True se conseguiu.

    Nunca levanta: fora do Windows (a suite roda em CI Linux) devolve False, e
    uma falha da chamada so' vira aviso no log — a captura sobe do mesmo jeito,
    mais lenta, que e' melhor do que nao subir.
    """
    if sys.platform != "win32":
        return False

    from ctypes import wintypes

    class _EstadoLimitacao(ctypes.Structure):
        _fields_ = [
            ("Version", wintypes.ULONG),
            ("ControlMask", wintypes.ULONG),
            ("StateMask", wintypes.ULONG),
        ]

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # restype/argtypes explicitos NAO sao detalhe: sem eles o ctypes passa o
        # pseudo-handle -1 como int de 32 bits e a chamada falha com erro 6
        # (handle invalido) — foi o que aconteceu na primeira tentativa.
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.SetProcessInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel32.SetProcessInformation.restype = wintypes.BOOL

        estado = _EstadoLimitacao(
            _VERSAO_ESTRUTURA,
            _LIMITAR_VELOCIDADE | _IGNORAR_RESOLUCAO_TIMER,
            0,  # StateMask 0 nos bits controlados = "desligado"
        )
        ok = kernel32.SetProcessInformation(
            kernel32.GetCurrentProcess(),
            _PROCESS_POWER_THROTTLING,
            ctypes.byref(estado),
            ctypes.sizeof(estado),
        )
    except (AttributeError, OSError) as erro:
        # AttributeError: Windows antigo sem SetProcessInformation.
        logger.warning(f"[cpu] nao foi possivel desligar a limitacao de energia: {erro!r}")
        return False

    if not ok:
        logger.warning(
            f"[cpu] Windows recusou desligar a limitacao de energia (erro {ctypes.get_last_error()})"
        )
        return False
    return True
