"""Emoji-Drop captions: phrase grouping, emoji assignment and ASS/SRT generation.

Layout rules (see README):
* horizontally centred, block vertically centred on ``CAPTION_Y_RATIO`` of the frame height;
* ``CAPTION_MARGIN_X`` on both sides, never more than ``CAPTION_MAX_LINES`` lines;
* font size scales with the frame width, black outline + soft shadow;
* every phrase pops in (60 % -> 110 % -> 100 % in ~150 ms) with a short fade;
* the word being spoken is highlighted in ``CAPTION_HIGHLIGHT_COLOR``;
* at most one emoji per phrase, spaced by ``EMOJI_MIN_INTERVAL_SEC``.

Colour emoji are *not* written into the ASS text: libass renders them through HarfBuzz but the
COLRv1/CBDT bitmaps are usually skipped by the ffmpeg/libass build on a VPS (verified on
ffmpeg 9.0: the glyph comes out as an empty/duplicated placeholder).  Instead the emoji PNGs are
composited with the ``overlay`` filter - see :mod:`clippedai.render`.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from .config import Config, hex_to_ass
from .groq_client import GroqClient, Word
from .llm import llm_emoji
from .utils import LOGGER_NAME, clean_word, format_ass_time, format_srt_time

EMOJI_GAP_PX = 24
POP_MS = 240
POP_STEP_MS = 150
FADE_IN_MS = 60
MAX_WORD_GAP_SEC = 0.8


# ---------------------------------------------------------------------------
# data model
# ---------------------------------------------------------------------------
@dataclass
class CaptionWord:
    text: str
    start: float  # relative to the clip
    end: float
    keyword_emoji: Optional[str] = None


@dataclass
class Phrase:
    words: List[CaptionWord] = field(default_factory=list)
    emoji: Optional[str] = None
    emoji_start: float = 0.0
    emoji_end: float = 0.0

    @property
    def start(self) -> float:
        return self.words[0].start if self.words else 0.0

    @property
    def end(self) -> float:
        return self.words[-1].end if self.words else 0.0

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


# ---------------------------------------------------------------------------
# emoji dictionary
# ---------------------------------------------------------------------------
def _fold(text: str) -> str:
    text = text.lower()
    for src, dst in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(src, dst)
    return re.sub(r"[^0-9a-z]+", "", text)


class EmojiDictionary:
    """Keyword -> emoji map with umlaut-tolerant matching."""

    def __init__(self, mapping: Optional[Dict[str, str]] = None) -> None:
        self.mapping = {k: v for k, v in (mapping or {}).items() if not k.startswith("_")}
        self._folded = {_fold(k): v for k, v in self.mapping.items() if _fold(k)}

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "EmojiDictionary":
        path = path or Path(__file__).with_name("emoji.json")
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:  # pragma: no cover - shipped file
            logging.getLogger(LOGGER_NAME).warning("Could not load emoji dictionary %s: %s", path, exc)
            return cls({})
        return cls(data.get("keywords", data))

    def __len__(self) -> int:
        return len(self._folded)

    def lookup_word(self, word: str) -> Optional[str]:
        folded = _fold(word)
        if not folded:
            return None
        if folded in self._folded:
            return self._folded[folded]
        # German compounds: "Gelddrucker" -> "geld"; only for keywords of 4+ chars
        for keyword, emoji in self._folded.items():
            if len(keyword) >= 4 and keyword in folded:
                return emoji
        return None

    def lookup(self, phrase: str) -> Optional[str]:
        for raw in re.split(r"[^\wÄÖÜäöüß-]+", phrase or ""):
            if not raw:
                continue
            hit = self.lookup_word(raw)
            if hit:
                return hit
        return None


# ---------------------------------------------------------------------------
# phrase building
# ---------------------------------------------------------------------------
def _ends_sentence(word: str) -> bool:
    return bool(re.search(r"[.!?…]$", word or ""))


def group_phrases(
    words: Sequence[Word],
    cfg: Config,
    *,
    clip_start: float = 0.0,
    max_words: int = 4,
    min_words: int = 2,
) -> List[Phrase]:
    """Group clip words into phrases of 2-4 words that fit the caption width."""
    font_size = caption_font_size(cfg)
    usable = cfg.render_width - 2 * cfg.caption_margin_x
    max_chars = max(8, int(usable / (font_size * 0.60))) * cfg.caption_max_lines

    phrases: List[Phrase] = []
    pending: List[CaptionWord] = []

    def flush() -> None:
        nonlocal pending
        if not pending:
            return
        # split an over-long run into chunks that respect the character budget
        chunk: List[CaptionWord] = []
        for word in pending:
            candidate = chunk + [word]
            if len(candidate) > max_words or len(" ".join(w.text for w in candidate)) > max_chars:
                if chunk:
                    phrases.append(Phrase(words=chunk))
                chunk = [word]
            else:
                chunk = candidate
        if chunk:
            phrases.append(Phrase(words=chunk))
        pending = []

    for word in words:
        text = clean_word(word.word)
        if not text:
            continue
        start = max(0.0, word.start - clip_start)
        end = max(start + 0.05, word.end - clip_start)
        item = CaptionWord(text, start, end)
        if pending:
            gap = item.start - pending[-1].end
            if gap > MAX_WORD_GAP_SEC or len(pending) >= max_words:
                flush()
            elif len(pending) >= min_words and _ends_sentence(pending[-1].text):
                flush()
        pending.append(item)
        if len(pending) >= max_words:
            flush()
    flush()

    # merge a trailing 1-word phrase into its predecessor when that stays within limits
    merged: List[Phrase] = []
    for phrase in phrases:
        if (
            merged
            and len(phrase.words) < min_words
            and len(merged[-1].words) + len(phrase.words) <= max_words
            and len(merged[-1].text) + len(phrase.text) + 1 <= max_chars
        ):
            merged[-1].words.extend(phrase.words)
        else:
            merged.append(phrase)
    return merged


def caption_font_size(cfg: Config) -> int:
    """Font size scaled to the frame width (92 px at 1080 px wide)."""
    return int(round(cfg.render_width * 0.085))


def assign_emojis(
    phrases: List[Phrase],
    cfg: Config,
    dictionary: EmojiDictionary,
    groq: Optional[GroqClient] = None,
    *,
    logger: Optional[logging.Logger] = None,
) -> None:
    """Attach at most one emoji per phrase, respecting ``EMOJI_MIN_INTERVAL_SEC``."""
    logger = logger or logging.getLogger(LOGGER_NAME)
    last_emoji_end = -1e9
    used = 0
    for phrase in phrases:
        candidate: Optional[str] = None
        if cfg.emoji_mode == "llm":
            candidate = llm_emoji(groq, phrase.text, logger=logger)
            if candidate is None:  # invalid JSON / no answer -> dictionary fallback
                candidate = dictionary.lookup(phrase.text)
        else:
            candidate = dictionary.lookup(phrase.text)

        if not candidate:
            continue
        if phrase.start - last_emoji_end < cfg.emoji_min_interval_sec:
            logger.debug("Emoji %s skipped for %r (min interval)", candidate, phrase.text)
            continue
        phrase.emoji = candidate
        phrase.emoji_start = phrase.start
        # the emoji lives as long as the phrase, but keeps the minimum spacing
        phrase.emoji_end = max(phrase.end, phrase.start + 0.5)
        last_emoji_end = phrase.emoji_end
        used += 1
    logger.info("Emoji-Drop: %d emoji on %d phrases (mode=%s)", used, len(phrases), cfg.emoji_mode)


# ---------------------------------------------------------------------------
# ASS generation
# ---------------------------------------------------------------------------
def _load_measure_font(font_file: Optional[Path], size: int):
    if font_file is None:
        return None
    try:
        from PIL import ImageFont

        return ImageFont.truetype(str(font_file), size)
    except Exception:  # pragma: no cover - PIL missing / odd font
        return None


def measure_width(font, text: str, spacing: float = 1.5) -> float:
    """Pixel width of ``text`` for an already loaded PIL font (mirrors libass ``Spacing``)."""
    if font is None:
        return len(text) * 0.60 * 40  # crude fallback
    try:
        return float(font.getlength(text)) + spacing * max(0, len(text) - 1)
    except Exception:  # pragma: no cover
        return len(text) * 0.60 * 40


def wrap_measured(tokens: List[str], font, max_width: float, spacing: float = 1.5) -> List[List[str]]:
    """Greedy wrap using real font metrics; returns lines of word tokens."""
    space = measure_width(font, " ", spacing) if font is not None else 20.0
    lines: List[List[str]] = []
    current: List[str] = []
    width = 0.0
    for token in tokens:
        w = measure_width(font, token, spacing)
        add = w if not current else w + space
        if current and width + add > max_width:
            lines.append(current)
            current, width = [token], w
        else:
            current.append(token)
            width += add
    if current:
        lines.append(current)
    return lines


def fit_phrase(
    phrase: "Phrase",
    cfg: Config,
    font_file: Optional[Path] = None,
    *,
    max_width: Optional[float] = None,
) -> tuple:
    """Return ``(font_size, lines)`` honouring ``CAPTION_MAX_LINES`` and the side margins.

    Line breaks are written explicitly (``\\N``): relying on libass auto-wrap made the
    rendered text wider than the frame during development.
    """
    base = caption_font_size(cfg)
    usable = max_width if max_width is not None else cfg.render_width - 2 * cfg.caption_margin_x
    tokens = phrase.text.split()
    if not tokens:
        return base, []
    size = base
    lines: List[List[str]] = [tokens]
    for _ in range(7):
        font = _load_measure_font(font_file, size)
        lines = wrap_measured(tokens, font, usable)
        widest = max((measure_width(font, " ".join(line)) for line in lines), default=0.0)
        if len(lines) <= cfg.caption_max_lines and (font is None or widest <= usable):
            break
        if size <= int(base * 0.6):
            break
        size = max(int(base * 0.6), int(round(size * 0.93)))
    if len(lines) > cfg.caption_max_lines:  # very long phrase - force-fit the allowed lines
        keep = max(1, cfg.caption_max_lines)
        head = lines[: keep - 1]
        tail = [w for line in lines[keep - 1 :] for w in line]
        lines = head + [tail]
    return size, lines


ASS_HEADER = """[Script Info]
; Generated by ClippedAI
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font},{font_size},{text_colour},{text_colour},{outline_colour},&H64000000,-1,0,0,0,100,100,1.5,0,1,{outline},{shadow},2,{margin_x},{margin_x},0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _pop_tags(phrase: Phrase) -> str:
    """Pop-in animation: 60 % -> 110 % -> 100 % within ~150 ms plus a quick fade."""
    return (
        f"\\fad({FADE_IN_MS},0)"
        f"\\fscx60\\fscy60"
        f"\\t(0,{POP_STEP_MS},\\fscx110\\fscy110)"
        f"\\t({POP_STEP_MS},{POP_MS},\\fscx100\\fscy100)"
    )


def _karaoke_text(
    phrase: Phrase,
    text_colour: str,
    highlight: str,
    wrapped: Optional[List[List[str]]] = None,
) -> str:
    """Per-word colour animation for the spoken word, with explicit ``\\N`` line breaks."""
    line_ends = set()
    if wrapped:
        index = 0
        for line in wrapped[:-1]:
            index += len(line)
            line_ends.add(index - 1)  # break after the word that closes the line
    parts: List[str] = []
    base = phrase.start
    for i, word in enumerate(phrase.words):
        rel_start = max(0, int(round((word.start - base) * 1000)))
        rel_end = max(rel_start + 40, int(round((word.end - base) * 1000)))
        tags = (
            f"\\c{text_colour}"
            f"\\t({rel_start},{rel_start + 10},\\c{highlight})"
            f"\\t({rel_end},{rel_end + 10},\\c{text_colour})"
        )
        suffix = "\\N" if i in line_ends else ""
        parts.append(f"{{{tags}}}{word.text}{suffix}")
    return " ".join(parts)


def build_ass(
    phrases: Sequence[Phrase],
    cfg: Config,
    path: Path,
    *,
    font_file: Optional[Path] = None,
    include_emoji: bool = False,
) -> Path:
    """Write the Emoji-Drop ASS file (colour emoji are overlaid separately, see render.py)."""
    font_size = caption_font_size(cfg)
    outline = max(3, int(round(font_size * 0.075)))
    shadow = max(2, int(round(font_size * 0.05)))
    text_colour = hex_to_ass(cfg.caption_text_color)
    outline_colour = hex_to_ass(cfg.caption_outline_color)
    highlight = hex_to_ass(cfg.caption_highlight_color)
    line_height = font_size * 1.16
    usable = cfg.render_width - 2 * cfg.caption_margin_x - 2 * outline

    header = ASS_HEADER.format(
        width=cfg.render_width,
        height=cfg.render_height,
        font=cfg.caption_font,
        font_size=font_size,
        text_colour=text_colour,
        outline_colour=outline_colour,
        outline=outline,
        shadow=shadow,
        margin_x=cfg.caption_margin_x,
    )
    lines_out: List[str] = [header]
    for phrase in phrases:
        if not phrase.words:
            continue
        size, wrapped = fit_phrase(phrase, cfg, font_file, max_width=usable)
        if not wrapped:
            continue
        block_height = len(wrapped) * line_height * (size / font_size)
        anchor_y = cfg.caption_y_ratio * cfg.render_height
        bottom_y = anchor_y + block_height / 2
        pos_y = int(round(min(cfg.render_height - 10, max(block_height, bottom_y))))

        tags = _pop_tags(phrase) + f"\\an2\\pos({cfg.render_width // 2},{pos_y})"
        if size != font_size:
            tags += f"\\fs{size}"
        body = _karaoke_text(phrase, text_colour, highlight, wrapped)
        if include_emoji and phrase.emoji:
            body = f"{phrase.emoji} {body}"
        lines_out.append(
            f"Dialogue: 0,{format_ass_time(phrase.start)},{format_ass_time(phrase.end)}"
            f",Caption,,0,0,0,,{{{tags}}}{body}\n"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines_out), encoding="utf-8")
    return path


def build_srt(phrases: Sequence[Phrase], path: Path) -> Path:
    """Plain SRT export (useful as a YouTube/Instagram caption file)."""
    out: List[str] = []
    for index, phrase in enumerate(phrases, 1):
        out.append(
            f"{index}\n{format_srt_time(phrase.start)} --> {format_srt_time(phrase.end)}\n{phrase.text}\n\n"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(out), encoding="utf-8")
    return path


def build_captions(
    words: Sequence[Word],
    cfg: Config,
    out_dir: Path,
    *,
    clip_start: float = 0.0,
    dictionary: Optional[EmojiDictionary] = None,
    groq: Optional[GroqClient] = None,
    logger: Optional[logging.Logger] = None,
    font_file: Optional[Path] = None,
) -> tuple:
    """Phrases + emoji + files. Returns ``(phrases, ass_path, srt_path)``."""
    dictionary = dictionary or EmojiDictionary.load()
    phrases = group_phrases(words, cfg, clip_start=clip_start)
    assign_emojis(phrases, cfg, dictionary, groq, logger=logger)
    ass_path = build_ass(phrases, cfg, out_dir / "captions.ass", font_file=font_file)
    srt_path = build_srt(phrases, out_dir / "captions.srt")
    return phrases, ass_path, srt_path


def emoji_events(phrases: Iterable[Phrase]) -> List[tuple]:
    """``(emoji, start, end)`` triples for the overlay filter."""
    return [(p.emoji, p.emoji_start, p.emoji_end) for p in phrases if p.emoji]


def emoji_size(cfg: Config) -> int:
    """Emoji PNG edge length in pixels."""
    return int(round(cfg.render_width * 0.135))


def emoji_block_top(cfg: Config, size: int) -> int:
    """Y coordinate for the emoji PNG, sitting right above the caption block."""
    anchor = cfg.caption_y_ratio * cfg.render_height
    block = cfg.caption_max_lines * caption_font_size(cfg) * 1.16
    top = anchor - block / 2 - size - EMOJI_GAP_PX
    return int(max(cfg.brand_margin_y + cfg.brand_logo_width + 8, top))
