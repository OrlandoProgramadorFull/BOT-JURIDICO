@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=py -3.12"
python --version >nul 2>&1 && set "PY=python"
if exist "%LOCALAPPDATA%\Python\pythoncore-3.12-64\python.exe" set "PY="%LOCALAPPDATA%\Python\pythoncore-3.12-64\python.exe""
set PYTHONIOENCODING=utf-8
echo. >> "%~dp0execucao.log"
echo ===== %date% %time% - atualizacao diaria (Projudi + KL + Painel) ===== >> "%~dp0execucao.log"
%PY% bot_projudi.py --gravar >> "%~dp0execucao.log" 2>&1
