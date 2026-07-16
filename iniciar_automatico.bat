@echo off
cd /d %~dp0
:loop
py -m cupcam.main
echo [%date% %time%] cupcam.main encerrou, reiniciando em 30s... >> reinicios_automaticos.log
ping -n 31 127.0.0.1 > nul
goto loop
