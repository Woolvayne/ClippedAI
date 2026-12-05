@echo off
REM ---------------------------------------------------------------------------
REM  Schutz: bei Doppelklick (ohne Argumente) laeuft das Skript in einem
REM  Kindprozess. Das Fenster bleibt dadurch auch dann offen, wenn cmd wegen
REM  eines Syntaxfehlers mitten im Skript abbricht.
REM ---------------------------------------------------------------------------
if not "%~1"=="" goto setup_main
chcp 65001 >nul 2>&1
title ClippedAI Setup
cmd /c ""%~f0" /__auto"
echo.
echo   =======================================================================
echo    Das Setup wurde beendet. Dieses Fenster bleibt offen.
echo    Log-Datei: %LOCALAPPDATA%\ClippedAI\logs\install.log
echo    Bei einem Abbruch: Skript mit install-windows.bat /Debug starten.
echo   =======================================================================
echo.
pause
exit /b

:setup_main
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1
title ClippedAI Setup

REM ===========================================================================
REM  ClippedAI 2.0 - vollstaendige Windows-Installation
REM  ---------------------------------------------------------------------------
REM  Aufruf:
REM      install-windows.bat                  interaktiv (Doppelklick)
REM      install-windows.bat /S               ohne Rueckfragen
REM      install-windows.bat /S /NoCaddy      ohne Caddy
REM      install-windows.bat /S /NoTunnel     ohne Cloudflare-Tunnel
REM      install-windows.bat /Domain=clips.example.com /Mail=du@example.com
REM      install-windows.bat /Debug           jede Zeile mitschreiben (Fehlersuche)
REM
REM  Das Fenster bleibt am Ende IMMER offen. Bricht der Installer ab, steht
REM  die Ursache im Fenster und in %LOCALAPPDATA%\ClippedAI\logs\install.log
REM ===========================================================================

set "VERSION=2.0.0"
set "REPO_URL=https://github.com/Woolvayne/ClippedAI.git"
set "APP_DIR=%LOCALAPPDATA%\ClippedAI"
set "ASSETS_DIR=%LOCALAPPDATA%\ClippedAI-assets"
set "GIT_DIR=%LOCALAPPDATA%\ClippedAI-repo"
set "TOOLS_DIR=%LOCALAPPDATA%\ClippedAI\tools"
set "LOG_DIR=%LOCALAPPDATA%\ClippedAI\logs"
set "LOG=%LOG_DIR%\install.log"
set "PY_VER=3.11"
set "PORT=8000"
set "FFBIN="
set "FFMPEG_OK=0"
set "SITE_ADDRESS="
set "ACME_EMAIL="
set "WINGET=0"
set "WITH_CADDY=1"
set "WITH_TUNNEL=1"
set "INTERACTIVE=1"
set "URL_CHOICE=1"
set "VPY="

:parse_args
if "%~1"=="" goto args_done
if /I "%~1"=="/S"            set "INTERACTIVE=0"
if /I "%~1"=="/Silent"       set "INTERACTIVE=0"
if /I "%~1"=="/NoCaddy"      set "WITH_CADDY=0"
if /I "%~1"=="/NoTunnel"     set "WITH_TUNNEL=0"
if /I "%~1"=="/NoCloudflare" set "WITH_TUNNEL=0"
if /I "%~1"=="/Debug"        set "CLIPPEDAI_DEBUG=1"
if /I "%~1"=="/__auto"       set "CLIPPEDAI_CHILD=1"
if /I "%~1"=="/?"            goto usage
if /I "%~1"=="/help"         goto usage
for /f "tokens=1,* delims==" %%A in ("%~1") do (
  if /I "%%A"=="/Domain" set "SITE_ADDRESS=%%B"
  if /I "%%A"=="/Mail"   set "ACME_EMAIL=%%B"
)
shift
goto parse_args
:args_done

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" >nul 2>&1
echo.>>"%LOG%"
echo === ClippedAI Setup %VERSION% - %DATE% %TIME% ===>>"%LOG%"
if defined CLIPPEDAI_DEBUG echo on

call :banner
if defined CLIPPEDAI_DEBUG call :note "Debug-Modus aktiv: jede Zeile wird angezeigt (auch im Log)."

if "!INTERACTIVE!"=="1" (
  echo   Hinweis: Installationen laufen im Hintergrund ueber winget. Ein Neustart der
  echo   Eingabeaufforderung ist danach nicht noetig - das Skript passt PATH selbst an.
  echo.
  call :confirm_start
  if /I "!GO!"=="n" goto end_cancel
)

REM --- 1. Voraussetzungen -------------------------------------------------
call :step "1/10 Voraussetzungen"
net session >nul 2>&1
if errorlevel 1 (
  call :warn "Keine Administratorrechte - Installation im Benutzerbereich (meist ausreichend)."
) else (
  call :ok "Administratorrechte vorhanden."
)
where winget >nul 2>&1
if errorlevel 1 (
  call :warn "winget fehlt. Es werden nur Fallback-Downloads genutzt."
  call :warn "Tipp: App Installer im Microsoft Store installieren."
) else (
  set "WINGET=1"
  call :ok "winget gefunden."
)

REM --- 2. Projektdateien --------------------------------------------------
call :step "2/10 Projektdateien"
if exist "%~dp0clippedai\__main__.py" (
  set "APP_DIR=%~dp0"
  call :ok "Projektordner erkannt: !APP_DIR!"
  goto project_ready
)
call :fix_tool_paths
where git >nul 2>&1
if errorlevel 1 (
  if "!WINGET!"=="1" (
    call :note "Installiere Git ..."
    winget install --id Git.Git -e --source winget --accept-package-agreements --accept-source-agreements --silent >>"%LOG%" 2>&1
    call :fix_tool_paths
  )
)
where git >nul 2>&1
if errorlevel 1 (
  call :fail "Git fehlt. Bitte das Projekt-ZIP entpacken und install-windows.bat dort starten."
  goto end_fail
)
call :fetch_repo
if not exist "%GIT_DIR%\clippedai\__main__.py" (
  call :fail "Projektdateien konnten nicht geladen werden."
  call :fail "Bitte ZIP von github.com/Woolvayne/ClippedAI entpacken und dort starten."
  goto end_fail
)
call :copy_project

:project_ready
cd /d "%APP_DIR%"
if errorlevel 1 (
  call :fail "Wechsel in %APP_DIR% fehlgeschlagen."
  goto end_fail
)
if not exist "%APP_DIR%\clippedai\__main__.py" (
  call :fail "Ordner clippedai\ fehlt - Projektdateien unvollstaendig."
  goto end_fail
)
call :ok "Arbeitsverzeichnis: %CD%"

REM --- 3. Python ----------------------------------------------------------
call :step "3/10 Python"
call :fix_tool_paths
set "PY_CMD="
py -%PY_VER% -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY_CMD=py -%PY_VER%"
if not defined PY_CMD (
  python -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY_CMD=python"
)
if not defined PY_CMD (
  if "!WINGET!"=="1" (
    call :note "Installiere Python %PY_VER% (Benutzerbereich) ..."
    winget install --id Python.Python.%PY_VER% -e --source winget --scope user --accept-package-agreements --accept-source-agreements --silent >>"%LOG%" 2>&1
    call :fix_tool_paths
    py -%PY_VER% -c "import sys" >nul 2>&1
    if not errorlevel 1 set "PY_CMD=py -%PY_VER%"
  )
)
if not defined PY_CMD (
  call :fail "Python 3.9+ fehlt. https://www.python.org/downloads/windows/"
  call :fail "Dort 'Add python.exe to PATH' ankreuzen, danach dieses Skript erneut starten."
  goto end_fail
)
for /f "delims=" %%v in ('%PY_CMD% -c "import sys;print(sys.version.split()[0])"') do set "PY_VERSION=%%v"
call :ok "Python !PY_VERSION!  (!PY_CMD!)"

REM --- 4. FFmpeg ----------------------------------------------------------
call :step "4/10 FFmpeg + FFprobe"
call :fix_tool_paths
where ffmpeg >nul 2>&1
if errorlevel 1 (
  if "!WINGET!"=="1" (
    call :note "Installiere FFmpeg ueber winget ..."
    winget install --id Gyan.FFmpeg -e --source winget --accept-package-agreements --accept-source-agreements --silent >>"%LOG%" 2>&1
    call :fix_tool_paths
  )
)
where ffmpeg >nul 2>&1
if errorlevel 1 call :download_ffmpeg
where ffmpeg >nul 2>&1
if errorlevel 1 (
  call :warn "FFmpeg fehlt - Rendern ist nicht moeglich."
  call :warn "Manuell: winget install Gyan.FFmpeg -e"
  set "FFMPEG_OK=0"
) else (
  set "FFMPEG_OK=1"
  for /f "delims=" %%v in ('ffmpeg -hide_banner -version 2^>nul ^| findstr /B /C:"ffmpeg version"') do if not defined FFVER set "FFVER=%%v"
  call :ok "!FFVER!"
  where ffprobe >nul 2>&1
  if errorlevel 1 (
    call :warn "ffprobe fehlt - die Videolaenge wird ueber ffmpeg ermittelt."
  ) else (
    call :ok "ffprobe vorhanden."
  )
)

REM --- 5. venv + Pakete ---------------------------------------------------
call :step "5/10 Python-Umgebung und Pakete"
set "VENV=%APP_DIR%\.venv"
if not exist "%VENV%\Scripts\python.exe" (
  call :note "Erzeuge virtuelle Umgebung in %VENV% ..."
  %PY_CMD% -m venv "%VENV%" >>"%LOG%" 2>&1
)
if not exist "%VENV%\Scripts\python.exe" (
  call :fail "venv konnte nicht erzeugt werden. Log: %LOG%"
  goto end_fail
)
set "VPY=%VENV%\Scripts\python.exe"
call :install_packages
if errorlevel 1 (
  call :fail "Paketinstallation fehlgeschlagen. Log: %LOG%"
  goto end_fail
)

REM --- 6. Schriften -------------------------------------------------------
call :step "6/10 Schriften: Noto Color Emoji und Fallbacks"
if not exist "%APP_DIR%\assets" mkdir "%APP_DIR%\assets" >nul 2>&1
if not exist "%APP_DIR%\fonts" mkdir "%APP_DIR%\fonts" >nul 2>&1
if exist "%APP_DIR%\assets\NotoColorEmoji.ttf" (
  call :ok "NotoColorEmoji.ttf vorhanden."
) else (
  call :download_emoji
)
if exist "%APP_DIR%\fonts\Montserrat Extra Bold.otf" call :ok "Montserrat Extra Bold vorhanden."
if exist "%APP_DIR%\fonts\DejaVuSans-Bold.ttf" (
  call :ok "DejaVu Sans Bold vorhanden (Fallback)."
) else (
  call :download_font
)

REM --- 7. Caddy -----------------------------------------------------------
if "!WITH_CADDY!"=="1" (
  call :step "7/10 Caddy fuer HTTPS"
  call :fix_tool_paths
  where caddy >nul 2>&1
  if errorlevel 1 (
    if "!WINGET!"=="1" (
      call :note "Installiere Caddy ..."
      winget install --id CaddyServer.Caddy -e --source winget --accept-package-agreements --accept-source-agreements --silent >>"%LOG%" 2>&1
      call :fix_tool_paths
    )
  )
  where caddy >nul 2>&1
  if errorlevel 1 (
    call :warn "Caddy nicht verfuegbar - HTTPS ueber Caddy entfaellt."
    set "WITH_CADDY=0"
  ) else (
    call :ok "Caddy installiert."
  )
) else (
  call :step "7/10 Caddy uebersprungen"
)
if "!WITH_CADDY!"=="1" call :ask_url
if "!WITH_CADDY!"=="1" call :ask_domain

REM --- 8. Cloudflare Tunnel ----------------------------------------------
if "!WITH_TUNNEL!"=="1" (
  call :step "8/10 Cloudflare Tunnel gegen fehlende Domain"
  call :fix_tool_paths
  where cloudflared >nul 2>&1
  if errorlevel 1 (
    if "!WINGET!"=="1" (
      call :note "Installiere cloudflared ..."
      winget install --id Cloudflare.cloudflared -e --source winget --accept-package-agreements --accept-source-agreements --silent >>"%LOG%" 2>&1
      call :fix_tool_paths
    )
  )
  where cloudflared >nul 2>&1
  if errorlevel 1 (
    call :warn "cloudflared fehlt - ohne Domain gibt es dann keine oeffentliche URL."
  ) else (
    call :ok "cloudflared bereit."
  )
) else (
  call :step "8/10 Cloudflare Tunnel uebersprungen"
)

REM --- 9. Konfiguration ---------------------------------------------------
call :step "9/10 Konfiguration"
for %%D in (input output work assets\emoji logs) do if not exist "%APP_DIR%\%%D" mkdir "%APP_DIR%\%%D" >nul 2>&1
call :prepare_env
call :ask_secrets
call :prepare_brand
call :ok "Konfiguration fertig."

REM --- 10. Selbsttest -----------------------------------------------------
call :step "10/10 Selbsttest"
call :run_selftest
call :write_starters

echo.
echo   =======================================================================
echo    INSTALLATION ABGESCHLOSSEN   (ClippedAI %VERSION%)
echo   =======================================================================
echo    Projektordner  : %APP_DIR%
echo    Python-Umgebung: %VENV%
if defined SITE_ADDRESS (
  if not "!SITE_ADDRESS!"==":8080" echo    Oeffentliche URL: https://!SITE_ADDRESS!
) else (
  echo    Oeffentliche URL: Cloudflare-Tunnel - die Adresse steht nach dem Start im Fenster
)
echo    Lokal          : http://localhost:%PORT%
echo    Log            : %LOG%
echo.
echo    Start: "ClippedAI starten.bat" doppelklicken
echo   =======================================================================
echo.

if "!INTERACTIVE!"=="1" (
  call :confirm_run
  if /I "!STARTNOW!"=="j" goto start_server
)
goto end_ok


REM ===========================================================================
REM  Unterroutinen (bewusst ohne PowerShell-Zeilen in if-Bloecken:
REM  cmd zaehlt Klammern auch innerhalb von Anfuehrungszeichen und bricht
REM  sonst mit "was unexpected at this time" ab)
REM ===========================================================================
:banner
echo.
echo   =======================================================================
echo    ClippedAI %VERSION% - Windows Setup
echo    Python + FFmpeg + Caddy HTTPS + Cloudflare-Tunnel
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
exit /b 0

REM PATH ergaenzen statt die Registry auszulesen (dort stehen Zeichen wie & und Klammern)
:fix_tool_paths
if exist "%LOCALAPPDATA%\Programs\Python\Python311" set "PATH=%LOCALAPPDATA%\Programs\Python\Python311;%PATH%"
if exist "%LOCALAPPDATA%\Programs\Python\Python311\Scripts" set "PATH=%LOCALAPPDATA%\Programs\Python\Python311\Scripts;%PATH%"
if exist "%LOCALAPPDATA%\Programs\Python\Python310\Scripts" set "PATH=%LOCALAPPDATA%\Programs\Python\Python310\Scripts;%PATH%"
if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links" set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
if exist "%PROGRAMFILES%\Caddy" set "PATH=%PROGRAMFILES%\Caddy;%PATH%"
if exist "%PROGRAMFILES%\ffmpeg\bin" set "PATH=%PROGRAMFILES%\ffmpeg\bin;%PATH%"
if exist "%PROGRAMFILES%\Git\cmd" set "PATH=%PROGRAMFILES%\Git\cmd;%PATH%"
if defined FFBIN set "PATH=%FFBIN%;%PATH%"
exit /b 0

:fetch_repo
where git >nul 2>&1
if errorlevel 1 exit /b 1
if exist "%GIT_DIR%\.git" (
  call :note "Aktualisiere vorhandenen Klon ..."
  git -C "%GIT_DIR%" pull --ff-only >>"%LOG%" 2>&1
) else (
  call :note "Lade Projekt von GitHub ..."
  git clone "%REPO_URL%" "%GIT_DIR%" >>"%LOG%" 2>&1
)
exit /b 0

:copy_project
call :note "Kopiere Projektdateien nach %APP_DIR% ..."
if not exist "%APP_DIR%" mkdir "%APP_DIR%" >nul 2>&1
robocopy "%GIT_DIR%" "%APP_DIR%" /E /XD .git venv .venv output work assets\emoji input /XF *.pyc /NFL /NDL /NJH /NJS /NP >>"%LOG%" 2>&1
if not exist "%APP_DIR%\clippedai\__main__.py" exit /b 1
call :ok "Projektdateien bereitgestellt."
exit /b 0

:install_packages
call :note "pip aktualisieren ..."
"%VPY%" -m pip install --upgrade pip setuptools wheel >>"%LOG%" 2>&1
call :note "Installiere requirements-core.txt (CPU-only, kein Torch) ..."
"%VPY%" -m pip install -r "%APP_DIR%\requirements-core.txt" >>"%LOG%" 2>&1
if errorlevel 1 exit /b 1
"%VPY%" -c "import fastapi, PIL, yaml, uvicorn, requests" >>"%LOG%" 2>&1
if errorlevel 1 (
  call :warn "Import-Check fehlgeschlagen - bitte Log pruefen."
  exit /b 0
)
call :ok "Pakete installiert: fastapi, Pillow, PyYAML, uvicorn, requests."
exit /b 0

:download_ffmpeg
call :note "winget ohne Erfolg - lade FFmpeg direkt von gyan.dev ..."
if not exist "%TOOLS_DIR%" mkdir "%TOOLS_DIR%" >nul 2>&1
set "DL_URL=https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing $env:DL_URL -OutFile (Join-Path $env:TOOLS_DIR 'ffmpeg.zip'); Expand-Archive -Force (Join-Path $env:TOOLS_DIR 'ffmpeg.zip') (Join-Path $env:TOOLS_DIR 'ffmpeg'); exit 0" >>"%LOG%" 2>&1
if exist "%TOOLS_DIR%\ffmpeg" (
  for /d %%D in ("%TOOLS_DIR%\ffmpeg\*") do if exist "%%D\bin\ffmpeg.exe" set "FFBIN=%%D\bin"
)
if not defined FFBIN (
  call :warn "Direkter FFmpeg-Download fehlgeschlagen - kein Internetzugang?"
  exit /b 0
)
set "PATH=%FFBIN%;%PATH%"
call :ok "FFmpeg entpackt nach %FFBIN%"
exit /b 0

:download_emoji
call :note "Lade NotoColorEmoji.ttf, rund 11 MB ..."
set "DL_URL=https://github.com/googlefonts/noto-emoji/raw/main/fonts/NotoColorEmoji.ttf"
set "DL_DST=%APP_DIR%\assets\NotoColorEmoji.ttf"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing $env:DL_URL -OutFile $env:DL_DST; exit 0" >>"%LOG%" 2>&1
if exist "%DL_DST%" (
  call :ok "Emoji-Schrift installiert."
  exit /b 0
)
call :warn "Emoji-Download fehlgeschlagen - Emojis werden ausgelassen."
exit /b 0

:download_font
call :note "Lade DejaVuSans-Bold.ttf als Fallback-Schrift ..."
set "DL_URL=https://github.com/dejavu-fonts/dejavu-fonts/raw/master/resources/fonts/ttf/DejaVuSans-Bold.ttf"
set "DL_DST=%APP_DIR%\fonts\DejaVuSans-Bold.ttf"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing $env:DL_URL -OutFile $env:DL_DST; exit 0" >>"%LOG%" 2>&1
if exist "%DL_DST" call :ok "DejaVu Sans Bold installiert."
exit /b 0

:ask_url
if not "!INTERACTIVE!"=="1" exit /b 0
echo.
echo   Oeffentliche URL:
echo     1 = eigene Domain mit HTTPS ueber Caddy, empfohlen
echo     2 = nur lokal, Port 8080, ohne HTTPS
echo     3 = Cloudflare-Tunnel ohne eigene Domain
set /p "URL_CHOICE=  Auswahl [1]: "
if "!URL_CHOICE!"=="" set "URL_CHOICE=1"
if "!URL_CHOICE!"=="2" set "SITE_ADDRESS=:8080"
if "!URL_CHOICE!"=="3" set "WITH_CADDY=0"
if "!URL_CHOICE!"=="3" set "WITH_TUNNEL=1"
exit /b 0

:ask_domain
if "!URL_CHOICE!"=="2" exit /b 0
if "!URL_CHOICE!"=="3" exit /b 0
if "!INTERACTIVE!"=="1" (
  echo   Die Domain muss per A/AAAA-Record auf diesen Rechner zeigen und
  echo   die Ports 80 und 443 muessen im Router auf diesen PC weitergeleitet sein.
  if not defined SITE_ADDRESS set /p "SITE_ADDRESS=  Domain, z.B. clips.meine-domain.de: "
  if not defined ACME_EMAIL set /p "ACME_EMAIL=  E-Mail fuer Let's Encrypt: "
)
if not defined SITE_ADDRESS (
  call :warn "Keine Domain angegeben - Caddy wird nicht gestartet."
  set "WITH_CADDY=0"
  exit /b 0
)
call :ok "HTTPS-Ziel: https://!SITE_ADDRESS!"
exit /b 0

:prepare_env
if exist "%APP_DIR%\.env" (
  call :ok ".env vorhanden."
) else (
  if exist "%APP_DIR%\.env.example" (
    copy /Y "%APP_DIR%\.env.example" "%APP_DIR%\.env" >nul
    call :ok ".env aus .env.example erzeugt."
  ) else (
    type nul >>"%APP_DIR%\.env"
    call :warn ".env.example fehlt - leere .env erzeugt."
  )
)
call :env_missing "SITE_ADDRESS" ":80"
call :env_missing "ACME_EMAIL" ""
call :env_missing "GROQ_API_KEY" ""
call :env_missing "BUFFER_ACCESS_TOKEN" ""
call :env_missing "BUFFER_CHANNEL_IDS" "tiktok=,instagram=,youtube_shorts="
if defined SITE_ADDRESS call :env_set "SITE_ADDRESS" "!SITE_ADDRESS!"
if defined SITE_ADDRESS if not "!SITE_ADDRESS!"==":8080" call :env_set "PUBLIC_BASE_URL" "https://!SITE_ADDRESS!"
if defined ACME_EMAIL call :env_set "ACME_EMAIL" "!ACME_EMAIL!"
exit /b 0

:ask_secrets
if not "!INTERACTIVE!"=="1" exit /b 0
echo.
echo   Zugangsdaten, ENTER bedeutet: spaeter in .env eintragen.
set /p "GROQ_KEY=  GROQ_API_KEY von console.groq.com/keys: "
if defined GROQ_KEY call :env_set "GROQ_API_KEY" "!GROQ_KEY!"
set /p "BUFFER_KEY=  BUFFER_ACCESS_TOKEN aus den Buffer-Einstellungen: "
if defined BUFFER_KEY call :env_set "BUFFER_ACCESS_TOKEN" "!BUFFER_KEY!"
exit /b 0

:prepare_brand
findstr /C:"[DEIN KANALNAME]" "%APP_DIR%\config.yaml" >nul 2>&1
if errorlevel 1 (
  call :ok "BRAND_NAME ist bereits gesetzt."
  exit /b 0
)
set "BRAND="
if "!INTERACTIVE!"=="1" set /p "BRAND=  BRAND_NAME, der Kanalname fuer das Wasserzeichen: "
if not defined BRAND set "BRAND=Mein Kanal"
call :set_brand "!BRAND!"
exit /b 0

:run_selftest
if not "!FFMPEG_OK!"=="1" (
  call :warn "Selbsttest uebersprungen, FFmpeg fehlt."
  exit /b 0
)
call :note "Rendere einen 10-Sekunden-Testclip, das dauert ein bis zwei Minuten ..."
"%VPY%" -m clippedai --brand-name "Setup Test" selftest --out-root "%APP_DIR%\output\selftest" >>"%LOG%" 2>&1
if errorlevel 1 (
  call :warn "Selbsttest fehlgeschlagen - Details im Log."
  exit /b 0
)
call :ok "Selbsttest OK: output\selftest\selftest-clip\selftest_clip.mp4 in 1080x1920"
exit /b 0

:write_starters
if not exist "%APP_DIR%\tools\make_windows_starters.py" (
  call :warn "Hilfsskripte fehlen, tools\make_windows_starters.py nicht gefunden."
  exit /b 0
)
"%VPY%" "%APP_DIR%\tools\make_windows_starters.py" "%APP_DIR%" %PORT% >>"%LOG%" 2>&1
if errorlevel 1 (
  call :warn "Hilfsskripte konnten nicht geschrieben werden."
  exit /b 0
)
call :ok "Start- und Hilfsskripte erstellt: Starten, Clip aus Link, Clip aus Datei, Tests, Befehle."
exit /b 0

:confirm_start
set "GO="
set /p "GO=  Weiter mit der Installation? [J/n]: "
exit /b 0

:confirm_run
set "STARTNOW="
set /p "STARTNOW=  Server jetzt starten? [j/N]: "
exit /b 0

REM --- .env schreiben: Werte kommen ueber Umgebungsvariablen, nie ueber Kommandozeile ---
:env_set
set "CLIPPEDAI_K=%~1"
set "CLIPPEDAI_V=%~2"
if "%CLIPPEDAI_K%"=="" exit /b 0
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = Join-Path $env:APP_DIR '.env'; $k = $env:CLIPPEDAI_K; $v = $env:CLIPPEDAI_V; $lines = @(); if (Test-Path -LiteralPath $p) { $lines = @(Get-Content -Encoding UTF8 -LiteralPath $p) }; $found = $false; $out = New-Object System.Collections.Generic.List[string]; foreach ($l in $lines) { if ($l -match ('^' + [regex]::Escape($k) + '=')) { $out.Add($k + '=' + $v); $found = $true } else { $out.Add($l) } }; if (-not $found) { $out.Add($k + '=' + $v) }; Set-Content -Encoding UTF8 -LiteralPath $p -Value $out; exit 0" >>"%LOG%" 2>&1
echo [ENV ] %CLIPPEDAI_K% gesetzt, Wert nicht protokolliert>>"%LOG%"
set "CLIPPEDAI_K="
set "CLIPPEDAI_V="
exit /b 0

:env_missing
findstr /B /C:"%~1=" "%APP_DIR%\.env" >nul 2>&1
if errorlevel 1 call :env_set "%~1" "%~2"
exit /b 0

REM --- BRAND_NAME in config.yaml ersetzen, ohne Anfuehrungszeichen im Kommando ---
:set_brand
set "CLIPPEDAI_B=%~1"
if "%CLIPPEDAI_B%"=="" exit /b 0
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = Join-Path $env:APP_DIR 'config.yaml'; $q = [char]34; $c = Get-Content -Raw -Encoding UTF8 -LiteralPath $p; $c = $c.Replace('BRAND_NAME: ' + $q + '[DEIN KANALNAME]' + $q, 'BRAND_NAME: ' + $q + $env:CLIPPEDAI_B + $q); Set-Content -Encoding UTF8 -LiteralPath $p -Value $c; exit 0" >>"%LOG%" 2>&1
findstr /C:"[DEIN KANALNAME]" "%APP_DIR%\config.yaml" >nul 2>&1
if errorlevel 1 (
  call :ok "BRAND_NAME gesetzt: %CLIPPEDAI_B%"
) else (
  call :warn "BRAND_NAME bitte manuell in config.yaml eintragen."
)
set "CLIPPEDAI_B="
exit /b 0

:start_server
cd /d "%APP_DIR%"
set "PYTHONUTF8=1"
if defined FFBIN set "PATH=%FFBIN%;%PATH%"
if "!WITH_TUNNEL!"=="1" call :spawn_tunnel
if "!WITH_CADDY!"=="1" call :spawn_caddy
start "" "http://localhost:%PORT%"
"%VPY%" -m clippedai serve --port %PORT% --tunnel none
goto end_ok

:spawn_tunnel
where cloudflared >nul 2>&1
if errorlevel 1 exit /b 0
start "Cloudflare Tunnel" cmd /c "cloudflared tunnel --url http://127.0.0.1:%PORT% --no-autoupdate"
exit /b 0

:spawn_caddy
where caddy >nul 2>&1
if errorlevel 1 exit /b 0
start "Caddy HTTPS" cmd /c "caddy run --config Caddyfile --adapter caddyfile"
exit /b 0

:usage
echo.
echo  install-windows.bat [/S] [/NoCaddy] [/NoTunnel] [/Debug]
echo                    [/Domain=clips.example.com] [/Mail=du@example.com]
echo.
echo    /S          ohne Rueckfragen
echo    /NoCaddy    Caddy und HTTPS nicht einrichten
echo    /NoTunnel   Cloudflare Tunnel nicht einrichten
echo    /Debug      jede Zeile anzeigen, hilft bei Fehlersuche
echo    /Domain=    Domain fuer Caddy
echo    /Mail=      Let's-Encrypt-E-Mail
echo.
echo  Log: %LOG%
goto end_ok

:end_cancel
echo.
call :note "Abgebrochen, es wurde nichts weiter veraendert."
goto pause_and_exit

:end_ok
echo.
call :note "Fertig. Log: %LOG%"
goto pause_and_exit

:end_fail
echo.
echo   =======================================================================
echo    INSTALLATION ABGEBROCHEN
echo   =======================================================================
echo    Ursache steht oben im Fenster und in:
echo      %LOG%
echo.
echo    Fuer die genaue Fehlerstelle: install-windows.bat /Debug starten
echo   =======================================================================
echo.
exit /b 1

:pause_and_exit
if "!INTERACTIVE!"=="1" if not defined CLIPPEDAI_CHILD pause
exit /b 0
