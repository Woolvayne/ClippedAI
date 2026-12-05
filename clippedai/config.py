"""Configuration loading for the ClippedAI clipping pipeline.

Everything that is *not* a secret lives in ``config.yaml``.  Secrets live in ``.env`` and are read
here as well, but they are never written back or logged.

The module deliberately has no third-party hard dependency on PyYAML: if PyYAML is missing a
small built-in parser understands the subset of YAML used by ``config.yaml`` (scalars, quoted
strings, inline lists, block comments).  PyYAML is preferred whenever it is installed.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILENAME = "config.yaml"

#: The placeholder that must be replaced before a real run.
BRAND_NAME_PLACEHOLDER = "[DEIN KANALNAME]"

#: Emoji rendered next to the brand name when ``assets/logo.png`` cannot be produced.
BRAND_FALLBACK_EMOJI = "\u25b6"  # ▶ BLACK RIGHT-POINTING TRIANGLE (generic play icon, not a logo)

_DEFAULTS: Dict[str, Any] = {
    "BRAND_NAME": BRAND_NAME_PLACEHOLDER,
    "BRAND_LOGO_PATH": "assets/logo.png",
    "BRAND_ENABLED": True,
    "BRAND_LOGO_WIDTH": 90,
    "BRAND_MARGIN_X": 40,
    "BRAND_MARGIN_Y": 120,
    "CAPTION_Y_RATIO": 0.58,
    "CAPTION_MARGIN_X": 40,
    "CAPTION_MAX_LINES": 2,
    "CAPTION_FONT": "Montserrat Bold",
    "CAPTION_TEXT_COLOR": "#FFFFFF",
    "CAPTION_OUTLINE_COLOR": "#000000",
    "CAPTION_HIGHLIGHT_COLOR": "#FFD400",
    "WHISPER_MODEL": "whisper-large-v3-turbo",
    "GROQ_CHAT_MODEL": "llama-3.3-70b-versatile",
    "EMOJI_MODE": "dictionary",
    "EMOJI_MIN_INTERVAL_SEC": 2,
    "LANGUAGE": "de",
    "MAX_CLIPS_PER_VIDEO": 5,
    "CLIP_MIN_SEC": 20,
    "CLIP_MAX_SEC": 60,
    "SCHEDULE_TIMES": ["10:00", "18:00"],
    "DRY_RUN": True,
    "PUBLISH_BACKEND": "buffer",
    "YOUTUBE_DIRECT_UPLOAD": False,
    "RENDER_WIDTH": 1080,
    "RENDER_HEIGHT": 1920,
    "RENDER_CRF": 23,
    "RENDER_PRESET": "veryfast",
}

_TRUE = {"1", "true", "yes", "on", "y", "ja"}
_FALSE = {"0", "false", "no", "off", "n", "nein", ""}


class ConfigError(RuntimeError):
    """Raised when the configuration cannot be used (e.g. brand name still a placeholder)."""


# ---------------------------------------------------------------------------
# tiny YAML subset parser (fallback when PyYAML is not installed)
# ---------------------------------------------------------------------------
def _strip_comment(line: str) -> str:
    out, quoted = [], None
    for ch in line:
        if quoted:
            out.append(ch)
            if ch == quoted:
                quoted = None
        elif ch in "\"'":
            quoted = ch
            out.append(ch)
        elif ch == "#":
            break
        else:
            out.append(ch)
    return "".join(out)


def _scalar(raw: str) -> Any:
    v = raw.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    low = v.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "none", "~"):
        return None
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        if not inner:
            return []
        return [_scalar(part) for part in _split_inline(inner)]
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        pass
    return v


def _split_inline(inner: str) -> List[str]:
    parts, buf, quoted = [], "", None
    for ch in inner:
        if quoted:
            buf += ch
            if ch == quoted:
                quoted = None
        elif ch in "\"'":
            quoted = ch
            buf += ch
        elif ch == ",":
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    if buf.strip():
        parts.append(buf)
    return parts


def simple_yaml_load(text: str) -> Dict[str, Any]:
    """Parse a flat ``KEY: value`` YAML mapping (comments, quotes and inline lists supported)."""
    data: Dict[str, Any] = {}
    for raw_line in text.splitlines():
        line = _strip_comment(raw_line).rstrip()
        if not line.strip() or line.lstrip().startswith("-"):
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        if not key:
            continue
        if value.strip() == "":
            # nested mapping -> not used by config.yaml, keep as empty dict
            data[key] = {}
            continue
        data[key] = _scalar(value)
    return data


def load_yaml(path: Path) -> Dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    try:  # pragma: no cover - depends on the environment
        import yaml  # type: ignore

        loaded = yaml.safe_load(text)
        return loaded or {}
    except ImportError:
        return simple_yaml_load(text)


# ---------------------------------------------------------------------------
# colours / helpers
# ---------------------------------------------------------------------------
def _hex_digits(hex_color: str) -> str:
    raw = str(hex_color or "").strip()
    if not raw.startswith("#"):
        raise ConfigError(f"Invalid colour {hex_color!r}, expected #RRGGBB")
    h = raw.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6 or any(c not in "0123456789abcdefABCDEF" for c in h):
        raise ConfigError(f"Invalid colour {hex_color!r}, expected #RRGGBB")
    return h.upper()


def hex_to_ass(hex_color: str) -> str:
    """``#RRGGBB`` -> ASS ``&H00BBGGRR`` (libass uses BGR byte order)."""
    h = _hex_digits(hex_color)
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H00{b}{g}{r}"


def hex_to_rgb(hex_color: str) -> tuple:
    h = _hex_digits(hex_color)
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def _as_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in _TRUE:
            return True
        if low in _FALSE:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    raise ConfigError(f"{name} must be a boolean, got {value!r}")


def _as_float(value: Any, name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be a number, got {value!r}") from exc


def _as_int(value: Any, name: str) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be an integer, got {value!r}") from exc


def _as_list(value: Any, name: str) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        if value.strip().startswith("["):
            return [str(v).strip().strip("'\"") for v in _split_inline(value.strip()[1:-1])]
        return [v.strip() for v in value.split(",") if v.strip()]
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    raise ConfigError(f"{name} must be a list, got {value!r}")


def _normalise_time(value: str) -> str:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(value))
    if not m:
        raise ConfigError(f"SCHEDULE_TIMES entry {value!r} is not HH:MM")
    hour, minute = int(m.group(1)), int(m.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ConfigError(f"SCHEDULE_TIMES entry {value!r} is out of range")
    return f"{hour:02d}:{minute:02d}"


# ---------------------------------------------------------------------------
# secrets
# ---------------------------------------------------------------------------
@dataclass
class Secrets:
    """Values from ``.env`` — never logged, never serialised."""

    groq_api_key: str = ""
    buffer_access_token: str = ""
    buffer_channel_ids: str = ""
    youtube_client_id: str = ""
    youtube_client_secret: str = ""
    youtube_refresh_token: str = ""
    youtube_client_secrets_file: str = ""

    def buffer_channels(self) -> Dict[str, str]:
        """Parse ``BUFFER_CHANNEL_IDS`` into ``{platform: channel_id}``.

        Accepted shapes::

            BUFFER_CHANNEL_IDS=tiktok=6800...,instagram=6801...,youtube_shorts=6802...
            BUFFER_CHANNEL_IDS={"tiktok": "6800...", "instagram": "6801..."}
        """
        raw = (self.buffer_channel_ids or "").strip()
        if not raw:
            return {}
        if raw.startswith("{"):
            import json

            try:
                parsed = json.loads(raw)
                return {str(k): str(v) for k, v in parsed.items()}
            except json.JSONDecodeError:
                return {}
        out: Dict[str, str] = {}
        for part in raw.replace(";", ",").split(","):
            if not part.strip():
                continue
            key, sep, value = part.partition("=")
            if not sep or not value.strip():
                continue
            out[key.strip().lower()] = value.strip()
        return out


def env_runtime_overrides() -> Dict[str, Any]:
    """Runtime settings that are convenient in ``.env`` (not secrets themselves)."""
    out: Dict[str, Any] = {}
    if os.environ.get("PUBLIC_BASE_URL"):
        out["PUBLIC_BASE_URL"] = os.environ["PUBLIC_BASE_URL"]
    if os.environ.get("GROQ_BASE_URL"):
        out["GROQ_BASE_URL"] = os.environ["GROQ_BASE_URL"]
    if os.environ.get("BUFFER_API_URL"):
        out["BUFFER_API_URL"] = os.environ["BUFFER_API_URL"]
    if not os.environ.get("PUBLIC_BASE_URL"):
        # docker compose: the Caddy front door is the public URL, so derive it
        derived = public_base_url_from_site(os.environ.get("SITE_ADDRESS", ""))
        if derived:
            out["PUBLIC_BASE_URL"] = derived
    return out


def public_base_url_from_site(site_address: str) -> str:
    """``clips.example.com`` -> ``https://clips.example.com``; ``:80``/``localhost`` -> ``""``.

    ``SITE_ADDRESS`` is what Caddy listens on. A bare host name means "Caddy does TLS for me",
    so the public base URL is https. Port-only/IP-less values cannot serve public HTTPS media
    and are therefore ignored (Buffer needs an HTTPS URL).
    """
    site = (site_address or "").strip()
    if not site or site.startswith(":"):
        return ""
    if "://" in site:
        return site.rstrip("/") if site.startswith("https://") else ""
    host = site.split(",")[0].strip()
    host = host.split("/")[0]
    if host in ("localhost", "127.0.0.1", "0.0.0.0"):
        return ""
    if re.fullmatch(r"[0-9.]+|[0-9a-fA-F:]+:[0-9a-fA-F:]*", host):
        return ""  # IP literals get no public certificate -> use a domain
    return f"https://{host}"


def load_secrets(env_file: Optional[Path] = None, use_os_environ: bool = True) -> Secrets:
    """Read secrets from ``.env`` (if present) and the process environment."""
    env_file = env_file or REPO_ROOT / ".env"
    values: Dict[str, str] = {}
    if env_file.exists():
        try:
            from dotenv import dotenv_values

            values = {k: v for k, v in dotenv_values(env_file).items() if v is not None}
        except ImportError:  # pragma: no cover
            for line in env_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip("'\"")
    if use_os_environ:
        for key in (
            "GROQ_API_KEY",
            "BUFFER_ACCESS_TOKEN",
            "BUFFER_CHANNEL_IDS",
            "YOUTUBE_CLIENT_ID",
            "YOUTUBE_CLIENT_SECRET",
            "YOUTUBE_REFRESH_TOKEN",
            "YOUTUBE_CLIENT_SECRETS_FILE",
        ):
            if os.environ.get(key):
                values[key] = os.environ[key]
    return Secrets(
        groq_api_key=values.get("GROQ_API_KEY", ""),
        buffer_access_token=values.get("BUFFER_ACCESS_TOKEN", ""),
        buffer_channel_ids=values.get("BUFFER_CHANNEL_IDS", ""),
        youtube_client_id=values.get("YOUTUBE_CLIENT_ID", ""),
        youtube_client_secret=values.get("YOUTUBE_CLIENT_SECRET", ""),
        youtube_refresh_token=values.get("YOUTUBE_REFRESH_TOKEN", ""),
        youtube_client_secrets_file=values.get("YOUTUBE_CLIENT_SECRETS_FILE", ""),
    )


# ---------------------------------------------------------------------------
# main config
# ---------------------------------------------------------------------------
@dataclass
class Config:
    brand_name: str = BRAND_NAME_PLACEHOLDER
    brand_logo_path: str = "assets/logo.png"
    brand_enabled: bool = True
    brand_logo_width: int = 90
    brand_margin_x: int = 40
    brand_margin_y: int = 120
    caption_y_ratio: float = 0.58
    caption_margin_x: int = 40
    caption_max_lines: int = 2
    caption_font: str = "Montserrat Bold"
    caption_text_color: str = "#FFFFFF"
    caption_outline_color: str = "#000000"
    caption_highlight_color: str = "#FFD400"
    whisper_model: str = "whisper-large-v3-turbo"
    groq_chat_model: str = "llama-3.3-70b-versatile"
    emoji_mode: str = "dictionary"
    emoji_min_interval_sec: float = 2.0
    language: str = "de"
    max_clips_per_video: int = 5
    clip_min_sec: float = 20.0
    clip_max_sec: float = 60.0
    schedule_times: List[str] = field(default_factory=lambda: ["10:00", "18:00"])
    dry_run: bool = True
    publish_backend: str = "buffer"
    youtube_direct_upload: bool = False
    render_width: int = 1080
    render_height: int = 1920
    render_crf: int = 23
    render_preset: str = "veryfast"

    # runtime-only (not from config.yaml)
    source_path: Path = field(default_factory=lambda: REPO_ROOT)
    public_base_url: str = ""
    buffer_api_url: str = "https://api.buffer.com"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    host: str = "0.0.0.0"
    port: int = 8000
    output_dir: Path = field(default_factory=lambda: REPO_ROOT / "output")
    work_dir: Path = field(default_factory=lambda: REPO_ROOT / "work")

    # ---- derived helpers -------------------------------------------------
    @property
    def is_brand_placeholder(self) -> bool:
        return self.brand_name.strip() in ("", BRAND_NAME_PLACEHOLDER)

    @property
    def logo_path(self) -> Path:
        p = Path(self.brand_logo_path)
        return p if p.is_absolute() else (self.source_path / p)

    @property
    def font_dir(self) -> Path:
        return self.source_path / "fonts"

    def assert_ready(self) -> None:
        """Fail fast with an actionable message when the setup is incomplete."""
        if self.is_brand_placeholder:
            raise ConfigError(
                "BRAND_NAME is still the placeholder "
                f"{BRAND_NAME_PLACEHOLDER!r}. Set your channel name in config.yaml "
                "(or pass --brand-name) before generating clips."
            )
        if self.clip_min_sec > self.clip_max_sec:
            raise ConfigError("CLIP_MIN_SEC must be <= CLIP_MAX_SEC")
        if not (0.0 <= self.caption_y_ratio <= 1.0):
            raise ConfigError("CAPTION_Y_RATIO must be between 0.0 and 1.0")
        if self.emoji_mode not in ("dictionary", "llm"):
            raise ConfigError("EMOJI_MODE must be 'dictionary' or 'llm'")

    def as_dict(self) -> Dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


def _coerce(values: Dict[str, Any]) -> Dict[str, Any]:
    """Map the SCREAMING_CASE YAML keys onto ``Config`` fields with validation."""
    out: Dict[str, Any] = {}
    m = {
        "BRAND_NAME": ("brand_name", str),
        "BRAND_LOGO_PATH": ("brand_logo_path", str),
        "BRAND_ENABLED": ("brand_enabled", _as_bool),
        "BRAND_LOGO_WIDTH": ("brand_logo_width", _as_int),
        "BRAND_MARGIN_X": ("brand_margin_x", _as_int),
        "BRAND_MARGIN_Y": ("brand_margin_y", _as_int),
        "CAPTION_Y_RATIO": ("caption_y_ratio", _as_float),
        "CAPTION_MARGIN_X": ("caption_margin_x", _as_int),
        "CAPTION_MAX_LINES": ("caption_max_lines", _as_int),
        "CAPTION_FONT": ("caption_font", str),
        "CAPTION_TEXT_COLOR": ("caption_text_color", str),
        "CAPTION_OUTLINE_COLOR": ("caption_outline_color", str),
        "CAPTION_HIGHLIGHT_COLOR": ("caption_highlight_color", str),
        "WHISPER_MODEL": ("whisper_model", str),
        "GROQ_CHAT_MODEL": ("groq_chat_model", str),
        "EMOJI_MODE": ("emoji_mode", lambda v, n: str(v).strip().lower()),
        "EMOJI_MIN_INTERVAL_SEC": ("emoji_min_interval_sec", _as_float),
        "LANGUAGE": ("language", str),
        "MAX_CLIPS_PER_VIDEO": ("max_clips_per_video", _as_int),
        "CLIP_MIN_SEC": ("clip_min_sec", _as_float),
        "CLIP_MAX_SEC": ("clip_max_sec", _as_float),
        "SCHEDULE_TIMES": ("schedule_times", None),
        "DRY_RUN": ("dry_run", _as_bool),
        "PUBLISH_BACKEND": ("publish_backend", lambda v, n: str(v).strip().lower()),
        "YOUTUBE_DIRECT_UPLOAD": ("youtube_direct_upload", _as_bool),
        "RENDER_WIDTH": ("render_width", _as_int),
        "RENDER_HEIGHT": ("render_height", _as_int),
        "RENDER_CRF": ("render_crf", _as_int),
        "RENDER_PRESET": ("render_preset", str),
        # runtime-only values, still settable through config.yaml / overrides (also read from .env)
        "PUBLIC_BASE_URL": ("public_base_url", str),
        "GROQ_BASE_URL": ("groq_base_url", str),
        "BUFFER_API_URL": ("buffer_api_url", str),
        "HOST": ("host", str),
        "PORT": ("port", _as_int),
    }
    for key, value in values.items():
        if key not in m:
            continue
        attr, caster = m[key]
        if attr == "schedule_times":
            out[attr] = [_normalise_time(t) for t in _as_list(value, key)] or ["10:00"]
        elif caster is str:
            out[attr] = str(value)
        else:
            out[attr] = caster(value, key)  # type: ignore[operator]
    if not out.get("schedule_times"):
        out["schedule_times"] = ["10:00"]
    out["schedule_times"] = sorted(set(out["schedule_times"]))
    return out


def load_config(
    path: Optional[Path] = None,
    *,
    allow_placeholder: bool = False,
    overrides: Optional[Dict[str, Any]] = None,
    use_env: bool = True,
) -> Config:
    """Load ``config.yaml``.

    ``allow_placeholder=True`` keeps a placeholder brand name (used by the web UI to render its
    setup hint and by the tests); the pipeline itself calls :meth:`Config.assert_ready`.
    """
    path = Path(path) if path else REPO_ROOT / CONFIG_FILENAME
    values: Dict[str, Any] = dict(_DEFAULTS)
    if path.exists():
        values.update(load_yaml(path))
    else:
        # keep working with the documented defaults, but say so
        import logging

        logging.getLogger(__name__).warning(
            "config.yaml not found at %s - using built-in defaults", path
        )
    if use_env:  # PUBLIC_BASE_URL etc. may live in .env; overrides still win
        values.update(env_runtime_overrides())
    for key, value in (overrides or {}).items():
        if value is not None:
            values[key] = value
    return build_config(values, allow_placeholder=allow_placeholder, source_path=path.parent)


def build_config(
    values: Dict[str, Any], *, allow_placeholder: bool = False, source_path: Optional[Path] = None
) -> Config:
    cfg = Config(**_coerce(values))
    if source_path is not None:
        cfg.source_path = Path(source_path)
    if not allow_placeholder and cfg.is_brand_placeholder:
        cfg.assert_ready()
    return cfg
