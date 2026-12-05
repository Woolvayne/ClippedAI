"""Shared helpers: logging, step timing, FFmpeg discovery/execution, word utilities."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, List, Optional, Sequence, Tuple

LOGGER_NAME = "clippedai"
_TOKEN_RE = re.compile(r"(Bearer\s+[A-Za-z0-9._\-]+)|([A-Za-z0-9_\-]{32,})")

# Emoji ranges that are safe to pass through FFmpeg's drawtext/overlay paths.  Colour emoji are
# *not* rendered as text (libass cannot do COLR/CBDT reliably) - see render.py.
_EMOJI_RE = re.compile(
    "[" "\U0001f300-\U0001f5ff" "\U0001f600-\U0001f64f" "\U0001f680-\U0001f6ff"
    "\U0001f700-\U0001f77f" "\U0001f780-\U0001f7ff" "\U0001f800-\U0001f8ff"
    "\U0001f900-\U0001f9ff" "\U0001fa00-\U0001faff" "\u2600-\u27bf" "\ufe0f"
    "]"
)


# ---------------------------------------------------------------------------
# logging
# ---------------------------------------------------------------------------
def setup_logging(verbose: bool = False) -> logging.Logger:
    logger = logging.getLogger(LOGGER_NAME)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
        )
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    return logger


def get_logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)


def redact(text: str) -> str:
    """Remove token-looking strings from a log line."""
    if not text:
        return text
    return _TOKEN_RE.sub(lambda m: "Bearer ***" if m.group(1) else "***", text)


# ---------------------------------------------------------------------------
# step timing
# ---------------------------------------------------------------------------
@dataclass
class StepTiming:
    name: str
    seconds: float
    detail: str = ""

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        extra = f" ({self.detail})" if self.detail else ""
        return f"{self.name}: {self.seconds:.1f}s{extra}"


class Timer:
    """Collect per-step durations and log each one when the ``step`` block exits."""

    def __init__(self, logger: Optional[logging.Logger] = None) -> None:
        self.logger = logger or get_logger()
        self.steps: List[StepTiming] = []

    @contextlib.contextmanager
    def step(self, name: str, detail: str = "") -> Iterator[None]:
        started = time.perf_counter()
        self.logger.info("=== %s started", name)
        try:
            yield
        finally:
            elapsed = time.perf_counter() - started
            self.steps.append(StepTiming(name, elapsed, detail))
            self.logger.info("=== %s finished in %.1fs", name, elapsed)

    def summary(self) -> str:
        total = sum(s.seconds for s in self.steps)
        lines = [f"{s.name:<28} {s.seconds:8.1f}s" for s in self.steps]
        lines.append(f"{'TOTAL':<28} {total:8.1f}s")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# FFmpeg
# ---------------------------------------------------------------------------
def ffmpeg_binary() -> str:
    """Locate ffmpeg (PATH, $FFMPEG, or the imageio-ffmpeg wheel as a last resort)."""
    env = os.environ.get("FFMPEG")
    if env and Path(env).exists():
        return env
    found = shutil.which("ffmpeg")
    if found:
        return found
    # optional convenience path: the static ffmpeg wheel (no ffprobe, but ffmpeg is enough)
    try:  # pragma: no cover - depends on environment
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def ffprobe_binary() -> str:
    env = os.environ.get("FFPROBE")
    if env and Path(env).exists():
        return env
    found = shutil.which("ffprobe")
    if found:
        return found
    # imageio-ffmpeg ships ffmpeg only; ffprobe may sit next to it
    sibling = Path(ffmpeg_binary()).with_name("ffprobe")
    return str(sibling) if sibling.exists() else "ffprobe"


def run_ffmpeg(
    args: Sequence[str],
    *,
    logger: Optional[logging.Logger] = None,
    timeout: int = 7200,
    cwd: Optional[Path] = None,
) -> None:
    """Run ffmpeg, raising ``RuntimeError`` with the tail of stderr on failure."""
    logger = logger or get_logger()
    cmd = [ffmpeg_binary(), "-hide_banner", "-loglevel", "warning", "-y", *map(str, args)]
    logger.debug("ffmpeg %s", " ".join(map(str, args)))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    except FileNotFoundError as exc:
        raise RuntimeError(
            "FFmpeg not found. Install it (apt install ffmpeg) or set $FFMPEG to a binary path."
        ) from exc
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-25:]
        raise RuntimeError("ffmpeg failed:\n" + "\n".join(tail))


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2})(\.\d+)?")
_SIZE_RE = re.compile(r"Stream #\d+:\d+.*?: Video: .*?, (\d{2,5})x(\d{2,5})")


def _probe_with_ffmpeg(path: Path) -> dict:
    """Fallback when ffprobe is not installed: parse ``ffmpeg -i`` stderr."""
    try:
        proc = subprocess.run(
            [ffmpeg_binary(), "-hide_banner", "-i", str(path)], capture_output=True, text=True, timeout=120
        )
    except (OSError, subprocess.SubprocessError):
        return {"width": 0, "height": 0, "duration": 0.0, "has_audio": False}
    text = proc.stderr or ""
    duration = 0.0
    match = _DURATION_RE.search(text)
    if match:
        hours, minutes, seconds = (int(match.group(i)) for i in (1, 2, 3))
        duration = hours * 3600 + minutes * 60 + seconds + float(match.group(4) or 0)
    width = height = 0
    size = _SIZE_RE.search(text)
    if size:
        width, height = int(size.group(1)), int(size.group(2))
    return {
        "width": width,
        "height": height,
        "duration": duration,
        "has_audio": "Stream #" in text and "Audio:" in text,
    }


def _ffprobe_cmd(entries: list, path: Path) -> Optional[subprocess.CompletedProcess]:
    """Run ffprobe and return None when the binary is missing."""
    try:
        return subprocess.run(
            [ffprobe_binary(), "-v", "error", *entries, str(path)],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def probe_duration(path: Path) -> float:
    proc = _ffprobe_cmd(
        ["-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1"], Path(path)
    )
    if proc is None or proc.returncode != 0:
        return _probe_with_ffmpeg(Path(path))["duration"]
    raw = (proc.stdout or "").strip().splitlines()
    if raw:
        try:
            return float(raw[0])
        except ValueError:
            pass
    return _probe_with_ffmpeg(Path(path))["duration"]


def _unused_probe_duration(path: Path) -> float:
    proc = subprocess.run(
        [ffprobe_binary(), "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True,
        text=True,
    )
    raw = (proc.stdout or "").strip().splitlines()
    if proc.returncode == 0 and raw:
        try:
            return float(raw[0])
        except ValueError:
            pass
    return _probe_with_ffmpeg(Path(path))["duration"]


def probe_video(path: Path) -> dict:
    """Return ``{width, height, duration, has_audio}`` using ffprobe (ffmpeg as fallback)."""
    path = Path(path)
    fmt = _ffprobe_cmd(
        ["-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1"], path
    )
    stream = _ffprobe_cmd(
        ["-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0"], path
    )
    audio = _ffprobe_cmd(["-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0"], path)
    if fmt is None or stream is None or fmt.returncode != 0 or stream.returncode != 0:
        return _probe_with_ffmpeg(path)
    width = height = 0
    raw = (stream.stdout or "").strip().splitlines()
    if raw and "x" in raw[0]:
        try:
            width, height = (int(v) for v in raw[0].split("x")[:2])
        except ValueError:
            pass
    try:
        duration = float((fmt.stdout or "0").strip() or 0)
    except ValueError:
        duration = 0.0
    has_audio = bool(audio and (audio.stdout or "").strip())
    if not width or not height:
        fallback = _probe_with_ffmpeg(path)
        width, height = fallback["width"], fallback["height"]
        duration = duration or fallback["duration"]
        has_audio = has_audio or fallback["has_audio"]
    return {"width": width, "height": height, "duration": duration, "has_audio": has_audio}


# ---------------------------------------------------------------------------
# text / word helpers
# ---------------------------------------------------------------------------
def strip_emoji(text: str) -> str:
    """Remove emoji and variation selectors (libass cannot render colour emoji)."""
    return _EMOJI_RE.sub("", text)


def contains_emoji(text: str) -> bool:
    return bool(_EMOJI_RE.search(text))


def clean_word(text: str) -> str:
    """Normalise a transcript word for ASS output (no braces, no emoji, single spaces)."""
    word = strip_emoji(text or "")
    word = word.replace("{", "(").replace("}", ")")
    word = re.sub(r"\s+", " ", word)
    return word.strip()


def ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def split_sentences(text: str) -> List[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def chunks(seq: Iterable, size: int) -> Iterator[list]:
    batch: list = []
    for item in seq:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def format_ass_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    centis = int(round((seconds - int(seconds)) * 100))
    if centis == 100:
        centis = 99
    return f"{hours:d}:{minutes:02d}:{secs:02d}.{centis:02d}"


def format_srt_time(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def wrap_words(text: str, font_size: int, max_width_px: int, max_lines: int = 2) -> List[str]:
    """Greedy wrap with a rough proportional-font estimate; never exceeds ``max_lines``."""
    words = (text or "").split()
    if not words:
        return []
    # Montserrat Bold averages ~0.58 em per character; be a little conservative.
    char_px = font_size * 0.60
    per_line = max(6, int(max_width_px / char_px))
    lines: List[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= per_line or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        # merge the overflow into the last allowed line (caller already picked short phrases)
        head = lines[: max_lines - 1]
        tail = " ".join(lines[max_lines - 1 :])
        lines = head + [tail]
    return lines


def safe_name(text: str, fallback: str = "clip") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", text or "").strip("-._")
    return cleaned[:60] or fallback


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def pair(a: Sequence, b: Sequence) -> List[Tuple]:
    return list(zip(a, b))
