"""Brand logo generation, font resolution and colour emoji PNG rendering.

Colour emoji: libass (ffmpeg) cannot reliably paint Noto Color Emoji's bitmap/COLR glyphs, so the
emoji are rasterised once with Pillow (``embedded_color=True``), cached in ``assets/emoji/`` and
composited by the FFmpeg ``overlay`` filter with ``enable='between(t,start,end)'``.
"""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import BRAND_FALLBACK_EMOJI, Config
from .utils import LOGGER_NAME, ffmpeg_binary

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

# Font candidates in order of preference.  "Montserrat Bold" falls back to "DejaVu Sans Bold".
FONT_CANDIDATES: Dict[str, Tuple[str, ...]] = {
    "caption": (
        "Montserrat Bold",
        "Montserrat Extra Bold",
        "DejaVu Sans Bold",
        "DejaVu Sans",
    ),
    "brand": ("Montserrat Extra Bold", "Montserrat Bold", "DejaVu Sans Bold", "DejaVu Sans"),
}
EMOJI_FONT_CANDIDATES = (
    "NotoColorEmoji.ttf",
    "NotoColorEmoji_WindowsCompatible.ttf",
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
)

#: Noto Color Emoji is a bitmap font: Pillow only accepts these pixel sizes.
EMOJI_FONT_SIZES = (109, 128, 136, 160, 192, 256)


def _font_search_dirs(cfg: Optional[Config] = None) -> List[Path]:
    dirs = [ASSETS_DIR]
    for candidate in (
        Path.home() / ".fonts",
        Path("/usr/share/fonts"),
        Path("/usr/share/fonts/truetype"),
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/truetype/msttcorefonts"),
        Path("/Library/Fonts"),
        Path("C:/Windows/Fonts"),
    ):
        if candidate.exists():
            dirs.append(candidate)
    if cfg is not None:
        dirs.insert(0, cfg.font_dir)
        dirs.insert(0, cfg.source_path / "assets")
    return dirs


def find_font_file(names: Tuple[str, ...], cfg: Optional[Config] = None) -> Optional[Path]:
    """Find a font file for one of ``names`` (space-insensitive, case-insensitive)."""
    targets = []
    for name in names:
        compact = re.sub(r"[^a-z0-9]", "", name.lower())
        targets.append((name, compact))
    for directory in _font_search_dirs(cfg):
        if not directory.exists():
            continue
        try:
            files = sorted(directory.rglob("*"))
        except OSError:  # pragma: no cover
            continue
        for file in files:
            if not file.is_file() or file.suffix.lower() not in (".ttf", ".otf", ".ttc"):
                continue
            stem = re.sub(r"[^a-z0-9]", "", file.stem.lower())
            for _name, compact in targets:
                if compact and (stem == compact or compact in stem):
                    return file
    return None


def font_family_names(path: Path) -> List[str]:
    """Family names libass/fontconfig will accept for ``path`` (primary first).

    libass resolves ``Style: Fontname`` through fontconfig, which matches "Family Style"
    (e.g. "Montserrat Extra Bold", "DejaVu Sans Bold") as well as the bare family.  The
    bare family of a weights-only file such as Montserrat Extra Bold does *not* reliably
    resolve, so the combined name is returned first.
    """
    names: List[str] = []
    try:
        from PIL import ImageFont

        family, style = ImageFont.truetype(str(path), 32).getname()
        style = (style or "").strip()
        if family and style and style.lower() not in ("regular", "book", "normal"):
            names.append(f"{family} {style}")
        if family:
            names.append(family)
    except Exception:  # pragma: no cover - PIL missing or odd font
        pass
    stem = path.stem.replace("_", " ")
    for candidate in (stem, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem)):
        if candidate not in names:
            names.append(candidate)
    return names


def resolve_font(cfg: Config, kind: str = "caption", install: bool = True) -> Tuple[str, Optional[Path]]:
    """Return ``(ass_font_name, font_file)`` for the caption/brand font chain."""
    chain = FONT_CANDIDATES.get(kind, FONT_CANDIDATES["caption"])
    chosen: Optional[Path] = None
    for name in chain:
        chosen = find_font_file((name,), cfg)
        if chosen is not None:
            break
    if chosen is None:
        return chain[-1], None
    names = font_family_names(chosen)
    return (names[0] if names else chain[0]), chosen


def resolve_font_name(name_chain: Tuple[str, ...], cfg: Config, install: bool = True) -> str:
    """Resolve the first available family name of ``name_chain`` (fallback: last entry)."""
    for name in name_chain:
        path = find_font_file((name,), cfg)
        if path is not None:
            names = font_family_names(path)
            return names[0] if names else name
    return name_chain[-1]


def fonts_for_ass(cfg: Config, target_dir: Path) -> Optional[Path]:
    """Copy caption + fallback fonts into ``target_dir`` so libass finds them via ``fontsdir``."""
    target_dir = Path(target_dir)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError:  # pragma: no cover
        return None
    copied = 0
    for name in FONT_CANDIDATES["caption"]:
        path = find_font_file((name,), cfg)
        if path is None:
            continue
        dest = target_dir / path.name
        try:
            if not dest.exists():
                dest.write_bytes(path.read_bytes())
            copied += 1
        except OSError:  # pragma: no cover
            continue
        if copied >= 2:  # primary + fallback is enough
            break
    return target_dir if copied else None


# ---------------------------------------------------------------------------
# brand logo
# ---------------------------------------------------------------------------
def _generic_play_svg(size: int = 256) -> str:
    """A neutral, self-drawn play badge - deliberately *not* the YouTube logo."""
    r = size // 2
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}">
  <circle cx="{r}" cy="{r}" r="{r - 6}" fill="#E8212B"/>
  <circle cx="{r}" cy="{r}" r="{r - 6}" fill="none" stroke="#FFFFFF" stroke-width="7" stroke-opacity="0.92"/>
  <path d="M {int(size*0.40)} {int(size*0.30)} L {int(size*0.74)} {r} L {int(size*0.40)} {int(size*0.70)} Z"
        fill="#FFFFFF" stroke="#FFFFFF" stroke-width="6" stroke-linejoin="round"/>
</svg>
"""


def write_brand_svg(path: Path, size: int = 256) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_generic_play_svg(size), encoding="utf-8")
    return path


def _encode_png(rgba, path: Path) -> Path:
    rgba.save(path, "PNG")
    return path


def _encode_png_ffmpeg(rgba, path: Path) -> Path:
    """Last-resort PNG encoder when Pillow is unavailable (uses ffmpeg on stdin)."""
    import subprocess as sp

    width, height = rgba.size
    raw = rgba.convert("RGBA").tobytes()
    proc = sp.run(
        [ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo",
         "-pix_fmt", "rgba", "-s", f"{width}x{height}", "-i", "-", "-frames:v", "1", str(path)],
        input=raw,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"could not encode PNG: {proc.stderr.decode()[:200]}")
    return path


def _play_badge_rgba(size: int):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    inset = max(2, size // 32)
    draw.ellipse([inset, inset, size - inset, size - inset], fill=(232, 33, 43, 255))
    ring = max(2, size // 28)
    draw.ellipse(
        [inset + ring // 2, inset + ring // 2, size - inset - ring // 2, size - inset - ring // 2],
        outline=(255, 255, 255, 235),
        width=ring,
    )
    draw.polygon(
        [
            (int(size * 0.40), int(size * 0.30)),
            (int(size * 0.74), size // 2),
            (int(size * 0.40), int(size * 0.70)),
        ],
        fill=(255, 255, 255, 255),
    )
    return img


def _rasterize_svg(svg: Path, out: Path, size: int = 256) -> bool:
    """SVG -> PNG via CairoSVG, then rsvg-convert, then Inkscape."""
    try:  # pragma: no cover - depends on system libs
        import cairosvg

        cairosvg.svg2png(url=str(svg), write_to=str(out), output_width=size, output_height=size)
        if out.exists():
            return True
    except Exception:
        pass
    for binary in ("rsvg-convert", "inkscape"):
        try:  # pragma: no cover
            args = (
                [binary, "-w", str(size), "-h", str(size), "-o", str(out), str(svg)]
                if binary == "rsvg-convert"
                else [binary, str(svg), "--export-type=png", f"--export-filename={out}",
                      "-w", str(size), "-h", str(size)]
            )
            res = subprocess.run(args, capture_output=True, timeout=60)
            if res.returncode == 0 and out.exists():
                return True
        except (FileNotFoundError, subprocess.SubprocessError):
            continue
    return False


def ensure_logo(cfg: Config, *, logger: Optional[logging.Logger] = None) -> Optional[Path]:
    """Return a usable logo PNG, creating it from ``assets/logo.svg`` (or drawing one)."""
    logger = logger or logging.getLogger(LOGGER_NAME)
    logo = cfg.logo_path
    if logo.exists() and logo.stat().st_size > 0:
        return logo
    svg = logo.with_suffix(".svg")
    if not svg.exists():
        write_brand_svg(svg)
        logger.info("Created default brand logo source %s", svg.name)
    if _rasterize_svg(svg, logo):
        logger.info("Rendered brand logo %s from %s", logo.name, svg.name)
        return logo
    try:
        _encode_png(_play_badge_rgba(256), logo)
        logger.info("CairoSVG unavailable - drew the default play badge with Pillow (%s)", logo.name)
        return logo
    except Exception as exc:  # pragma: no cover
        logger.warning("Could not create %s (%s) - falling back to a text play glyph", logo, exc)
        return None


def ensure_brand_assets(cfg: Config, *, logger: Optional[logging.Logger] = None) -> Dict[str, Optional[Path]]:
    """Prepare the logo PNG (transparent) used by the branding overlay."""
    logger = logger or logging.getLogger(LOGGER_NAME)
    out: Dict[str, Optional[Path]] = {"logo": None}
    if not cfg.brand_enabled:
        return out
    logo = ensure_logo(cfg, logger=logger)
    out["logo"] = logo
    return out


# ---------------------------------------------------------------------------
# colour emoji PNGs
# ---------------------------------------------------------------------------
def find_emoji_font(cfg: Optional[Config] = None) -> Optional[Path]:
    for candidate in EMOJI_FONT_CANDIDATES:
        path = Path(candidate)
        if path.is_absolute() and path.exists():
            return path
        for directory in _font_search_dirs(cfg):
            guess = directory / candidate
            if guess.exists():
                return guess
    return None


def _load_emoji_font(font_path: Path, target: int):
    """Noto Color Emoji only accepts its native bitmap sizes - pick the closest that loads."""
    from PIL import ImageFont

    candidates = sorted(
        set(EMOJI_FONT_SIZES) | set(range(96, 161, 2)), key=lambda s: abs(s - target)
    )
    last_error: Optional[Exception] = None
    for size in candidates:
        try:
            return ImageFont.truetype(str(font_path), size), size
        except OSError as exc:
            last_error = exc
    raise RuntimeError(f"No usable pixel size for {font_path.name}: {last_error}")


def render_emoji_png(
    emoji: str,
    size: int,
    out_dir: Path,
    *,
    font_path: Optional[Path] = None,
) -> Path:
    """Rasterise one colour emoji to a transparent PNG (cached by codepoint + size)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    codepoints = "-".join(f"{ord(ch):x}" for ch in emoji if ch not in "\ufe0e\ufe0f")
    cache = out_dir / f"{codepoints or 'emoji'}_{size}.png"
    if cache.exists() and cache.stat().st_size > 0:
        return cache
    from PIL import Image, ImageDraw

    font_path = font_path or find_emoji_font()
    if font_path is None:
        raise RuntimeError(
            "Noto Color Emoji not found. Copy NotoColorEmoji.ttf into assets/ "
            "(see README: `apt install fonts-noto-color-emoji`) and retry."
        )
    font, native = _load_emoji_font(Path(font_path), max(size, 96))
    canvas = Image.new("RGBA", (native * 3, native * 3), (0, 0, 0, 0))
    ImageDraw.Draw(canvas).text((native // 2, native // 2), emoji, font=font, embedded_color=True)
    box = canvas.getbbox()
    if not box:
        raise RuntimeError(f"emoji {emoji!r} produced an empty image")
    glyph = canvas.crop(box)
    glyph = glyph.resize((size, size), Image.LANCZOS)
    square = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    square.paste(glyph, ((size - glyph.width) // 2, (size - glyph.height) // 2), glyph)
    square.save(cache, "PNG")
    return cache


def render_brand_text_png(
    text: str,
    cfg: Config,
    path: Path,
    *,
    font_file: Optional[Path] = None,
    size: Optional[int] = None,
) -> Path:
    """Brand name as a transparent PNG: white, bold, black outline (plus a soft shadow)."""
    from PIL import Image, ImageDraw, ImageFont

    if path.exists() and path.stat().st_size > 0:
        return path
    size = size or int(round(cfg.brand_logo_width * 0.62))
    font_file = font_file or find_font_file(FONT_CANDIDATES["brand"], cfg)
    if font_file is None:
        raise RuntimeError("No bold font found for the brand text (see README: fonts section)")
    font = ImageFont.truetype(str(font_file), size)
    stroke = max(3, size // 8)
    dummy = Image.new("RGBA", (10, 10))
    box = ImageDraw.Draw(dummy).textbbox((0, 0), text, font=font, stroke_width=stroke)
    pad = stroke + 8
    width = box[2] - box[0] + pad * 2
    height = box[3] - box[1] + pad * 2
    image = Image.new("RGBA", (width + pad, height + pad), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    # soft shadow
    draw.text((pad + 3, pad + 5), text, font=font, fill=(0, 0, 0, 110),
              stroke_width=stroke, stroke_fill=(0, 0, 0, 110))
    draw.text((pad, pad), text, font=font, fill=(255, 255, 255, 255),
              stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "PNG")
    return path


def render_play_glyph_png(path: Path, cfg: Config, size: Optional[int] = None) -> Path:
    """Text play glyph fallback (used when no logo PNG can be produced)."""
    font_file = find_font_file(("DejaVu Sans", "Symbola"), cfg)
    if font_file is None:
        raise RuntimeError("no font available for the play glyph")
    return render_brand_text_png(BRAND_FALLBACK_EMOJI, cfg, path, font_file=font_file,
                                 size=size or int(cfg.brand_logo_width * 0.9))
