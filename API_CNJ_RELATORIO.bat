@echo off
chcp 65001 >nul
cd /d "%~dp0"
python --version >nul 2>&1 && (set "PY=python") || (set "PY=py -3.12")
rem Alternativa sem login no Projudi: le os processos do Juridico KL e consulta a API do CNJ
%PY% bot_processos.py
pause
