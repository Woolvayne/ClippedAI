"""Write the four Windows helper scripts that ship next to the installation.

Called by ``install-windows.bat`` (and unit-tested). Writing them from Python keeps the
installer free of ``%%``/``^`` escaping hell: ``%~dp0`` and ``%URL%`` are just text here.
All files are ASCII with CRLF line endings, which is what cmd.exe expects.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HEAD = """@echo off
setlocal
chcp 65001 >nul 2>&1
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=.venv\\Scripts\\python.exe"
"""

_TAIL = """echo.
pause
"""

START = _HEAD + """echo Starte ClippedAI auf http://localhost:{port} ...
if exist Caddyfile start "Caddy (HTTPS)" cmd /c "caddy run --config Caddyfile --adapter caddyfile"
start "" "http://localhost:{port}"
"%PY%" -m clippedai serve --port {port} --tunnel none
""" + _TAIL

CLIP_URL = _HEAD + """set /p "URL=YouTube-Link: "
"%PY%" -m clippedai run --url "%URL%"
echo.
echo Fertig. DRY_RUN ist standardmaessig aktiv, es wird nur posts.json geschrieben.
""" + _TAIL

CLIP_FILE = _HEAD + """set /p "FILE=Pfad zur Videodatei: "
"%PY%" -m clippedai run --file "%FILE%"
""" + _TAIL

TESTS = _HEAD + """"%PY%" -m pytest -q
""" + _TAIL

USAGE = _HEAD + """echo.
echo   ClippedAI - Befehle
echo     run --url ^<YouTube-Link^>     Clip aus einem Link erzeugen
echo     run --file ^<Video^>           Clip aus einer lokalen Datei erzeugen
echo     publish --out-dir output\\^<run^>   Fertige Clips an Buffer senden (DRY_RUN beachten)
echo     serve                        Web-UI starten
echo     selftest                     10-Sekunden-Testclip rendern
echo.
"%PY%" -m clippedai --help
""" + _TAIL


def scripts(port: int = 8000) -> dict[str, str]:
    """Return ``{filename: content}`` for all helper scripts."""
    return {
        "ClippedAI starten.bat": START.format(port=port),
        "Clip aus Link.bat": CLIP_URL,
        "Clip aus Datei.bat": CLIP_FILE,
        "Tests ausfuehren.bat": TESTS,
        "Befehle.bat": USAGE,
    }


def write_scripts(target: str | Path, port: int = 8000) -> list[Path]:
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, body in scripts(port).items():
        path = target / name
        # ascii + CRLF: cmd.exe is happiest with that, even under chcp 65001
        data = body.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii", "replace")
        path.write_bytes(data)
        written.append(path)
    return written


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: make_windows_starters.py <target-dir> [port]", file=sys.stderr)
        return 2
    port = int(argv[2]) if len(argv) > 2 else 8000
    for path in write_scripts(argv[1], port):
        print(f"  [OK] {path.name}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv))
