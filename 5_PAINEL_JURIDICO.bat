@echo off
cd /d "%~dp0"
python --version >nul 2>&1 && (set "PY=python") || (set "PY=py -3.12")
echo Atualizando os dados da KL e gerando o Painel Juridico...
%PY% gerar_painel.py --atualizar-kl
pause
