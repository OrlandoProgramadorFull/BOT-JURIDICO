@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Agenda o bot para rodar TODO DIA: le o Projudi, atualiza a KL e gera o Painel Juridico.
echo (se o computador estiver desligado no horario, ele roda assim que for ligado)
echo.
set "HORA=08:00"
set /p HORA=Que horas o bot deve rodar todo dia? [Enter = 08:00]:
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$bat = '%~dp03_ATUALIZAR_KL.bat';" ^
  "$a = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument ('/c \"\"' + $bat + '\"\"') -WorkingDirectory '%~dp0';" ^
  "$t = New-ScheduledTaskTrigger -Daily -At '%HORA%';" ^
  "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 6) -MultipleInstances IgnoreNew;" ^
  "Register-ScheduledTask -TaskName 'Bot Processos KL' -Action $a -Trigger $t -Settings $s -Description 'Todo dia: Projudi (KAELE) -> KL -> Painel Juridico' -Force | Out-Null;" ^
  "$i = Get-ScheduledTaskInfo -TaskName 'Bot Processos KL'; Write-Host ('Agendado! Proxima execucao: ' + $i.NextRunTime)"
echo.
echo O painel atualizado fica em: %~dp0relatorios\painel_juridico.html
pause
