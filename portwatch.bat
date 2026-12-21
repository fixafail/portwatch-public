@echo off
rem Portwatch v2 launcher (Console Fidelity Tracker). Double-click for the menu, or pass a command:
rem   portwatch.bat run                 one full run: crawl, evaluate, build (never uploads)
rem   portwatch.bat run --loop          full run every 3 hours until the window is closed (Ctrl+C)
rem   portwatch.bat run --loop 2        same, every 2 hours (whole hours, 1-24)
rem   portwatch.bat status              show stored repos and fidelity scores
rem   portwatch.bat <any portwatch command and options>, e.g. evaluate --repo sh4rron/vcrr
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1

where python >nul 2>nul
if errorlevel 1 (
    echo Python wurde nicht gefunden. Bitte Python 3.11+ installieren und zum PATH hinzufuegen.
    pause
    exit /b 1
)

if /i "%~1"=="run" if /i "%~2"=="--loop" (
    set "HOURS=%~3"
    goto loop
)
if /i "%~1"=="run" goto run
if not "%~1"=="" (
    python -m portwatch %*
    exit /b %errorlevel%
)

:menu
echo.
echo  ================= PORTWATCH v2 (FIDELITY) =================
echo   1  Kompletter Lauf (crawl + evaluate + Website bauen, ohne Upload)
echo  11  Dauerbetrieb: kompletter Lauf alle 3 Stunden (Fenster offen lassen)
echo   2  Nur crawl (neue Commits, README, Releases, Issues)
echo   3  Nur evaluate (Pruefliste + zwei getrennte KI-Pruefungen + Gegenpruefung)
echo   4  Status anzeigen (Fidelity-Scores + Menu Bias)
echo   5  Abstammung (Kind/Vater) anzeigen
echo   6  Tests ausfuehren (offline)
echo   7  KI-Sicherheitstest (live, kostet ein paar Cent)
echo   8  Website lokal bauen
echo   9  Aenderungen seit der Online-Version anzeigen
echo  10  Freigegebenen Stand hochladen
echo   0  Beenden
echo  ===========================================================
set "choice="
set /p choice=Auswahl:
if "%choice%"=="1" call :run & goto menu
if "%choice%"=="11" set "HOURS=3" & goto loop
if "%choice%"=="2" python -m portwatch crawl & goto menu
if "%choice%"=="3" python -m portwatch evaluate & goto menu
if "%choice%"=="4" python -m portwatch status & goto menu
if "%choice%"=="5" python -m portwatch lineage & goto menu
if "%choice%"=="6" python -m unittest discover -s tests -t . & goto menu
if "%choice%"=="7" python -m tests.live_ai_check & goto menu
if "%choice%"=="8" python -m portwatch build & goto menu
if "%choice%"=="9" python -m portwatch review & goto menu
if "%choice%"=="10" python -m portwatch upload & goto menu
if "%choice%"=="0" exit /b 0
echo Ungueltige Auswahl.
goto menu

:loop
rem continuous mode: one full run, then wait HOURS hours, again and again (Ctrl+C ends it)
if "%HOURS%"=="" set "HOURS=3"
set /a "HOURS=%HOURS%" 2>nul
if %HOURS% LSS 1 set "HOURS=3"
if %HOURS% GTR 24 set "HOURS=24"
set /a "WAIT=%HOURS%*3600"
title Portwatch - Dauerbetrieb alle %HOURS% h
echo.
echo  Dauerbetrieb: kompletter Lauf alle %HOURS% Stunden. Beenden: Fenster schliessen oder Strg+C.
:loop_again
call :run
for /f "delims=" %%t in ('powershell -NoProfile -Command "(Get-Date).AddHours(%HOURS%).ToString('dd.MM.yyyy HH:mm')"') do set "NEXT=%%t"
echo.
echo  [%date% %time:~0,5%] Lauf beendet. Naechster Lauf: %NEXT%
rem PowerShell's Start-Sleep, not "timeout": Git for Windows ships a different timeout.exe
powershell -NoProfile -Command "Start-Sleep -Seconds %WAIT%"
goto loop_again

:run
rem one full job: crawl, evaluate, build (log in data\logs, never two runs at once)
if not exist "data\logs" mkdir "data\logs"
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set "TODAY=%%i"
set "LOG=data\logs\run-%TODAY%.log"
echo  [%date% %time:~0,5%] Lauf startet ... (Log: %LOG%)
python -m portwatch run >> "%LOG%" 2>&1
set "RC=%errorlevel%"
powershell -NoProfile -Command "Get-Content -Tail 15 -Path $env:LOG"
exit /b %RC%
