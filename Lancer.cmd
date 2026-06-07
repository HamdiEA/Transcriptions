@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo [Transcripteur Audio] Recherche de Python...

set "PY="
for %%c in (py python) do (
    if not defined PY (
        where %%c >nul 2>nul && set "PY=%%c"
    )
)

if not defined PY (
    echo [Transcripteur Audio] Python introuvable. Installez Python 3.11 ou superieur puis relancez.
    pause
    exit /b 1
)

echo [Transcripteur Audio] Lancement du lanceur...
%PY% launcher.pyw
