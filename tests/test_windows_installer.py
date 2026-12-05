"""Static checks for ``install-windows.bat``.

We cannot run cmd.exe in CI, so the batch file is verified structurally: encoding, labels,
block balance and the steps that the README promises.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BAT = ROOT / "install-windows.bat"


def _text() -> str:
    return BAT.read_text(encoding="utf-8")


def test_bat_is_ascii_and_uses_crlf_or_lf_only():
    raw = BAT.read_bytes()
    assert b"\x00" not in raw
    # cmd.exe on a German Windows is happiest with ASCII; we keep the file 7-bit clean
    raw.decode("ascii")


def test_bat_has_no_utf8_bom():
    assert not BAT.read_bytes().startswith(b"\xef\xbb\xbf")


def test_all_goto_and_call_targets_exist():
    text = _text()
    labels = {m.lower() for m in re.findall(r"(?m)^:([A-Za-z0-9_]+)\s*$", text)}
    gotos = {m.lower() for m in re.findall(r"(?i)\bgoto\s+:?([A-Za-z0-9_]+)", text)}
    calls = {m.lower() for m in re.findall(r"(?i)\bcall\s+:([A-Za-z0-9_]+)", text)}
    assert gotos <= labels, f"missing goto targets: {sorted(gotos - labels)}"
    assert calls <= labels, f"missing call targets: {sorted(calls - labels)}"


def test_bat_blocks_are_balanced():
    depth = 0
    for lineno, line in enumerate(_text().splitlines(), 1):
        stripped = line.strip()
        if stripped.upper().startswith("REM") or stripped.startswith("::"):
            continue
        # parentheses inside quoted text are literal, ^) / ^( are escaped literals
        core = re.sub(r'"[^"]*"', "", stripped).replace("^(", "").replace("^)", "")
        depth += core.count("(") - core.count(")")
        assert depth >= 0, f"unbalanced ')' on line {lineno}: {line}"
    assert depth == 0, f"unclosed '(' blocks: depth={depth}"


def test_bat_never_inlines_percent_tilde_dp0_in_echo():
    """``echo cd /d "%%~dp0"`` style tricks break; helpers are written by Python instead."""
    for line in _text().splitlines():
        if line.strip().lower().startswith("echo") and "%%~dp0" in line:
            raise AssertionError(f"fragile echo line: {line}")


def test_bat_covers_the_full_install():
    text = _text()
    for needle in (
        "Python.Python.%PY_VER%",
        "Git.Git",
        "Gyan.FFmpeg",
        "CaddyServer.Caddy",
        "Cloudflare.cloudflared",
        "requirements-core.txt",
        "NotoColorEmoji.ttf",
        "DejaVuSans-Bold.ttf",
        "caddy run --config Caddyfile",
        "clippedai serve",
        "selftest",
        "make_windows_starters.py",
    ):
        assert needle in text, f"installer misses {needle}"


def test_bat_has_fallback_for_missing_winget():
    text = _text()
    assert "winget fehlt" in text
    assert "ffmpeg-release-essentials.zip" in text  # direct download fallback
    assert "git clone" in text


def test_bat_does_not_log_secrets():
    text = _text()
    # the .env writer must not echo values into the log
    assert "Wert nicht protokolliert" in text
    for pattern in (r"echo.*%GROQ_KEY%", r"echo.*%BUFFER_KEY%"):
        assert not re.search(pattern, text), "secret value could end up in the console/log"


def test_helper_script_generator_writes_all_files(tmp_path):
    from tools.make_windows_starters import scripts, write_scripts

    expected = {
        "ClippedAI starten.bat",
        "Clip aus Link.bat",
        "Clip aus Datei.bat",
        "Tests ausfuehren.bat",
        "Befehle.bat",
    }
    assert set(scripts(8000)) == expected

    written = write_scripts(tmp_path, 8123)
    assert {p.name for p in written} == expected
    for path in written:
        raw = path.read_bytes()
        raw.decode("ascii")
        assert b"\r\n" in raw
        text = raw.decode("ascii")
        assert "chcp 65001" in text
        assert '"%PY%"' in text


def test_start_script_uses_the_requested_port_and_disables_double_tunnel(tmp_path):
    from tools.make_windows_starters import write_scripts

    files = {p.name: p.read_text(encoding="ascii") for p in write_scripts(tmp_path, 9001)}
    start = files["ClippedAI starten.bat"]
    assert "--port 9001" in start
    assert "--tunnel none" in start  # Caddy/cloudflared are started separately
    assert "Caddyfile" in start

def test_window_stays_open_even_on_syntax_error():
    """A cmd parse error aborts the script - so the parent window must pause unconditionally."""
    text = _text()
    head = text.split(":setup_main", 1)[0]
    assert 'cmd /c ""%~f0" /__auto"' in head
    tail = [line.strip() for line in head.rstrip().splitlines() if line.strip()]
    assert tail[-2:] == ["pause", "exit /b"], tail[-3:]


def test_prompts_are_not_inside_cmd_blocks():
    """``set /p`` inside an if-block swallows the block's closing paren / breaks parsing."""
    depth = 0
    for lineno, line in enumerate(_text().splitlines(), 1):
        stripped = line.strip()
        if stripped.upper().startswith("REM") or stripped.startswith("::"):
            continue
        if stripped.lower().startswith("set /p"):
            assert depth == 0, f"set /p inside a block (line {lineno}): {stripped}"
        core = re.sub(r'"[^"]*"', "", stripped).replace("^(", "").replace("^)", "")
        depth += core.count("(") - core.count(")")


def test_no_powershell_one_liner_inside_a_cmd_block():
    """cmd counts ( and ) even inside double quotes -> 'was unexpected at this time'."""
    depth = 0
    for lineno, line in enumerate(_text().splitlines(), 1):
        stripped = line.strip()
        if stripped.upper().startswith("REM") or stripped.startswith("::"):
            continue
        core = re.sub(r'"[^"]*"', "", stripped).replace("^(", "").replace("^)", "")
        if depth > 0 and "powershell" in stripped.lower():
            raise AssertionError(f"powershell inside block (line {lineno}): {stripped[:80]}")
        depth += core.count("(") - core.count(")")
        assert depth >= 0, f"unbalanced ')' on line {lineno}"


def test_no_unknown_call_labels_and_real_exit_paths():
    """Every exit path must end in :end_ok / :end_fail / :pause_and_exit."""
    text = _text()
    assert ":end_fail" in text and ":end_ok" in text and ":pause_and_exit" in text
    # labels must not silently collide with cmd built-ins (e.g. INFO.COM on some systems)
    labels = {m.lower() for m in re.findall(r"(?m)^:([A-Za-z0-9_]+)\s*$", text)}
    for reserved in ("info", "pause", "call", "exit", "echo", "set", "copy", "path"):
        assert reserved not in labels, f"label :{reserved} collides with a cmd built-in"


# ---------------------------------------------------------------------------
# uninstall-windows.bat
# ---------------------------------------------------------------------------
UNINST = ROOT / "uninstall-windows.bat"


def _uninstall_text() -> str:
    return UNINST.read_text(encoding="utf-8")


def test_uninstaller_is_ascii_and_balanced():
    raw = UNINST.read_bytes()
    raw.decode("ascii")
    assert not raw.startswith(b"\xef\xbb\xbf")
    depth = 0
    for lineno, line in enumerate(raw.decode("ascii").splitlines(), 1):
        stripped = line.strip()
        if stripped.upper().startswith("REM") or stripped.startswith("::"):
            continue
        core = re.sub(r'"[^"]*"', "", stripped).replace("^(", "").replace("^)", "")
        depth += core.count("(") - core.count(")")
        assert depth >= 0, f"unbalanced ')' on line {lineno}"
    assert depth == 0


def test_uninstaller_labels_and_window_guard():
    text = _uninstall_text()
    labels = {m.lower() for m in re.findall(r"(?m)^:([A-Za-z0-9_]+)\s*$", text)}
    gotos = {m.lower() for m in re.findall(r"(?i)\bgoto\s+:?([A-Za-z0-9_]+)", text)}
    calls = {m.lower() for m in re.findall(r"(?i)\bcall\s+:([A-Za-z0-9_]+)", text)}
    assert gotos <= labels and calls <= labels
    head = text.split(":uninstall_main", 1)[0]
    assert 'cmd /c ""%~f0" /__auto"' in head
    tail = [line.strip() for line in head.rstrip().splitlines() if line.strip()]
    assert tail[-2:] == ["pause", "exit /b"]


def test_uninstaller_removes_everything_the_installer_created():
    text = _uninstall_text()
    for path_var in ("%LOCALAPPDATA%\\ClippedAI", "ClippedAI-assets", "ClippedAI-repo"):
        assert path_var in text
    for action in (
        "Stop-Process",          # laufender Server
        "taskkill /F /IM caddy.exe",
        "taskkill /F /IM cloudflared.exe",
        "[Environment]::SetEnvironmentVariable('Path'",
        "rd /s /q",
        "winget uninstall",
    ):
        assert action in text


def test_uninstaller_is_careful_by_default():
    text = _uninstall_text()
    # Sicherheitsabfrage, Sicherung der Clips, keine Programmloeschung ohne /Tools
    assert 'set /p "WIPE=' in text
    assert "ClippedAI-Ergebnisse-" in text
    assert "WITH_TOOLS=0" in text and "/Tools" in text
    assert "/PurgeCerts" in text
    # Git-Checkout wird nicht blind geloescht
    assert "IS_CHECKOUT" in text and "remove_checkout_only" in text


def test_uninstaller_documents_manual_cleanup():
    text = _uninstall_text().lower()
    assert "ports 80 und 443" in text
    assert "dns" in text
    assert "groq" in text and "buffer" in text  # Schluessel neu erzeugen
