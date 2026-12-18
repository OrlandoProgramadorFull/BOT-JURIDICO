@echo off
chcp 65001 >nul
cd /d "%~dp0"
python --version >nul 2>&1 && (set "PY=python") || (set "PY=py -3.12")
%PY% bot_processos.py --login
pause
