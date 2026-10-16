@echo off
REM Sobe TUDO que o site precisa, num clique so'.
REM
REM Abre duas janelas: a API (porta 8000) e o tunel (a URL publica). As duas
REM ficam abertas de proposito -- sao onde o erro aparece se algo der errado.
REM Fechar as duas tira o app do ar.
REM
REM A Vercel serve o site sozinha; o que depende desta maquina e' a API (que le
REM o cupcam.db) e o tunel (que da o endereco publico pra ela).

cd /d %~dp0
title CUPCAM - painel de controle

echo.
echo   ========================================
echo    CUPCAM - colocando o app no ar
echo   ========================================
echo.

REM --- A chave. Sem ela a API sobe com a de desenvolvimento, ou nem sobe. ---
REM Mora em %LOCALAPPDATA%\Cupcam, que o Windows nao limpa (a %TEMP% limpava e a
REM chave sumia). A %TEMP% fica so' como reserva pra quem ainda nao migrou.
set "PASTA_CHAVES=%LOCALAPPDATA%\Cupcam"
if not exist "%PASTA_CHAVES%\CHAVE_CUPCAM.txt" if not exist "%TEMP%\CHAVE_CUPCAM.txt" (
    echo   [X] A chave nao foi encontrada em:
    echo       %PASTA_CHAVES%\CHAVE_CUPCAM.txt
    echo.
    echo   Ela precisa ser a MESMA que esta em CUPCAM_API_KEY na Vercel,
    echo   senao o site recebe 401 quando estiver apontando pra este notebook.
    echo   Grave o valor nesse arquivo ^(uma linha, sem espaco^) e rode de novo.
    echo.
    pause
    exit /b 1
)

echo   [1/2] Subindo a API...
start "CUPCAM - API" /d "%~dp0" cmd /k powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\subir_api_exposta.ps1" -Origens https://cupcam-app.vercel.app

REM O tunel so' encaminha: aberto antes da API responder, as primeiras visitas
REM ao site pegam erro de conexao.
REM
REM ESPERA A API RESPONDER DE VERDADE, em vez de contar segundos: numa maquina
REM ocupada o uvicorn demora mais, e um `ping -n 9` fixo abriria o tunel cedo
REM demais sem avisar ninguem.
echo         aguardando a API responder...
powershell -NoProfile -Command "$fim = (Get-Date).AddSeconds(60); do { try { $r = Invoke-WebRequest 'http://127.0.0.1:8000/turmas' -Headers @{'X-API-Key'='x'} -UseBasicParsing -TimeoutSec 3 } catch { $r = $_.Exception.Response }; if ($r -and $r.StatusCode) { exit 0 }; Start-Sleep -Milliseconds 700 } while ((Get-Date) -lt $fim); exit 1"

if errorlevel 1 (
    echo.
    echo   [X] A API nao respondeu em 60 segundos.
    echo       Olhe a janela "CUPCAM - API" -- a mensagem de erro esta la'.
    echo.
    pause
    exit /b 1
)
echo         API no ar.

echo   [2/2] Abrindo o tunel...
REM `start /d` define o diretorio da janela nova, e o script vai por caminho
REM ABSOLUTO. A forma `cmd /k "cd /d ... && script.bat"` falha em silencio: o
REM cmd engole o encadeamento dentro das aspas, a janela abre e fecha, e o
REM tunel simplesmente nunca sobe -- sem erro nenhum na tela.
start "CUPCAM - Tunel" /d "%~dp0" cmd /k ""%~dp0abrir_tunel.bat""

REM Mesma logica pro tunel: ele leva alguns segundos pra autenticar e registrar
REM o dominio, e ate' la' responde 404. Confirmar que ele esta servindo a API
REM de verdade evita mandar o usuario abrir um site que ainda nao funciona.
echo         aguardando o tunel registrar o dominio...
powershell -NoProfile -Command "$fim = (Get-Date).AddSeconds(90); do { try { $r = Invoke-WebRequest 'https://linoleum-armory-swampland.ngrok-free.dev/turmas' -Headers @{'X-API-Key'='x'} -UseBasicParsing -TimeoutSec 5 } catch { $r = $_.Exception.Response }; if ($r -and $r.StatusCode -eq 401) { exit 0 }; Start-Sleep -Seconds 2 } while ((Get-Date) -lt $fim); exit 1"

if errorlevel 1 (
    echo.
    echo   [!] O tunel nao registrou o dominio em 90 segundos.
    echo       A API esta no ar, mas o site ainda nao alcanca ela.
    echo       Olhe a janela "CUPCAM - Tunel".
    echo.
    pause
    exit /b 1
)
echo         tunel no ar.

echo.
echo   ========================================
echo    Pronto. O app esta em:
echo.
echo    https://cupcam-app.vercel.app
echo   ========================================
echo.
echo   As duas janelas que abriram precisam ficar abertas.
echo   Fechar as duas tira o app do ar.
echo.
echo   Se o site der erro, olhe a janela "CUPCAM - API": e' la' que a
echo   mensagem aparece.
echo.
pause
