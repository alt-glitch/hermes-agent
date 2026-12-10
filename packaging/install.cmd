@echo off
REM Hermes Agent installer for cmd.exe: runs install.ps1 with the same arguments.
REM   curl -fsSL https://hermes-agent.nousresearch.com/install.cmd -o install.cmd && install.cmd && del install.cmd
REM The install.ps1 beside this file is used when there is one; otherwise it is downloaded first.
setlocal
set "SCRIPT=%~dp0install.ps1"
if not exist "%SCRIPT%" (
    set "SCRIPT=%TEMP%\hermes-install.ps1"
    powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = 'Tls12'; Invoke-WebRequest -UseBasicParsing https://hermes-agent.nousresearch.com/install.ps1 -OutFile $env:TEMP\hermes-install.ps1" || goto failed
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT%" %* || goto failed
exit /b 0

:failed
echo.
echo  The install did not finish. Re-run it, or run in PowerShell:
echo    irm https://hermes-agent.nousresearch.com/install.ps1 ^| iex
exit /b 1
