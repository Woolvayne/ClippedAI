@echo off
REM ---------------------------------------------------------------------------
REM  Schutz: bei Doppelklick (ohne Argumente) laeuft das Skript in einem
REM  Kindprozess. Das Fenster bleibt dadurch auch dann offen, wenn cmd wegen
REM  eines Syntaxfehlers mitten im Skript abbricht.
REM ---------------------------------------------------------------------------
if not "%~1"=="" goto uninstall_main
chcp 65001 >nul 2>&1
title ClippedAI Deinstallation
cmd /c ""%~f0" /__auto"
echo.
echo   =======================================================================
echo    Die Deinstallation ist beendet. Dieses Fenster bleibt offen.
echo    Protokoll: %USERPROFILE%\clippedai-uninstall.log
echo   =======================================================================
echo.
pause
exit /b

:uninstall_main
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1
title ClippedAI Deinstallation

REM ===========================================================================
REM  ClippedAI 2.0 - Deinstallation fuer Windows
REM  ---------------------------------------------------------------------------
REM  Entfernt, was install-windows.bat angelegt hat:
REM    - laufende Prozesse (clippedai serve, Caddy, cloudflared)
REM    - PATH-Eintraege mit "ClippedAI"
REM    - %LOCALAPPDATA%\ClippedAI          (Programm, venv, Logs, Tools, Selbsttest)
REM    - %LOCALAPPDATA%\ClippedAI-assets   (Noto-Emoji-Zwischendatei)
REM    - %LOCALAPPDATA%\ClippedAI-repo     (Git-Klon)
REM    - optional die gerenderten Clips in output\
REM    - optional Caddy-Zertifikate in %APPDATA%\Caddy
REM    - optional die per winget installierten Programme
REM
REM  Aufruf:
REM      uninstall-windows.bat                 interaktiv, mit Sicherheitsabfrage
REM      uninstall-windows.bat /S              ohne Rueckfragen (Standard: Daten sichern)
REM      uninstall-windows.bat /S /NoBackup    ohne Sicherung der Clips
REM      uninstall-windows.bat /S /Tools       auch Python, Git, FFmpeg, Caddy, cloudflared
REM      uninstall-windows.bat /S /PurgeCerts  auch die TLS-Zertifikate von Caddy
REM      uninstall-windows.bat /Debug          jede Zeile mitschreiben
REM
REM  Standard ist bewusst vorsichtig: gerenderte Clips werden gesichert, Caddy
REM  und Fremdprogramme bleiben erhalten.
REM ===========================================================================

set "APP_DIR=%LOCALAPPDATA%\ClippedAI"
set "ASSETS_DIR=%LOCALAPPDATA%\ClippedAI-assets"
set "GIT_DIR=%LOCALAPPDATA%\ClippedAI-repo"
set "CERT_DIR=%APPDATA%\Caddy"
set "LOG=%USERPROFILE%\clippedai-uninstall.log"
set "BACKUP="
set "INTERACTIVE=1"
set "WITH_TOOLS=0"
set "PURGE_CERTS=0"
set "BACKUP_OUTPUT=1"
set "FOUND_APP=0"
set "FOUND_ASSETS=0"
set "FOUND_REPO=0"
set "IS_CHECKOUT=0"
set "VPY="

:parse_args
if "%~1"=="" goto args_done
if /I "%~1"=="/S"           set "INTERACTIVE=0"
if /I "%~1"=="/Silent"      set "INTERACTIVE=0"
if /I "%~1"=="/Y"           set "INTERACTIVE=0"
if /I "%~1"=="/Tools"       set "WITH_TOOLS=1"
if /I "%~1"=="/PurgeCerts"  set "PURGE_CERTS=1"
if /I "%~1"=="/NoBackup"    set "BACKUP_OUTPUT=0"
if /I "%~1"=="/KeepData"    set "BACKUP_OUTPUT=0"
if /I "%~1"=="/Debug"       set "CLIPPEDAI_DEBUG=1"
if /I "%~1"=="/__auto"      set "CLIPPEDAI_CHILD=1"
if /I "%~1"=="/?"           goto usage
if /I "%~1"=="/help"        goto usage
if /I "%~1"=="/h"           goto usage
shift
goto parse_args
:args_done

echo.>>"%LOG%"
echo === ClippedAI Deinstallation - %DATE% %TIME% ===>>"%LOG%"
if defined CLIPPEDAI_DEBUG echo on

call :banner

REM --- Bestandsaufnahme ---------------------------------------------------
call :scan
if "!FOUND_APP!"=="0" if "!FOUND_ASSETS!"=="0" if "!FOUND_REPO!"=="0" (
  call :ok "Es wurde keine ClippedAI-Installation gefunden."
  call :note "Geprueft wurden: %APP_DIR%"
  call :note "                  %ASSETS_DIR%"
  call :note "                  %GIT_DIR%"
  goto end_ok
)

echo   Gefunden:
if "!FOUND_APP!"=="1"    echo     - Programmordner   %APP_DIR%
if "!FOUND_REPO!"=="1"   echo     - Git-Klon         %GIT_DIR%
if "!FOUND_ASSETS!"=="1" echo     - Zwischendateien  %ASSETS_DIR%
if "!IS_CHECKOUT!"=="1"  echo     - Achtung: %APP_DIR% ist ein Git-Checkout, der Ordner bleibt erhalten
echo.
echo   Entfernt werden Programm, venv, Konfiguration und Logs.
if "!BACKUP_OUTPUT!"=="1" (
  echo   Gerenderte Clips in output\ werden vorher nach %%USERPROFILE%%\ClippedAI-Ergebnisse-... gesichert.
) else (
  echo   Achtung: gerenderte Clips in output\ werden ohne Sicherung geloescht.
)
if "!WITH_TOOLS!"=="1" (
  echo   Zusaetzlich werden Python, Git, FFmpeg, Caddy und cloudflared deinstalliert.
) else (
  echo   Python, Git, FFmpeg, Caddy und cloudflared bleiben installiert.
)
echo.

if "!INTERACTIVE!"=="1" (
  call :confirm_wipe
  if not "!WIPE!"=="JA" (
    call :note "Abgebrochen, es wurde nichts geloescht."
    goto end_cancel
  )
)

REM --- 1. Prozesse beenden -----------------------------------------------
call :step "1/6 Laufende Prozesse beenden"
call :stop_clippedai
call :stop_caddy
call :stop_cloudflared

REM --- 2. PATH bereinigen -------------------------------------------------
call :step "2/6 PATH bereinigen"
call :clean_path

REM --- 3. Clips sichern ---------------------------------------------------
call :step "3/6 Daten"
call :backup_output

REM --- 4. Ordner loeschen -------------------------------------------------
call :step "4/6 Programmdateien entfernen"
call :remove_app
call :remove_repo
call :remove_assets

REM --- 5. Zertifikate -----------------------------------------------------
call :step "5/6 Caddy-Zertifikate"
call :handle_certs

REM --- 6. Fremdprogramme --------------------------------------------------
call :step "6/6 Installierte Programme"
call :handle_tools

call :summary
if defined REMAINS goto end_fail
goto end_ok


REM ===========================================================================
REM  Unterroutinen (kein PowerShell in if-Bloecken: cmd zaehlt Klammern auch
REM  in Anfuehrungszeichen und bricht sonst mitten im Skript ab)
REM ===========================================================================
:banner
echo.
echo   =======================================================================
echo    ClippedAI 2.0 - Deinstallation fuer Windows
echo   =======================================================================
echo.
exit /b 0

:step
echo.
echo   [%~1]
echo [STEP] %~1>>"%LOG%"
exit /b 0

:note
echo   -  %~1
echo [LOG ] %~1>>"%LOG%"
exit /b 0

:ok
echo   [OK] %~1
echo [OK  ] %~1>>"%LOG%"
exit /b 0

:warn
echo   [!!] %~1
echo [WARN] %~1>>"%LOG%"
exit /b 0

:fail
echo   [XX] %~1
echo [FAIL] %~1>>"%LOG%"
set "REMAINS=1"
exit /b 0

:confirm_wipe
set "WIPE="
echo   Zum Loeschen bitte JA eingeben und Enter druecken.
set /p "WIPE=  Alles entfernen? [JA/nein]: "
exit /b 0

:confirm_tools
set "TOOLS_YES="
set /p "TOOLS_YES=  Auch diese Programme deinstallieren? [j/N]: "
exit /b 0

:confirm_certs
set "CERTS_YES="
set /p "CERTS_YES=  Zertifikate loeschen? [j/N]: "
exit /b 0

:scan
if exist "%APP_DIR%\clippedai\__main__.py" set "FOUND_APP=1"
if exist "%GIT_DIR%\.git" set "FOUND_REPO=1"
if exist "%ASSETS_DIR%" set "FOUND_ASSETS=1"
if not "!FOUND_APP!"=="1" if exist "%APP_DIR%\.env" set "FOUND_APP=1"
if "!FOUND_APP!"=="1" if exist "%APP_DIR%\.git" set "IS_CHECKOUT=1"
if "!FOUND_APP!"=="1" if exist "%APP_DIR%\.venv\Scripts\python.exe" set "VPY=%APP_DIR%\.venv\Scripts\python.exe"
exit /b 0

:stop_clippedai
set "FOUND_PROC=0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(python|pythonw)\.exe$' -and $_.CommandLine -and $_.CommandLine -match 'clippedai' }; foreach ($x in $p) { Write-Output ('clippedai pid ' + $x.ProcessId); Stop-Process -Id $x.ProcessId -Force -ErrorAction SilentlyContinue }; if ($p) { exit 3 } else { exit 0 }" >"%TEMP%\clippedai_proc.txt" 2>>"%LOG%"
type "%TEMP%\clippedai_proc.txt" >>"%LOG%" 2>nul
findstr /C:"clippedai pid" "%TEMP%\clippedai_proc.txt" >nul 2>&1
if not errorlevel 1 (
  call :ok "ClippedAI-Server beendet."
) else (
  call :note "Kein laufender ClippedAI-Server gefunden."
)
del /q "%TEMP%\clippedai_proc.txt" >nul 2>&1
timeout /t 1 /nobreak >nul 2>&1
exit /b 0

:stop_caddy
where caddy >nul 2>&1
if errorlevel 1 (
  call :note "Caddy ist nicht installiert."
  exit /b 0
)
if not exist "%APP_DIR%\Caddyfile" (
  call :note "Kein Caddyfile in %APP_DIR% - Caddy bleibt unberuehrt."
  exit /b 0
)
taskkill /F /IM caddy.exe >>"%LOG%" 2>&1
if errorlevel 1 (
  call :note "Caddy laeuft nicht."
) else (
  call :ok "Caddy beendet."
)
exit /b 0

:stop_cloudflared
tasklist /FI "IMAGENAME eq cloudflared.exe" 2>nul | findstr /I "cloudflared.exe" >nul
if errorlevel 1 (
  call :note "cloudflared laeuft nicht."
  exit /b 0
)
taskkill /F /IM cloudflared.exe >>"%LOG%" 2>&1
call :ok "cloudflared-Tunnel beendet."
exit /b 0

:clean_path
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = [Environment]::GetEnvironmentVariable('Path','User'); if (-not $p) { exit 0 }; $parts = @($p -split ';' | Where-Object { $_ -and ($_ -notmatch 'ClippedAI') }); $new = ($parts -join ';'); if ($new -ne $p) { [Environment]::SetEnvironmentVariable('Path', $new, 'User'); Write-Output 'changed' } ; exit 0" >"%TEMP%\clippedai_path.txt" 2>>"%LOG%"
findstr /C:"changed" "%TEMP%\clippedai_path.txt" >nul 2>&1
if not errorlevel 1 (
  call :ok "PATH-Eintraege mit \"ClippedAI\" entfernt."
) else (
  call :note "Keine ClippedAI-Eintraege im PATH."
)
del /q "%TEMP%\clippedai_path.txt" >nul 2>&1
exit /b 0

:backup_output
if not exist "%APP_DIR%\output" (
  call :note "Kein output-Ordner vorhanden."
  exit /b 0
)
if not "!BACKUP_OUTPUT!"=="1" (
  call :warn "output\ wird ohne Sicherung geloescht."
  exit /b 0
)
set "SRC=%APP_DIR%\output"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$src = $env:SRC; $dst = Join-Path $env:USERPROFILE ('ClippedAI-Ergebnisse-' + (Get-Date -Format 'yyyy-MM-dd-HHmm')); New-Item -ItemType Directory -Force -Path $dst | Out-Null; Copy-Item -Path (Join-Path $src '*') -Destination $dst -Recurse -Force -ErrorAction SilentlyContinue; Write-Output $dst; exit 0" >"%TEMP%\clippedai_backup.txt" 2>>"%LOG%"
set "BACKUP="
if exist "%TEMP%\clippedai_backup.txt" set /p BACKUP=<"%TEMP%\clippedai_backup.txt"
del /q "%TEMP%\clippedai_backup.txt" >nul 2>&1
if defined BACKUP (
  call :ok "Clips gesichert nach %BACKUP%"
) else (
  call :warn "Sicherung fehlgeschlagen - output\ wird geloescht."
)
exit /b 0

:remove_app
if not exist "%APP_DIR%" (
  call :note "Programmordner nicht vorhanden."
  exit /b 0
)
if "!IS_CHECKOUT!"=="1" (
  call :warn "Git-Checkout erkannt - es werden nur venv, Caches, Logs und .env entfernt."
  call :remove_checkout_only
  exit /b 0
)
rd /s /q "%APP_DIR%" >>"%LOG%" 2>&1
if exist "%APP_DIR%" (
  call :warn "Ordner liess sich nicht vollstaendig loeschen: %APP_DIR%"
  call :warn "Bitte Explorer schliessen, die im Ordner offen sind, und erneut versuchen."
) else (
  call :ok "Programmordner entfernt: %APP_DIR%"
)
exit /b 0

:remove_checkout_only
if exist "%APP_DIR%\.venv" (
  rd /s /q "%APP_DIR%\.venv" >>"%LOG%" 2>&1
  call :ok "venv entfernt."
)
if exist "%APP_DIR%\.env" (
  del /q "%APP_DIR%\.env" >>"%LOG%" 2>&1
  call :ok ".env mit Zugangsdaten entfernt."
)
for /d %%D in ("%APP_DIR%\clippedai\__pycache__") do rd /s /q "%%D" >>"%LOG%" 2>&1
for /d %%D in ("%APP_DIR%\tests\__pycache__") do rd /s /q "%%D" >>"%LOG%" 2>&1
if exist "%APP_DIR%\pytest.ini" call :note "pytest.ini und die Quelldateien bleiben als Git-Checkout erhalten."
call :note "Zum vollstaendigen Entfernen den Ordner %APP_DIR% manuell loeschen."
exit /b 0

:remove_repo
if not exist "%GIT_DIR%" (
  call :note "Kein Git-Klon vorhanden."
  exit /b 0
)
if /I "%GIT_DIR%"=="%APP_DIR%" (
  call :note "Git-Klon und Programmordner sind identisch - bereits behandelt."
  exit /b 0
)
rd /s /q "%GIT_DIR%" >>"%LOG%" 2>&1
if exist "%GIT_DIR%" (
  call :warn "Git-Klon liess sich nicht loeschen: %GIT_DIR%"
) else (
  call :ok "Git-Klon entfernt: %GIT_DIR%"
)
exit /b 0

:remove_assets
if not exist "%ASSETS_DIR%" (
  call :note "Keine Zwischendateien vorhanden."
  exit /b 0
)
rd /s /q "%ASSETS_DIR%" >>"%LOG%" 2>&1
if exist "%ASSETS_DIR%" (
  call :warn "Zwischendateien liessen sich nicht loeschen: %ASSETS_DIR%"
) else (
  call :ok "Zwischendateien entfernt: %ASSETS_DIR%"
)
exit /b 0

:handle_certs
if not exist "%CERT_DIR%" (
  call :note "Keine Caddy-Zertifikate vorhanden."
  exit /b 0
)
if "!PURGE_CERTS!"=="1" (
  call :purge_certs
  exit /b 0
)
if not "!INTERACTIVE!"=="1" (
  call :note "Caddy-Zertifikate bleiben erhalten: %CERT_DIR%"
  call :note "Mit /PurgeCerts werden sie ebenfalls entfernt."
  exit /b 0
)
echo   Caddy speichert die TLS-Zertifikate in %CERT_DIR%
echo   Sie koennen bleiben, falls Caddy weiter genutzt wird. Let's Encrypt
echo   begrenzt Neuausstellungen, deshalb ist Behalten meist die bessere Wahl.
call :confirm_certs
if /I "!CERTS_YES!"=="j" call :purge_certs
if /I "!CERTS_YES!"=="y" call :purge_certs
if not "!CERTS_YES!"=="j" if not "!CERTS_YES!"=="y" call :note "Zertifikate bleiben erhalten."
exit /b 0

:purge_certs
rd /s /q "%CERT_DIR%" >>"%LOG%" 2>&1
if exist "%CERT_DIR%" (
  call :warn "Zertifikate liessen sich nicht loeschen: %CERT_DIR%"
) else (
  call :ok "Caddy-Zertifikate entfernt."
)
exit /b 0

:handle_tools
if not "!WITH_TOOLS!"=="1" (
  echo   Python, Git, FFmpeg, Caddy und cloudflared bleiben installiert.
  echo   Mit uninstall-windows.bat /Tools werden sie ebenfalls entfernt.
  exit /b 0
)
echo   Entfernt werden: Python 3.11, Git, FFmpeg, Caddy, cloudflared.
echo   Diese Programme nutzen moeglicherweise auch andere Projekte.
if "!INTERACTIVE!"=="1" (
  call :confirm_tools
  if not "!TOOLS_YES!"=="j" if not "!TOOLS_YES!"=="y" (
    call :note "Programme bleiben installiert."
    exit /b 0
  )
)
call :stop_caddy
call :stop_cloudflared
call :winget_remove
exit /b 0

:winget_remove
where winget >nul 2>&1
if errorlevel 1 (
  call :warn "winget fehlt - Programme bitte in den Windows-Einstellungen entfernen."
  exit /b 0
)
call :uninstall_one "Python.Python.3.11" "Python 3.11"
call :uninstall_one "Git.Git" "Git"
call :uninstall_one "Gyan.FFmpeg" "FFmpeg"
call :uninstall_one "CaddyServer.Caddy" "Caddy"
call :uninstall_one "Cloudflare.cloudflared" "cloudflared"
exit /b 0

:uninstall_one
where winget >nul 2>&1
if errorlevel 1 exit /b 0
winget list --id %~1 -e --accept-source-agreements >nul 2>&1
if errorlevel 1 (
  call :note "%~2 ist nicht installiert."
  exit /b 0
)
winget uninstall --id %~1 -e --silent --accept-package-agreements --accept-source-agreements >>"%LOG%" 2>&1
if errorlevel 1 (
  call :warn "%~2 konnte nicht automatisch entfernt werden - bitte in den Einstellungen pruefen."
) else (
  call :ok "%~2 deinstalliert."
)
exit /b 0

:summary
echo.
echo   =======================================================================
echo    DEINSTALLATION ABGESCHLOSSEN
echo   =======================================================================
if defined BACKUP echo    Clips gesichert   : %BACKUP%
if not defined BACKUP echo    Clips            : keine Sicherung erstellt
if "!IS_CHECKOUT!"=="1" echo    Git-Checkout     : %APP_DIR% bleibt erhalten
echo    Protokoll        : %LOG%
echo.
echo    Noch manuell zu erledigen, falls nicht mehr benoetigt:
echo      - Router-Weiterleitung der Ports 80 und 443 entfernen
echo      - DNS-Record der Domain beim Hoster entfernen
echo      - Groq- und Buffer-Schluessel in den jeweiligen Konten neu erzeugen,
echo        sie standen in der geloeschten .env
echo   =======================================================================
echo.
exit /b 0

:usage
echo.
echo  uninstall-windows.bat [/S] [/Tools] [/PurgeCerts] [/NoBackup] [/Debug]
echo.
echo    /S           ohne Rueckfragen, Standardwerte werden verwendet
echo    /Tools       zusaetzlich Python, Git, FFmpeg, Caddy und cloudflared entfernen
echo    /PurgeCerts  auch die TLS-Zertifikate in %%APPDATA%%\Caddy loeschen
echo    /NoBackup    gerenderte Clips nicht sichern, direkt loeschen
echo    /Debug       jede Zeile anzeigen, hilft bei Fehlersuche
echo.
echo  Standard: Clips werden nach %%USERPROFILE%%\ClippedAI-Ergebnisse-... gesichert,
echo            Caddy-Zertifikate und fremde Programme bleiben erhalten.
echo.
echo  Protokoll: %LOG%
goto end_ok

:end_fail
echo.
echo   =======================================================================
echo    DEINSTALLATION NICHT VOLLSTAENDIG
echo   =======================================================================
echo    Einige Dateien liessen sich nicht loeschen, meist weil sie noch offen
echo    sind. Bitte die betroffenen Fenster schliessen und das Skript erneut
echo    starten. Details: %LOG%
echo   =======================================================================
echo.
exit /b 1

:end_cancel
echo.
call :note "Nichts geloescht. Protokoll: %LOG%"
goto pause_and_exit

:end_ok
echo.
call :note "Protokoll: %LOG%"
goto pause_and_exit

:pause_and_exit
if "!INTERACTIVE!"=="1" if not defined CLIPPEDAI_CHILD pause
exit /b 0
