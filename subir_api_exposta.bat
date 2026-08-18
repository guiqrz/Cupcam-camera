@echo off
REM Sobe a API do CUPCAM em modo exposto (pra ser publicada pelo tunel).
REM
REM Este .bat existe por causa da ExecutionPolicy do Windows, que nesta maquina
REM esta bloqueando .ps1 ("a execucao de scripts foi desabilitada neste
REM sistema"). O -ExecutionPolicy Bypass vale so' pra ESTA chamada: nao mexe na
REM politica da maquina, que e' configuracao de seguranca do Windows e nao deve
REM ser afrouxada por causa de um script nosso.
cd /d %~dp0
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\subir_api_exposta.ps1" %*
pause
