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
