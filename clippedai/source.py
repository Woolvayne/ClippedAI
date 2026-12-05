"""Input handling: a YouTube URL via yt-dlp, or a local video file, for the same pipeline."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .utils import LOGGER_NAME, ensure_dir, probe_duration, probe_video

YOUTUBE_RE = re.compile(
    r"^https?://(?:www\.|m\.|music\.)?"
    r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/)|youtu\.be/)",
    re.IGNORECASE,
)
URL_RE = re.compile(r"^https?://", re.IGNORECASE)
SUPPORTED_SUFFIXES = {".mp4", ".mkv", ".mov", ".webm", ".m4v", ".avi", ".flv"}

YTDLP_HELP = (
    "Uploading the file locally works around this: copy the video into ./input/ and run\n"
    "    python -m clippedai run --file input/your-video.mp4\n"
    "or use the upload field on the web page. On a VPS you can also install a cookies file\n"
    "(YTDLP_COOKIES_FILE in .env) from a logged-in browser session."
)


class InputError(RuntimeError):
    """The source could not be turned into a local video file."""


@dataclass
class Source:
    path: Path
    title: str
    source_id: str
    kind: str  # "youtube" | "url" | "file"
    url: str = ""
    duration: float = 0.0
    uploader: str = ""


def is_youtube_url(text: str) -> bool:
    return bool(YOUTUBE_RE.match((text or "").strip()))


def is_url(text: str) -> bool:
    return bool(URL_RE.match((text or "").strip()))


def _clean_title(title: str, fallback: str) -> str:
    title = re.sub(r"\s+", " ", (title or "").strip())
    return title[:200] or fallback


def _yt_dlp_download(url: str, work_dir: Path, logger: logging.Logger) -> tuple:
    try:
        import yt_dlp  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise InputError("yt-dlp is not installed. `pip install yt-dlp` or pass --file.") from exc

    outtmpl = str(work_dir / "source.%(ext)s")
    opts = {
        "outtmpl": outtmpl,
        # prefer a single progressive mp4 that is already vertical-friendly / <=1080p
        "format": "bv*[ext=mp4][height<=1920]+ba[ext=m4a]/b[ext=mp4][height<=1920]/bv*+ba/b",
        "merge_output_format": "mp4",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": 30,
        "noplaylist": True,
        "restrictfilenames": False,
    }
    import os

    cookies = os.environ.get("YTDLP_COOKIES_FILE", "").strip()
    if cookies and Path(cookies).exists():
        opts["cookiefile"] = cookies
    proxy = os.environ.get("YTDLP_PROXY", "").strip()
    if proxy:
        opts["proxy"] = proxy

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if info and "entries" in info:  # playlist guard
                info = next((e for e in info["entries"] if e), info)
            path = Path(ydl.prepare_filename(info))
            if not path.exists():  # merge may have changed the container
                candidates = sorted(work_dir.glob("source.*"))
                if not candidates:
                    raise InputError(f"yt-dlp reported success but no file was written for {url}")
                path = candidates[0]
            return path, info or {}
    except InputError:
        raise
    except Exception as exc:  # yt_dlp.utils.DownloadError and friends
        message = str(exc).strip().splitlines()
        detail = message[-1] if message else repr(exc)
        raise InputError(
            "YouTube download failed. YouTube regularly blocks requests from server/VPS IPs "
            f"(and this one appears to be blocked):\n    {detail}\n\n{YTDLP_HELP}"
        ) from exc


def resolve_source(
    source: str,
    work_dir: Path,
    *,
    logger: Optional[logging.Logger] = None,
    downloader: Optional[Callable[[str, Path, logging.Logger], tuple]] = None,
) -> Source:
    """Turn a URL or local path into a :class:`Source` with a real file on disk."""
    logger = logger or logging.getLogger(LOGGER_NAME)
    raw = (source or "").strip().strip("'\"")
    if not raw:
        raise InputError("No input given: pass a YouTube URL or a local video file.")

    if is_url(raw):
        ensure_dir(work_dir)
        logger.info("Downloading %s with yt-dlp …", raw)
        fn = downloader or _yt_dlp_download
        path, info = fn(raw, work_dir, logger)
        title = _clean_title(info.get("title", ""), path.stem)
        source_id = str(info.get("id") or path.stem)
        kind = "youtube" if is_youtube_url(raw) else "url"
        duration = float(info.get("duration") or probe_duration(path) or 0.0)
        logger.info("Downloaded %.1f MB (%s)", path.stat().st_size / 1e6, path.name)
        return Source(
            path=path,
            title=title,
            source_id=source_id,
            kind=kind,
            url=raw,
            duration=duration,
            uploader=str(info.get("uploader") or ""),
        )

    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    if not path.exists():
        raise InputError(f"File not found: {path}")
    if path.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise InputError(
            f"Unsupported file type {path.suffix!r}. Supported: {', '.join(sorted(SUPPORTED_SUFFIXES))}"
        )
    info = probe_video(path)
    if not info["width"] or not info["height"]:
        raise InputError(f"{path} does not contain a video stream")
    if info["duration"] < 1:
        raise InputError(f"{path} looks empty or corrupt (duration {info['duration']:.2f}s)")
    logger.info("Using local file %s (%.0fx%d, %.0fs)", path.name, info["width"], info["height"], info["duration"])
    return Source(
        path=path,
        title=_clean_title(path.stem.replace("_", " ").replace("-", " "), path.stem),
        source_id=re.sub(r"[^A-Za-z0-9]+", "-", path.stem).strip("-").lower() or "local",
        kind="file",
        duration=info["duration"],
    )
