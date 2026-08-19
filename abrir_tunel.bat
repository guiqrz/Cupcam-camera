@echo off
REM Abre o tunel do ngrok apontando pra API do CUPCAM (porta 8000).
REM
REM O dominio esta FIXO aqui de proposito: sem --domain o ngrok sorteia uma URL
REM nova a cada execucao, e a Vercel aponta pra um endereco so'. Uma URL
REM sorteada significaria reconfigurar a Vercel e refazer o deploy toda vez.
REM
REM Rode DEPOIS de subir a API (subir_api_exposta.bat), noutro terminal.
REM A API precisa estar de pe: o tunel so' encaminha, nao sobe nada sozinho.
REM
REM As aspas ficam no USO da variavel, nunca no `set`: `set NGROK="..."` guarda
REM as aspas DENTRO do valor, e a linha final vira `""caminho"" http 8000`, que
REM o cmd rejeita. Pelo `start` do MOSTRAR_APP.bat esse erro nem aparece -- a
REM janela abre e fecha antes de dar pra ler.

set NGROK=%LOCALAPPDATA%\Microsoft\WinGet\Packages\Ngrok.Ngrok_Microsoft.Winget.Source_8wekyb3d8bbwe\ngrok.exe
set DOMINIO=linoleum-armory-swampland.ngrok-free.dev

if not exist "%NGROK%" (
    echo.
    echo  [X] ngrok nao encontrado em:
    echo      %NGROK%
    echo.
    echo  Reinstale com:  winget install --id ngrok.ngrok
    echo.
    pause
    exit /b 1
)

echo.
echo  Tunel do CUPCAM
echo    dominio : https://%DOMINIO%
echo    destino : http://localhost:8000
echo.
echo  A API precisa ja estar rodando (subir_api_exposta.bat).
echo  Feche esta janela pra fechar o tunel.
echo.

"%NGROK%" http 8000 --domain=%DOMINIO%
pause
