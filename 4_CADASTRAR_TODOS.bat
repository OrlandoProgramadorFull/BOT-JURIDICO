@echo off
chcp 65001 >nul
cd /d "%~dp0"
python --version >nul 2>&1 && (set "PY=python") || (set "PY=py -3.12")
echo Cadastra na KL os processos novos e atualiza os existentes, devagar,
echo dos mais antigos para os mais recentes (os recentes ficam no topo da lista da KL).
echo Usa a ultima leitura do Projudi (leitura_projudi.json). Log em execucao.log
%PY% bot_projudi.py --gravar --cadastrar-novos --da-ultima-leitura >> "%~dp0execucao.log" 2>&1
echo Pronto. Veja o relatorio na pasta relatorios.
pause
