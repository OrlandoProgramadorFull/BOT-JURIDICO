@echo off
chcp 65001 >nul
cd /d "%~dp0"
python --version >nul 2>&1 && (set "PY=python") || (set "PY=py -3.12")
echo Instalando o Bot de Processos KL...
%PY% --version || (echo Instale o Python 3.11+ em python.org marcando "Add Python to PATH" & pause & exit /b 1)
%PY% -m pip install -r requirements.txt
%PY% -m playwright install chrome
echo.
echo Pronto. Agora: 1) preencha login e senha no config.ini  2) rode ENTRAR_NO_SISTEMA_KL.bat
pause
