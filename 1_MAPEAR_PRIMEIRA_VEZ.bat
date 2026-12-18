@echo off
chcp 65001 >nul
cd /d "%~dp0"
python --version >nul 2>&1 && (set "PY=python") || (set "PY=py -3.12")
echo Rodando com o navegador visivel, 3 processos, salvando as telas na pasta "mapa". Nada e gravado na KL.
%PY% bot_projudi.py --mapear --limite 3
pause
