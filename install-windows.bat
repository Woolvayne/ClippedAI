@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1
title ClippedAI - Windows Setup (Python + FFmpeg + Caddy HTTPS)

REM ===========================================================================
REM  ClippedAI 2.0 - vollstaendige Windows-Installation
REM  ---------------------------------------------------------------------------
REM  Das Skript installiert bzw. richtet ein:
REM    1. Voraussetzungen (Windows 10/11, Adminrechte, winget)
REM    2. Git + Projektdateien (klonen oder vorhandenen Ordner nutzen)
REM    3. Python 3.11
REM    4. FFmpeg + FFprobe (winget, sonst ZIP-Fallback von gyan.dev)
REM    5. virtuelle Umgebung + Python-Pakete (requirements-core.txt, KEIN Torch)
REM    6. Noto Color Emoji + DejaVu-Schrift (Emoji-/Caption-Rendering)
REM    7. Caddy 2  --^>  oeffentliche HTTPS-URL mit Let's Encrypt
REM    8. Cloudflare Tunnel als HTTPS-Variante ohne eigene Domain
REM    9. Konfiguration (.env, config.yaml/BRAND_NAME, Ordner)
REM   10. Selbsttest (10-Sekunden-Clip 1080x1920) + Start-/Hilfsskripte
REM
REM  Aufruf:
REM      install-windows.bat                  interaktiv
REM      install-windows.bat /S               ohne Rueckfragen
REM      install-windows.bat /S /Domain=clips.example.com /Mail=du@example.com
REM      install-windows.bat /S /NoCaddy      ohne Caddy
REM      install-windows.bat /S /NoTunnel     ohne Cloudflare-Tunnel
REM ===========================================================================

set "VERSION=2.0.0"
set "REPO_URL=https://github.com/Woolvayne/ClippedAI.git"
set "APP_DIR=%LOCALAPPDATA%\ClippedAI"
set "ASSETS_DIR=%LOCALAPPDATA%\ClippedAI-assets"
set "GIT_DIR=%LOCALAPPDATA%\ClippedAI-repo"
set "TOOLS_DIR=%LOCALAPPDATA%\ClippedAI\tools"
set "LOG_DIR=%LOCALAPPDATA%\ClippedAI\logs"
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

:parse_args
if "%~1"=="" goto args_done
if /I "%~1"=="/S"            set "INTERACTIVE=0"
if /I "%~1"=="/Silent"       set "INTERACTIVE=0"
if /I "%~1"=="/NoCaddy"      set "WITH_CADDY=0"
if /I "%~1"=="/NoTunnel"     set "WITH_TUNNEL=0"
if /I "%~1"=="/NoCloudflare" set "WITH_TUNNEL=0"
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
set "LOG=%LOG_DIR%\install.log"
echo.>>"%LOG%"
echo === ClippedAI Setup %VERSION% - %DATE% %TIME% ===>>"%LOG%"

call :banner

if "!INTERACTIVE!"=="1" (
  echo   Hinweis: Installationen laufen im Hintergrund (winget). Ein Neustart der
  echo   Eingabeaufforderung ist danach nicht noetig - das Skript passt PATH selbst an.
  echo.
  set /p "GO=  Weiter mit der Installation? [J/n]: "
  if /I "!GO!"=="n" goto end_cancel
)

REM --- 1. Voraussetzungen -------------------------------------------------
call :step "1/10 Voraussetzungen"
ver | findstr /I "10\. 11\." >nul
if errorlevel 1 call :warn "Windows 10/11 empfohlen."
net session >nul 2>&1
if errorlevel 1 (
  call :warn "Keine Administratorrechte - Installation im Benutzerbereich (meist ausreichend)."
) else (
  call :ok "Administratorrechte vorhanden."
)
where winget >nul 2>&1
if errorlevel 1 (
  call :warn "winget fehlt. Es werden nur Fallback-Downloads genutzt."
  call :warn "Tipp: 'App Installer' im Microsoft Store installieren."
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
call :refresh_path
where git >nul 2>&1
if errorlevel 1 (
  if "!WINGET!"=="1" (
    call :info "Installiere Git ..."
    winget install --id Git.Git -e --source winget --accept-package-agreements --accept-source-agreements --silent >>"%LOG%" 2>&1
    call :refresh_path
  )
)
where git >nul 2>&1
if errorlevel 1 (
  call :fail "Git fehlt. Bitte Projekt-ZIP entpacken und install-windows.bat dort starten."
  goto end_fail
)
if exist "%GIT_DIR%\.git" (
  call :info "Aktualisiere %GIT_DIR% ..."
  git -C "%GIT_DIR%" pull --ff-only >>"%LOG%" 2>&1
) else (
  call :info "Klonen nach %GIT_DIR% ..."
  git clone "%REPO_URL%" "%GIT_DIR%" >>"%LOG%" 2>&1
)
if not exist "%GIT_DIR%\clippedai\__main__.py" (
  call :fail "Klonen von %REPO_URL% fehlgeschlagen - bitte ZIP entpacken."
  goto end_fail
)
call :info "Kopiere Projektdateien nach %APP_DIR% ..."
if not exist "%APP_DIR%" mkdir "%APP_DIR%" >nul 2>&1
robocopy "%GIT_DIR%" "%APP_DIR%" /E /XD .git venv .venv output work assets\emoji input /XF *.pyc /NFL /NDL /NJH /NJS /NP >>"%LOG%" 2>&1
if errorlevel 8 (
  call :fail "Kopieren fehlgeschlagen (Robocopy)."
  goto end_fail
)
:project_ready
cd /d "%APP_DIR%"
if errorlevel 1 (
  call :fail "Wechsel in %APP_DIR% fehlgeschlagen."
  goto end_fail
)
if not exist "%APP_DIR%\clippedai\__main__.py" (
  call :fail "clippedai\ fehlt im Projektordner."
  goto end_fail
)
call :ok "Arbeitsverzeichnis: %CD%"

REM --- 3. Python ----------------------------------------------------------
call :step "3/10 Python"
call :refresh_path
set "PY_CMD="
py -%PY_VER% -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY_CMD=py -%PY_VER%"
if not defined PY_CMD (
  python -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY_CMD=python"
)
if not defined PY_CMD (
  if "!WINGET!"=="1" (
    call :info "Installiere Python %PY_VER% (Benutzerbereich) ..."
    winget install --id Python.Python.%PY_VER% -e --source winget --scope user --accept-package-agreements --accept-source-agreements --silent >>"%LOG%" 2>&1
    call :refresh_path
    py -%PY_VER% -c "import sys" >nul 2>&1
    if not errorlevel 1 set "PY_CMD=py -%PY_VER%"
  )
)
if not defined PY_CMD (
  call :fail "Python 3.9+ fehlt. https://www.python.org/downloads/windows/ - 'Add python.exe to PATH' aktivieren."
  goto end_fail
)
for /f "delims=" %%v in ('%PY_CMD% -c "import sys;print(sys.version.split()[0])"') do set "PY_VERSION=%%v"
call :ok "Python !PY_VERSION!  (!PY_CMD!)"

REM --- 4. FFmpeg ----------------------------------------------------------
call :step "4/10 FFmpeg + FFprobe"
call :refresh_path
where ffmpeg >nul 2>&1
if errorlevel 1 (
  if "!WINGET!"=="1" (
    call :info "Installiere FFmpeg (Gyan.FFmpeg) ..."
    winget install --id Gyan.FFmpeg -e --source winget --accept-package-agreements --accept-source-agreements --silent >>"%LOG%" 2>&1
    call :refresh_path
  )
)
where ffmpeg >nul 2>&1
if errorlevel 1 (
  call :info "winget ohne Erfolg - lade FFmpeg-ZIP von gyan.dev ..."
  if not exist "%TOOLS_DIR%" mkdir "%TOOLS_DIR%" >nul 2>&1
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; try { [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile '%TOOLS_DIR%\ffmpeg.zip'; Expand-Archive -Force '%TOOLS_DIR%\ffmpeg.zip' '%TOOLS_DIR%\ffmpeg'; $d=(Get-ChildItem '%TOOLS_DIR%\ffmpeg' -Directory | Select-Object -First 1).FullName; Set-Content -Encoding ASCII '%TOOLS_DIR%\ffbin.txt' ($d + '\bin') } catch { Set-Content -Encoding ASCII '%TOOLS_DIR%\ffbin.txt' 'ERR' }" >>"%LOG%" 2>&1
  if exist "%TOOLS_DIR%\ffbin.txt" set /p FFBIN=<"%TOOLS_DIR%\ffbin.txt"
  if defined FFBIN if exist "!FFBIN!\ffmpeg.exe" (
    set "PATH=!FFBIN!;!PATH!"
    call :add_to_user_path "!FFBIN!"
    call :ok "FFmpeg nach %TOOLS_DIR% entpackt."
  ) else (
    set "FFBIN="
  )
)
where ffmpeg >nul 2>&1
if errorlevel 1 (
  call :warn "FFmpeg fehlt - Rendern nicht moeglich. Manuell: winget install Gyan.FFmpeg -e"
  set "FFMPEG_OK=0"
) else (
  set "FFMPEG_OK=1"
  for /f "delims=" %%v in ('ffmpeg -hide_banner -version 2^>nul ^| findstr /B "ffmpeg version"') do set "FFVER=%%v"
  call :ok "!FFVER!"
  where ffprobe >nul 2>&1
  if errorlevel 1 (
    call :warn "ffprobe fehlt (Probing nutzt dann ffmpeg)."
  ) else (
    call :ok "ffprobe vorhanden."
  )
)

REM --- 5. venv + Pakete ---------------------------------------------------
call :step "5/10 Python-Umgebung und Pakete"
set "VENV=%APP_DIR%\.venv"
if not exist "%VENV%\Scripts\python.exe" (
  call :info "Erzeuge venv: %VENV%"
  %PY_CMD% -m venv "%VENV%" >>"%LOG%" 2>&1
)
if not exist "%VENV%\Scripts\python.exe" (
  call :fail "venv konnte nicht erzeugt werden."
  goto end_fail
)
set "VPY=%VENV%\Scripts\python.exe"
call :info "pip aktualisieren ..."
"%VPY%" -m pip install --upgrade pip setuptools wheel >>"%LOG%" 2>&1
call :info "Installiere requirements-core.txt (CPU-only, kein Torch) ..."
"%VPY%" -m pip install -r "%APP_DIR%\requirements-core.txt" >>"%LOG%" 2>&1
if errorlevel 1 (
  call :fail "Paketinstallation fehlgeschlagen - Log: %LOG%"
  goto end_fail
)
"%VPY%" -c "import fastapi, PIL, yaml, uvicorn, requests" >>"%LOG%" 2>&1
if errorlevel 1 (
  call :warn "Import-Check fehlgeschlagen - siehe Log."
) else (
  call :ok "Pakete installiert (fastapi, Pillow, PyYAML, uvicorn, requests)."
)

REM --- 6. Schriften -------------------------------------------------------
call :step "6/10 Schriften (Noto Color Emoji, Fallbacks)"
if not exist "%APP_DIR%\assets" mkdir "%APP_DIR%\assets" >nul 2>&1
if not exist "%APP_DIR%\fonts" mkdir "%APP_DIR%\fonts" >nul 2>&1
if exist "%APP_DIR%\assets\NotoColorEmoji.ttf" (
  call :ok "NotoColorEmoji.ttf vorhanden."
) else (
  call :info "Lade NotoColorEmoji.ttf (~11 MB) ..."
  if not exist "%ASSETS_DIR%" mkdir "%ASSETS_DIR%" >nul 2>&1
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; try { [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing 'https://github.com/googlefonts/noto-emoji/raw/main/fonts/NotoColorEmoji.ttf' -OutFile '%APP_DIR%\assets\NotoColorEmoji.ttf'; if ((Get-Item '%APP_DIR%\assets\NotoColorEmoji.ttf').Length -gt 1000000) { 'OK' } else { 'SMALL' } } catch { 'FAIL' }" >"%ASSETS_DIR%\emoji.txt" 2>&1
  findstr /C:"OK" "%ASSETS_DIR%\emoji.txt" >nul 2>&1
  if errorlevel 1 (
    call :warn "Emoji-Download fehlgeschlagen - Emojis werden ausgelassen."
  ) else (
    call :ok "Emoji-Font installiert."
  )
)
if not exist "%APP_DIR%\fonts\DejaVuSans-Bold.ttf" (
  call :info "Lade DejaVuSans-Bold.ttf als Fallback-Schrift ..."
  powershell -NoProfile -ExecutionPolicy Bypass -Command "try { [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing 'https://github.com/dejavu-fonts/dejavu-fonts/raw/master/resources/fonts/ttf/DejaVuSans-Bold.ttf' -OutFile '%APP_DIR%\fonts\DejaVuSans-Bold.ttf' } catch { exit 0 }" >>"%LOG%" 2>&1
)
if exist "%APP_DIR%\fonts\Montserrat Extra Bold.otf" call :ok "Montserrat Extra Bold vorhanden (Caption-Font)."
if exist "%APP_DIR%\fonts\DejaVuSans-Bold.ttf" call :ok "DejaVu Sans Bold vorhanden (Fallback)."

REM --- 7. Caddy -----------------------------------------------------------
if "!WITH_CADDY!"=="1" (
  call :step "7/10 Caddy (HTTPS)"
  call :refresh_path
  where caddy >nul 2>&1
  if errorlevel 1 (
    if "!WINGET!"=="1" (
      call :info "Installiere Caddy ..."
      winget install --id CaddyServer.Caddy -e --source winget --accept-package-agreements --accept-source-agreements --silent >>"%LOG%" 2>&1
      call :refresh_path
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
  call :step "7/10 Caddy uebersprungen (/NoCaddy)"
)

if "!WITH_CADDY!"=="1" (
  if "!INTERACTIVE!"=="1" (
    echo.
    echo   Oeffentliche URL:
    echo     1^) eigene Domain + HTTPS ueber Caddy  ^(empfohlen^)
    echo     2^) nur lokal, Port 8080 ohne HTTPS
    echo     3^) Cloudflare-Tunnel ohne eigene Domain
    set /p "URL_CHOICE=  Auswahl [1]: "
    if "!URL_CHOICE!"=="" set "URL_CHOICE=1"
  )
  if "!URL_CHOICE!"=="1" (
    if "!INTERACTIVE!"=="1" (
      echo   Die Domain muss per A/AAAA-Record auf diesen Rechner zeigen,
      echo   Ports 80 und 443 muessen in der Firewall/Router-Weiterleitung offen sein.
      if not defined SITE_ADDRESS set /p "SITE_ADDRESS=  Domain (z.B. clips.meine-domain.de): "
      if not defined ACME_EMAIL set /p "ACME_EMAIL=  E-Mail fuer Let's Encrypt: "
    )
    if not defined SITE_ADDRESS (
      call :warn "Keine Domain angegeben - Caddy wird nicht gestartet."
      set "WITH_CADDY=0"
    ) else (
      call :ok "HTTPS-Ziel: https://!SITE_ADDRESS!"
    )
  ) else if "!URL_CHOICE!"=="2" (
    set "SITE_ADDRESS=:8080"
    call :ok "Lokal ohne HTTPS (Port 8080)."
  ) else (
    set "WITH_CADDY=0"
    set "WITH_TUNNEL=1"
    call :info "Cloudflare-Tunnel gewaehlt - kein Caddy."
  )
)

REM --- 8. Cloudflare Tunnel ----------------------------------------------
if "!WITH_TUNNEL!"=="1" (
  call :step "8/10 Cloudflare Tunnel (cloudflared)"
  call :refresh_path
  where cloudflared >nul 2>&1
  if errorlevel 1 (
    if "!WINGET!"=="1" (
      call :info "Installiere cloudflared ..."
      winget install --id Cloudflare.cloudflared -e --source winget --accept-package-agreements --accept-source-agreements --silent >>"%LOG%" 2>&1
      call :refresh_path
    )
  )
  where cloudflared >nul 2>&1
  if errorlevel 1 (
    call :warn "cloudflared fehlt - Tunnel nicht verfuegbar."
  ) else (
    call :ok "cloudflared bereit (HTTPS-URL ohne Domain)."
  )
) else (
  call :step "8/10 Cloudflare Tunnel uebersprungen"
)

REM --- 9. Konfiguration ---------------------------------------------------
call :step "9/10 Konfiguration"
for %%D in (input output work assets\emoji logs) do if not exist "%APP_DIR%\%%D" mkdir "%APP_DIR%\%%D" >nul 2>&1

if not exist "%APP_DIR%\.env" (
  call :info "Erzeuge .env aus .env.example ..."
  if exist "%APP_DIR%\.env.example" (
    copy /Y "%APP_DIR%\.env.example" "%APP_DIR%\.env" >nul
  ) else (
    type nul > "%APP_DIR%\.env"
    call :warn ".env.example fehlt - leere .env erzeugt."
  )
)
call :set_env_if_missing "SITE_ADDRESS" ":80"
call :set_env_if_missing "ACME_EMAIL" ""
call :set_env_if_missing "GROQ_API_KEY" ""
call :set_env_if_missing "BUFFER_ACCESS_TOKEN" ""
call :set_env_if_missing "BUFFER_CHANNEL_IDS" "tiktok=,instagram=,youtube_shorts="

if defined SITE_ADDRESS (
  call :set_env "SITE_ADDRESS" "!SITE_ADDRESS!"
  if not "!SITE_ADDRESS!"==":8080" call :set_env "PUBLIC_BASE_URL" "https://!SITE_ADDRESS!"
)
if defined ACME_EMAIL call :set_env "ACME_EMAIL" "!ACME_EMAIL!"

if "!INTERACTIVE!"=="1" (
  echo.
  echo   Zugangsdaten (ENTER = spaeter in .env eintragen):
  set /p "GROQ_KEY=  GROQ_API_KEY: "
  if defined GROQ_KEY call :set_env "GROQ_API_KEY" "!GROQ_KEY!"
  set /p "BUFFER_KEY=  BUFFER_ACCESS_TOKEN: "
  if defined BUFFER_KEY call :set_env "BUFFER_ACCESS_TOKEN" "!BUFFER_KEY!"
)

set "NEED_BRAND=0"
findstr /C:"[DEIN KANALNAME]" "%APP_DIR%\config.yaml" >nul 2>&1
if not errorlevel 1 (
  set "BRAND="
  if "!INTERACTIVE!"=="1" set /p "BRAND=  BRAND_NAME (Kanalname fuer das Wasserzeichen): "
  if not defined BRAND set "BRAND=Mein Kanal"
  call :set_brand "!BRAND!"
) else (
  call :ok "BRAND_NAME ist bereits gesetzt."
)
call :ok "Konfiguration fertig (.env, config.yaml)."

REM --- 10. Selbsttest -----------------------------------------------------
call :step "10/10 Selbsttest"
if "!FFMPEG_OK!"=="1" (
  call :info "Rendere 10-Sekunden-Testclip (1-2 Minuten) ..."
  "%VPY%" -m clippedai --brand-name "Setup Test" selftest --out-root "%APP_DIR%\output\selftest" >>"%LOG%" 2>&1
  if errorlevel 1 (
    call :warn "Selbsttest fehlgeschlagen - Details im Log."
  ) else (
    call :ok "Selbsttest OK: output\selftest\selftest-clip\selftest_clip.mp4 (1080x1920)"
  )
) else (
  call :warn "Selbsttest uebersprungen (kein FFmpeg)."
)
call :write_starters

echo.
echo   =======================================================================
echo    INSTALLATION ABGESCHLOSSEN   (ClippedAI %VERSION%)
echo   =======================================================================
echo    Projektordner  : %APP_DIR%
echo    Python-Umgebung: %VENV%
if defined SITE_ADDRESS (
  if not "!SITE_ADDRESS!"==":8080" echo    Oeffentliche URL: https://!SITE_ADDRESS!  ^(Caddy + Let's Encrypt^)
) else (
  echo    Oeffentliche URL: Cloudflare-Tunnel ^(wird beim Start angezeigt^)
)
echo    Lokal          : http://localhost:%PORT%
echo    Log            : %LOG%
echo.
echo    Start: "ClippedAI starten.bat" doppelklicken
echo   =======================================================================
echo.

if "!INTERACTIVE!"=="1" (
  set /p "STARTNOW=  Server jetzt starten? [j/N]: "
  if /I "!STARTNOW!"=="j" goto start_server
)
goto end_ok


REM ===========================================================================
REM  Unterroutinen
REM ===========================================================================
:banner
echo.
echo   =======================================================================
echo    ClippedAI %VERSION% - Windows Setup
echo    Python + FFmpeg + Caddy ^(HTTPS^) + Cloudflare-Tunnel
echo   =======================================================================
echo.
exit /b 0

:step
echo.
echo   [%~1]
echo [STEP] %~1>>"%LOG%"
exit /b 0

:info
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

:refresh_path
for /f "tokens=2,*" %%A in ('reg query "HKCU\Environment" /v Path 2^>nul') do set "USERPATH=%%B"
for /f "tokens=2,*" %%A in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment" /v Path 2^>nul') do set "SYSPATH=%%B"
set "PATH=%SYSPATH%;%USERPATH%;%LOCALAPPDATA%\Programs\Python\Python311;%LOCALAPPDATA%\Programs\Python\Python311\Scripts;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PROGRAMFILES%\Caddy;%ProgramFiles%\ffmpeg\bin"
if defined FFBIN set "PATH=%FFBIN%;%PATH%"
exit /b 0

:add_to_user_path
if "%~1"=="" exit /b 0
powershell -NoProfile -Command "$p=[Environment]::GetEnvironmentVariable('Path','User'); if ($p -notlike ('*%~1*')) { [Environment]::SetEnvironmentVariable('Path', ($p.TrimEnd(';') + ';%~1'), 'User') }" >>"%LOG%" 2>&1
echo [PATH] %~1 zur Benutzer-PATH hinzugefuegt>>"%LOG%"
exit /b 0

:set_env
REM %~1 = Schluessel, %~2 = Wert. Werte werden NIE ins Log geschrieben.
set "_K=%~1"
set "_V=%~2"
if "%_K%"=="" exit /b 0
powershell -NoProfile -Command "$p='%APP_DIR%\.env'; $k='%_K%'; $v='%_V%'; $out=@(); $found=$false; if (Test-Path $p) { foreach ($l in (Get-Content -Encoding UTF8 $p)) { if ($l -match ('^' + [regex]::Escape($k) + '=')) { $out += ($k + '=' + $v); $found=$true } else { $out += $l } } }; if (-not $found) { $out += ($k + '=' + $v) }; Set-Content -Encoding UTF8 -Path $p -Value $out" >>"%LOG%" 2>&1
echo [ENV ] %_K% gesetzt (Wert nicht protokolliert)>>"%LOG%"
exit /b 0

:set_env_if_missing
findstr /B /C:"%~1=" "%APP_DIR%\.env" >nul 2>&1
if errorlevel 1 call :set_env "%~1" "%~2"
exit /b 0

:set_brand
set "_B=%~1"
set "_B=!_B:"=!"
if "!_B!"=="" exit /b 0
powershell -NoProfile -Command "$p='%APP_DIR%\config.yaml'; $c=Get-Content -Raw -Encoding UTF8 $p; $c=$c -replace 'BRAND_NAME: \"\[DEIN KANALNAME\]\"', ('BRAND_NAME: \"' + '!_B!' + '\"'); Set-Content -Encoding UTF8 -Path $p -Value $c" >>"%LOG%" 2>&1
findstr /C:"[DEIN KANALNAME]" "%APP_DIR%\config.yaml" >nul 2>&1
if errorlevel 1 (
  call :ok "BRAND_NAME gesetzt: !_B!"
) else (
  call :warn "BRAND_NAME bitte manuell in config.yaml setzen."
)
exit /b 0

:write_starters
REM Hilfsskripte kommen aus tools\make_windows_starters.py (kein %%/^-Escaping in cmd)
if exist "%APP_DIR%\tools\make_windows_starters.py" (
  "%VPY%" "%APP_DIR%\tools\make_windows_starters.py" "%APP_DIR%" %PORT% >>"%LOG%" 2>&1
  if errorlevel 1 (
    call :warn "Hilfsskripte konnten nicht geschrieben werden."
  ) else (
    call :ok "Start- und Hilfsskripte erstellt (Starten, Clip aus Link, Clip aus Datei, Tests, Befehle)."
  )
) else (
  call :warn "tools\make_windows_starters.py fehlt - Projektdateien unvollstaendig."
)
exit /b 0

:start_server
cd /d "%APP_DIR%"
set "PYTHONUTF8=1"
if defined FFBIN set "PATH=%FFBIN%;%PATH%"
if "!WITH_TUNNEL!"=="1" (
  where cloudflared >nul 2>&1
  if not errorlevel 1 start "Cloudflare Tunnel" cmd /c "cloudflared tunnel --url http://127.0.0.1:%PORT% --no-autoupdate"
)
if "!WITH_CADDY!"=="1" (
  where caddy >nul 2>&1
  if not errorlevel 1 start "Caddy (HTTPS)" cmd /c "caddy run --config Caddyfile --adapter caddyfile"
)
start "" "http://localhost:%PORT%"
"%VPY%" -m clippedai serve --port %PORT% --tunnel none
goto end_ok

:usage
echo.
echo  install-windows.bat [/S] [/NoCaddy] [/NoTunnel] [/Domain=host] [/Mail=adresse]
echo    /S          ohne Rueckfragen (Standardwerte)
echo    /NoCaddy    Caddy/HTTPS nicht einrichten
echo    /NoTunnel   Cloudflare Tunnel nicht einrichten
echo    /Domain=    Domain fuer Caddy (z.B. clips.example.com)
echo    /Mail=      Let's-Encrypt-E-Mail
echo.
echo  Log: %LOG_DIR%\install.log
exit /b 0

:end_cancel
call :info "Vom Benutzer abgebrochen."
if "!INTERACTIVE!"=="1" pause
exit /b 0

:end_ok
call :info "Installation abgeschlossen."
if "!INTERACTIVE!"=="1" pause
exit /b 0

:end_fail
echo.
echo   Installation mit Fehlern beendet. Log: %LOG%
if "!INTERACTIVE!"=="1" pause
exit /b 1
