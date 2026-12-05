"""Single-pass FFmpeg rendering: crop/scale, blur bars, captions, emoji overlays, branding.

Everything for one clip is done in **one** ffmpeg invocation:

1. ``-ss``/``-t`` trim (audio + video together, timestamps start at 0);
2. the 9:16 frame is built once - either a centre crop of the source or a blurred background
   plus the complete source frame on top;
3. colour-emoji PNGs are overlaid with ``enable='between(t,start,end)'`` and a frame-evaluated
   ``scale`` expression which reproduces the pop animation (60 % -> 110 % -> 100 %);
4. the Emoji-Drop ASS file is burned in with libass;
5. the logo/play badge and the brand name PNG are overlaid for the whole duration.
"""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from PIL import Image

from . import assets as assets_mod
from .captions import (
    EmojiDictionary,
    Phrase,
    build_ass,
    build_srt,
    emoji_block_top,
    emoji_size,
    group_phrases,
    assign_emojis,
)
from .config import Config
from .groq_client import GroqClient, Word
from .utils import LOGGER_NAME, ensure_dir, run_ffmpeg

FPS = 30
EMOJI_POP_SEC = 0.15


@dataclass
class RenderPlan:
    """Everything needed to render one clip."""

    out_dir: Path
    ass_path: Path
    srt_path: Path
    emoji_layers: List[Tuple[Path, float, float]] = field(default_factory=list)
    logo_path: Optional[Path] = None
    brand_text_path: Optional[Path] = None
    phrases: List[Phrase] = field(default_factory=list)
    font_name: str = ""

    def to_dict(self) -> Dict:
        return {
            "ass": self.ass_path.name,
            "srt": self.srt_path.name,
            "font": self.font_name,
            "emoji": [
                {"file": p.name, "start": round(s, 3), "end": round(e, 3)} for p, s, e in self.emoji_layers
            ],
            "logo": self.logo_path.name if self.logo_path else None,
            "brand_text": self.brand_text_path.name if self.brand_text_path else None,
            "phrases": [
                {"start": round(p.start, 3), "end": round(p.end, 3), "text": p.text, "emoji": p.emoji}
                for p in self.phrases
            ],
        }


# ---------------------------------------------------------------------------
# geometry
# ---------------------------------------------------------------------------
def frame_layout(cfg: Config, src_w: int, src_h: int) -> Dict[str, object]:
    """Decide between centre-crop and blurred-background letterbox for this source."""
    width, height = cfg.render_width, cfg.render_height
    target_aspect = width / height
    src_aspect = (src_w / src_h) if src_w and src_h else target_aspect
    mode = "crop" if src_aspect >= target_aspect - 1e-6 else "blur"
    return {"mode": mode, "width": width, "height": height, "src_aspect": src_aspect}


def _escape_filter_path(path: Path) -> str:
    text = path.as_posix()
    return text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _emoji_scale_expr(size: int, start: float) -> str:
    """Pop animation, relative to the emoji's own start time (the stream runs for the whole clip).

    60 % -> 110 % within ``EMOJI_POP_SEC`` (150 ms), then 110 % -> 100 % in 90 ms.
    """
    t = f"(t-{start:.3f})"
    grow = f"0.5*min(max({t},0)/{EMOJI_POP_SEC},1)"
    settle = f"0.1*min(max({t}-{EMOJI_POP_SEC},0)/0.09,1)"
    return f"trunc({size}*max(0.6,0.6+{grow}-{settle}))"


# ---------------------------------------------------------------------------
# plan building
# ---------------------------------------------------------------------------
def build_plan(
    *,
    words: Sequence[Word],
    clip_start: float,
    clip_end: float,
    cfg: Config,
    out_dir: Path,
    src_size: Tuple[int, int],
    dictionary: Optional[EmojiDictionary] = None,
    groq: Optional[GroqClient] = None,
    logger: Optional[logging.Logger] = None,
    logo: Optional[Path] = None,
    brand_text: Optional[Path] = None,
    font_name: Optional[str] = None,
) -> RenderPlan:
    logger = logger or logging.getLogger(LOGGER_NAME)
    out_dir = ensure_dir(Path(out_dir))
    dictionary = dictionary or EmojiDictionary.load()
    resolved_name, resolved_file = assets_mod.resolve_font(cfg)
    font_name = font_name or resolved_name
    font_file = resolved_file

    clip_words = [w for w in words if w.end > clip_start + 0.01 and w.start < clip_end - 0.01]
    phrases = group_phrases(clip_words, cfg, clip_start=clip_start)
    assign_emojis(phrases, cfg, dictionary, groq, logger=logger)

    ass_path = build_ass(phrases, cfg, out_dir / "captions.ass", font_file=font_file)
    srt_path = build_srt(phrases, out_dir / "captions.srt")

    layers: List[Tuple[Path, float, float]] = []
    if phrases and any(p.emoji for p in phrases):
        size = emoji_size(cfg)
        emoji_dir = cfg.source_path / "assets" / "emoji"
        for phrase in phrases:
            if not phrase.emoji:
                continue
            try:
                png = assets_mod.render_emoji_png(phrase.emoji, size, emoji_dir)
            except Exception as exc:  # missing emoji font etc. - captions still work
                logger.warning("Emoji %s could not be rendered (%s) - skipped", phrase.emoji, exc)
                continue
            layers.append((png, phrase.emoji_start, min(phrase.emoji_end, clip_end - clip_start)))

    return RenderPlan(
        out_dir=out_dir,
        ass_path=ass_path,
        srt_path=srt_path,
        emoji_layers=layers,
        logo_path=logo,
        brand_text_path=brand_text,
        phrases=phrases,
        font_name=font_name,
    )


def brand_overlay_inputs(
    cfg: Config, *, out_dir: Path, logger: Optional[logging.Logger] = None
) -> Tuple[Optional[Path], Optional[Path], int]:
    """Create (or reuse) the logo PNG and the rendered brand-name PNG."""
    logger = logger or logging.getLogger(LOGGER_NAME)
    if not cfg.brand_enabled:
        return None, None, 0
    logo = assets_mod.ensure_logo(cfg, logger=logger)
    logo_w = max(16, cfg.brand_logo_width)
    logo_h = logo_w
    if logo is not None:
        try:
            with Image.open(logo) as img:
                logo_h = int(round(logo_w * img.height / max(1, img.width)))
        except Exception:  # pragma: no cover
            logo_h = logo_w

    max_text_w = max(120, cfg.render_width - 2 * cfg.brand_margin_x - logo_w - 24)
    text_png: Optional[Path] = None
    try:
        font_file = assets_mod.find_font_file(assets_mod.FONT_CANDIDATES["brand"], cfg)
        size = int(round(cfg.brand_logo_width * 0.62))
        while size > 14:
            candidate = out_dir / f"brand_text_{size}.png"
            path = assets_mod.render_brand_text_png(cfg.brand_name, cfg, candidate, font_file=font_file, size=size)
            with Image.open(path) as img:
                if img.width <= max_text_w:
                    text_png = path
                    break
                width = img.width
            size = max(14, int(size * max_text_w / max(1, width)))
        if text_png is None:
            text_png = candidate
    except Exception as exc:
        logger.warning("Brand text could not be rendered (%s) - showing the logo only", exc)

    if logo is None and text_png is None:
        try:
            glyph = out_dir / "brand_play_glyph.png"
            assets_mod.render_play_glyph_png(glyph, cfg)
            logo = glyph
        except Exception:  # pragma: no cover
            pass
    return logo, text_png, logo_h


# ---------------------------------------------------------------------------
# filter graph
# ---------------------------------------------------------------------------
def build_command(
    *,
    source: Path,
    plan: RenderPlan,
    cfg: Config,
    out_path: Path,
    start: float,
    duration: float,
    src_size: Tuple[int, int],
    has_audio: bool,
    fonts_dir: Optional[Path] = None,
) -> List[str]:
    layout = frame_layout(cfg, *src_size)
    width, height = cfg.render_width, cfg.render_height
    parts: List[str] = []
    inputs: List[List[str]] = []

    # --- base frame -------------------------------------------------------
    if layout["mode"] == "crop":
        parts.append(
            f"[0:v]fps={FPS},scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},setsar=1[v0]"
        )
    else:
        parts.append(
            f"[0:v]fps={FPS},split=2[base][fg];"
            f"[base]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},gblur=sigma=30,eq=brightness=-0.08:saturation=0.85[bg];"
            f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease,setsar=1[fgc];"
            f"[bg][fgc]overlay=(W-w)/2:(H-h)/2[v0]"
        )

    last = "v0"
    index = 1  # input 0 is the source video
    # --- emoji overlays ---------------------------------------------------
    if plan.emoji_layers:
        size = emoji_size(cfg)
        top = emoji_block_top(cfg, size)
        for nth, (png, emoji_start, emoji_end) in enumerate(plan.emoji_layers):
            # the looped PNG runs for the whole clip so its timestamps match the main video;
            # `enable` decides when it is actually painted
            inputs.append(
                ["-loop", "1", "-framerate", str(FPS), "-t", f"{duration:.3f}", "-i", str(png)]
            )
            label = f"e{nth}"
            parts.append(
                f"[{index}:v]format=rgba,"
                f"scale=w='{_emoji_scale_expr(size, emoji_start)}':h=-1:eval=frame[{label}];"
                f"[{last}][{label}]overlay=x=(W-w)/2:y={top}:"
                f"enable='between(t,{emoji_start:.3f},{emoji_end:.3f})':eof_action=pass,"
                f"format=yuv420p[v{index}]"
            )
            last = f"v{index}"
            index += 1

    # --- burned-in captions ----------------------------------------------
    # libass reads captions.ass relative to the ffmpeg working directory (set by the caller)
    ass_opts = f"filename={plan.ass_path.name}"
    if fonts_dir is not None:
        ass_opts += f":fontsdir={_escape_filter_path(fonts_dir)}"
    parts.append(f"[{last}]ass={ass_opts}[vsub]")
    last = "vsub"

    # --- branding (whole duration) ---------------------------------------
    if cfg.brand_enabled and (plan.logo_path or plan.brand_text_path):
        x = cfg.brand_margin_x
        y = cfg.brand_margin_y
        if plan.logo_path is not None:
            inputs.append(
                ["-loop", "1", "-framerate", str(FPS), "-t", f"{duration:.3f}", "-i", str(plan.logo_path)]
            )
            parts.append(f"[{index}:v]scale={cfg.brand_logo_width}:-1,format=rgba[logo]")
            parts.append(f"[{last}][logo]overlay=x={x}:y={y}:eof_action=pass[blogo]")
            last = "blogo"
            index += 1
            text_x = x + cfg.brand_logo_width + 18
        else:
            text_x = x
        if plan.brand_text_path is not None:
            inputs.append(
                ["-loop", "1", "-framerate", str(FPS), "-t", f"{duration:.3f}", "-i", str(plan.brand_text_path)]
            )
            parts.append(f"[{index}:v]format=rgba[brandtext]")
            parts.append(
                f"[{last}][brandtext]overlay=x={text_x}:y={y + 4}:eof_action=pass[brand]"
            )
            last = "brand"
            index += 1

    parts.append(f"[{last}]format=yuv420p[vout]")

    # --- audio ------------------------------------------------------------
    audio_args: List[str]
    if has_audio:
        audio_args = ["-map", "0:a:0", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2"]
    else:
        inputs.append(["-f", "lavfi", "-t", f"{duration:.3f}", "-i", "anullsrc=r=44100:cl=stereo"])
        audio_args = ["-map", f"{index}:a", "-c:a", "aac", "-b:a", "128k"]
        index += 1

    cmd: List[str] = ["-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(source)]
    for extra in inputs:
        cmd.extend(extra)
    cmd += ["-filter_complex", ";".join(parts), "-map", "[vout]", *audio_args]
    cmd += [
        "-c:v", "libx264",
        "-preset", str(cfg.render_preset),
        "-crf", str(cfg.render_crf),
        "-pix_fmt", "yuv420p",
        "-profile:v", "high",
        "-level", "4.2",
        "-r", str(FPS),
        "-movflags", "+faststart",
        "-shortest",
        str(out_path),
    ]
    return cmd


def prepare_fonts_dir(cfg: Config, font_file: Optional[Path], work_dir: Path) -> Optional[Path]:
    """Stage the caption font (+ fallback) so ``ass=…:fontsdir=…`` resolves it everywhere."""
    fonts_dir = assets_mod.fonts_for_ass(cfg, ensure_dir(Path(work_dir)))
    if fonts_dir is None and font_file is not None and Path(font_file).exists():
        try:
            target = ensure_dir(Path(work_dir)) / Path(font_file).name
            if not target.exists():
                shutil.copy2(font_file, target)
            fonts_dir = target.parent
        except OSError:  # pragma: no cover
            fonts_dir = None
    return fonts_dir


def render_clip(
    *,
    source: Path,
    plan: RenderPlan,
    cfg: Config,
    out_path: Path,
    start: float,
    end: float,
    src_size: Tuple[int, int],
    has_audio: bool = True,
    font_file: Optional[Path] = None,
    logger: Optional[logging.Logger] = None,
) -> Path:
    """Render one clip in a single ffmpeg pass."""
    logger = logger or logging.getLogger(LOGGER_NAME)
    out_path = Path(out_path)
    ensure_dir(out_path.parent)
    duration = max(0.5, end - start)
    fonts_dir = prepare_fonts_dir(cfg, font_file, plan.out_dir / "fonts")
    cmd = build_command(
        source=source,
        plan=plan,
        cfg=cfg,
        out_path=out_path,
        start=start,
        duration=duration,
        src_size=src_size,
        has_audio=has_audio,
        fonts_dir=fonts_dir,
    )
    logger.info(
        "Rendering %s (%.1fs, font=%s) with %d emoji overlay(s)",
        out_path.name, duration, plan.font_name, len(plan.emoji_layers),
    )
    run_ffmpeg(cmd, logger=logger, cwd=plan.out_dir)
    (plan.out_dir / "plan.json").write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2), "utf-8")
    return out_path


def self_test_source(path: Path, *, seconds: float = 10.0, size: str = "1920x1080") -> Path:
    """Create a deterministic lavfi test video (used by the tests and ``--self-test``)."""
    path = Path(path)
    ensure_dir(path.parent)
    run_ffmpeg(
        [
            "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-shortest", str(path),
        ]
    )
    return path
