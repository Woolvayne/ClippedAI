"""LLM steps via Groq: clip selection, per-clip German copy, and LLM emoji mode."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from .config import Config
from .groq_client import GroqClient, GroqError, Transcript
from .utils import LOGGER_NAME, split_sentences

MAX_TITLE_LEN = 60
HASHTAG_MIN, HASHTAG_MAX = 5, 8
PLATFORMS = ("tiktok", "instagram", "youtube_shorts")

DEFAULT_HASHTAGS = ["#shorts", "#fyp", "#viral", "#reels", "#deutschland"]
CTA = "Folge mir für mehr davon!"


# ---------------------------------------------------------------------------
# clip selection
# ---------------------------------------------------------------------------
@dataclass
class ClipPlan:
    start: float
    end: float
    title: str
    score: float
    reason: str = ""

    @property
    def duration(self) -> float:
        return self.end - self.start


def _fmt_transcript_for_selection(transcript: Transcript, max_chars: int = 24000) -> str:
    """Timestamped transcript in 10-second buckets - compact but lets the model pick times."""
    lines: List[str] = []
    bucket_start = 0.0
    bucket: List[str] = []
    for word in transcript.words:
        if word.start - bucket_start >= 10:
            lines.append(f"[{bucket_start:6.1f}-{word.start:6.1f}] " + " ".join(bucket))
            bucket_start = word.start
            bucket = []
        bucket.append(word.word)
    if bucket:
        lines.append(f"[{bucket_start:6.1f}-{transcript.words[-1].end:6.1f}] " + " ".join(bucket))
    text = "\n".join(lines)
    if len(text) > max_chars:  # keep the head and the tail - hooks often sit at the start
        head = text[: max_chars // 2]
        tail = text[-(max_chars // 2):]
        text = head + "\n…\n" + tail
    return text


CLIP_SYSTEM_PROMPT = (
    "You are a German short-form video editor. You pick the most engaging, self-contained "
    "moments from a transcript so they can be posted as vertical YouTube Shorts / TikTok / Reels.\n"
    "Rules:\n"
    "- Pick at most {max_clips} segments, best first.\n"
    "- Every segment must be between {min_sec} and {max_sec} seconds long and start/end on a sentence.\n"
    "- Segments must not overlap and must tell a complete thought (hook, payoff).\n"
    "- Do not pick intros, sponsor reads, subscribe requests or outros.\n"
    "- 'title' is a German hook, max 60 characters, no hashtags, no quotes.\n"
    "- 'score' is 0.0-1.0 (how likely the clip goes viral), 'reason' one short German sentence.\n"
    'Respond with JSON only: {{"clips": [{{"start": 12.5, "end": 42.0, "title": "…", '
    '"score": 0.87, "reason": "…"}}]}}'
)


def _coerce_clips(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, dict):
        raw = payload.get("clips") or payload.get("segments") or payload.get("results") or []
    elif isinstance(payload, list):
        raw = payload
    else:
        raw = []
    out: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("start"))
            end = float(item.get("end"))
        except (TypeError, ValueError):
            continue
        score = item.get("score", item.get("virality", 0.5))
        try:
            score = float(score)
        except (TypeError, ValueError):
            score = 0.5
        if score > 1.0:  # models sometimes answer 0-100
            score = score / 100.0
        out.append(
            {
                "start": max(0.0, start),
                "end": max(0.0, end),
                "title": str(item.get("title") or item.get("hook") or "").strip(),
                "score": min(1.0, max(0.0, score)),
                "reason": str(item.get("reason") or "").strip(),
            }
        )
    return out


def snap_to_words(
    transcript: Transcript,
    start: float,
    end: float,
    min_sec: float,
    max_sec: float,
    *,
    total_duration: Optional[float] = None,
) -> Optional[tuple]:
    """Snap ``start``/``end`` to word boundaries and clamp the duration into the allowed range."""
    words = transcript.words
    if not words:
        return None
    if end <= start:
        return None
    total = total_duration or words[-1].end

    first = next((w for w in words if w.start >= start - 0.35), words[0])
    snapped_start = max(0.0, min(first.start, total - 1.0))

    candidates = [w for w in words if w.end <= end + 0.35 and w.start >= snapped_start]
    if not candidates:
        return None
    snapped_end = candidates[-1].end

    if snapped_end - snapped_start > max_sec:
        limit = snapped_start + max_sec
        candidates = [w for w in words if snapped_start <= w.start < limit]
        if not candidates:
            return None
        snapped_end = min(candidates[-1].end, limit)

    if snapped_end - snapped_start < min_sec:
        limit = min(total, snapped_start + max_sec)
        extended = [w for w in words if snapped_start <= w.start < limit]
        if not extended:
            return None
        snapped_end = extended[-1].end
        if snapped_end - snapped_start < min_sec:
            return None  # not enough material left in the video

    return (round(snapped_start, 2), round(snapped_end, 2))


def heuristic_clips(transcript: Transcript, total: float, cfg: Config) -> List[ClipPlan]:
    """Deterministic fallback when the LLM fails: evenly spaced, word-aligned segments."""
    target = min(cfg.clip_max_sec, max(cfg.clip_min_sec, 35.0))
    plans: List[ClipPlan] = []
    cursor = 0.0
    index = 0
    while cursor + cfg.clip_min_sec < total and len(plans) < cfg.max_clips_per_video:
        snapped = snap_to_words(transcript, cursor, cursor + target, cfg.clip_min_sec, cfg.clip_max_sec, total_duration=total)
        if not snapped:
            break
        start, end = snapped
        text = transcript.text_between(start, end)
        title = " ".join(split_sentences(text)[:1])[:MAX_TITLE_LEN] or f"Clip {index + 1}"
        plans.append(ClipPlan(start, end, title, 0.5, "automatisch ausgewählt"))
        cursor = end + 2.0
        index += 1
    return plans


def select_clips(
    groq: Optional[GroqClient],
    transcript: Transcript,
    video_title: str,
    cfg: Config,
    *,
    total_duration: float,
    logger: Optional[logging.Logger] = None,
) -> List[ClipPlan]:
    """Ask the chat model for up to ``MAX_CLIPS_PER_VIDEO`` segments, validate, snap, de-overlap."""
    logger = logger or logging.getLogger(LOGGER_NAME)
    plans: List[ClipPlan] = []
    if groq is not None and transcript.words:
        system = CLIP_SYSTEM_PROMPT.format(
            max_clips=cfg.max_clips_per_video, min_sec=int(cfg.clip_min_sec), max_sec=int(cfg.clip_max_sec)
        )
        user = (
            f"Video title: {video_title}\n"
            f"Video duration: {total_duration:.1f}s\n"
            f"Language: {cfg.language}\n\nTranscript:\n{_fmt_transcript_for_selection(transcript)}"
        )
        try:
            payload = groq.chat_json(system, user, max_tokens=1500)
            raw = _coerce_clips(payload)
            logger.info("Groq proposed %d segments", len(raw))
        except (GroqError, ValueError) as exc:
            logger.warning("Clip selection via Groq failed (%s) - using heuristic selection", exc)
            raw = []
        for item in raw:
            snapped = snap_to_words(
                transcript, item["start"], item["end"], cfg.clip_min_sec, cfg.clip_max_sec,
                total_duration=total_duration,
            )
            if not snapped:
                logger.debug("Dropping segment %s: cannot snap to words", item)
                continue
            start, end = snapped
            plans.append(ClipPlan(start, end, item["title"], item["score"], item["reason"]))

    if not plans:
        plans = heuristic_clips(transcript, total_duration, cfg)

    # keep the best score, drop overlaps, cap the count
    plans.sort(key=lambda p: p.score, reverse=True)
    chosen: List[ClipPlan] = []
    for plan in plans:
        if len(chosen) >= cfg.max_clips_per_video:
            break
        if any(min(plan.end, o.end) - max(plan.start, o.start) > 1.0 for o in chosen):
            continue
        chosen.append(plan)
    chosen.sort(key=lambda p: p.start)
    logger.info("Selected %d clip(s): %s", len(chosen), ", ".join(f"{p.start:.0f}-{p.end:.0f}s" for p in chosen))
    return chosen


# ---------------------------------------------------------------------------
# copy generation
# ---------------------------------------------------------------------------
@dataclass
class ClipCopy:
    title: str
    description: str
    hashtags: List[str]
    post_text: Dict[str, str]
    source: str = "llm"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "description": self.description,
            "hashtags": self.hashtags,
            "post_text": self.post_text,
            "copy_source": self.source,
        }


COPY_SYSTEM_PROMPT = (
    "You write German social-media copy for vertical short videos (TikTok, Instagram Reels, "
    "YouTube Shorts). You answer with JSON only.\n"
    "Schema:\n"
    '{"title": "max 60 Zeichen, deutsch, neugierig machend, keine Hashtags",\n'
    ' "description": "2-3 Sätze plus ein klarer Call-to-Action",\n'
    ' "hashtags": ["#tag1", "…#tag5 bis #tag8, ohne Leerzeichen, mit #"],\n'
    ' "post_text": {"tiktok": "…", "instagram": "…", "youtube_shorts": "…"}}\n'
    "Rules: no lies, no clickbait that the clip does not deliver, German spelling, "
    "platform-appropriate length (TikTok short and punchy, Instagram slightly longer, "
    "YouTube Shorts with a question), max 3 emoji per text."
)


def _normalise_hashtags(raw: Any) -> List[str]:
    tags: List[str] = []
    items = raw if isinstance(raw, list) else re.split(r"[\s,]+", str(raw or ""))
    for item in items:
        if item is None:
            continue
        tag = str(item).strip().lstrip("#").replace(" ", "")
        tag = re.sub(r"[^\w\u00c0-\u024f]", "", tag)  # keep letters, digits, German umlauts
        if len(tag) < 2:
            continue
        tag = "#" + tag[:30]
        if tag.lower() not in (t.lower() for t in tags):
            tags.append(tag)
    if len(tags) < HASHTAG_MIN:
        for filler in DEFAULT_HASHTAGS:
            if len(tags) >= HASHTAG_MIN:
                break
            if filler.lower() not in (t.lower() for t in tags):
                tags.append(filler)
    return tags[:HASHTAG_MAX]


def _truncate_title(title: str) -> str:
    title = re.sub(r"\s+", " ", (title or "").strip().strip('"').strip("'"))
    title = title.replace("#", "").strip()
    if len(title) <= MAX_TITLE_LEN:
        return title
    cut = title[:MAX_TITLE_LEN].rsplit(" ", 1)[0].rstrip(" ,.;:-–")
    return cut or title[:MAX_TITLE_LEN]


def _ensure_cta(description: str) -> str:
    sentences = split_sentences(description)
    if len(sentences) < 2:
        sentences = (sentences + [CTA])[:2]
    lowered = description.lower()
    if not any(k in lowered for k in ("folge", "abonniere", "kommentier", "speicher", "teil", "like")):
        sentences = sentences[:3] + [CTA]
    return " ".join(sentences)


def _build_post_text(platform: str, title: str, description: str, hashtags: List[str]) -> str:
    tags = " ".join(hashtags)
    if platform == "tiktok":
        return f"{title}\n\n{description}\n\n{tags}"
    if platform == "instagram":
        return f"{title} ✨\n\n{description}\n\n{tags}"
    return f"{title}\n\n{description}\n\n{tags}\n\n#Shorts"


def template_copy(hook_title: str, clip_text: str, hashtags: Optional[Sequence[str]] = None) -> ClipCopy:
    """Never-fail fallback copy built from the clip title / transcript."""
    title = _truncate_title(hook_title) or _truncate_title(clip_text) or "Ein Moment, den du sehen musst"
    sentences = split_sentences(clip_text)
    summary = " ".join(sentences[:2])[:240] or title
    description = f"{summary} {CTA}".strip()
    tags = _normalise_hashtags(list(hashtags or []))
    post_text = {p: _build_post_text(p, title, description, tags) for p in PLATFORMS}
    return ClipCopy(title=title, description=description, hashtags=tags, post_text=post_text, source="template")


def generate_copy(
    groq: Optional[GroqClient],
    *,
    clip_text: str,
    hook_title: str,
    video_title: str,
    cfg: Config,
    logger: Optional[logging.Logger] = None,
) -> ClipCopy:
    """German title/description/hashtags/post texts, with validation and a template fallback."""
    logger = logger or logging.getLogger(LOGGER_NAME)
    if groq is not None and clip_text.strip():
        user = (
            f"Langvideo-Titel: {video_title}\n"
            f"Arbeitstitel des Clips: {hook_title}\n"
            f"Zielsprache: {cfg.language}\n\n"
            f"Transkript des Clips:\n{clip_text[:6000]}"
        )
        try:
            payload = groq.chat_json(COPY_SYSTEM_PROMPT, user, max_tokens=900)
            if isinstance(payload, list):
                payload = payload[0] if payload else {}
            if not isinstance(payload, dict):
                raise ValueError("copy is not a JSON object")
            title = _truncate_title(str(payload.get("title") or hook_title))
            description = _ensure_cta(str(payload.get("description") or "").strip())
            hashtags = _normalise_hashtags(payload.get("hashtags"))
            raw_posts = payload.get("post_text") or payload.get("posts") or {}
            if not isinstance(raw_posts, dict):
                raw_posts = {}
            post_text = {}
            for platform in PLATFORMS:
                text = str(raw_posts.get(platform) or "").strip()
                post_text[platform] = text or _build_post_text(platform, title, description, hashtags)
            if not title or not description:
                raise ValueError("empty title/description")
            return ClipCopy(title=title, description=description, hashtags=hashtags, post_text=post_text)
        except (GroqError, ValueError) as exc:
            logger.warning("Copy generation via Groq failed (%s) - using template copy", exc)
    return template_copy(hook_title, clip_text)


# ---------------------------------------------------------------------------
# LLM emoji mode
# ---------------------------------------------------------------------------
EMOJI_SYSTEM_PROMPT = (
    "You pick ONE emoji that best matches a short German subtitle phrase. "
    'Answer with JSON only: {"emoji": "🔥"} - exactly one emoji character, no text, no variation '
    'selectors, no skin tones. If nothing fits, answer {"emoji": ""}.'
)


def validate_single_emoji(value: Any) -> Optional[str]:
    """Return the emoji if ``value`` is exactly one emoji character, otherwise ``None``."""
    if not isinstance(value, str):
        return None
    text = unicodedata.normalize("NFC", value.strip())
    if not text:
        return None
    # strip variation selectors / joiners for the length check, keep the base character
    base = re.sub(r"[\ufe0e\ufe0f\u200d]", "", text)
    if len(base) != 1:
        return None
    code = ord(base)
    in_range = (
        0x1F300 <= code <= 0x1FAFF
        or 0x2600 <= code <= 0x27BF
        or 0x2B00 <= code <= 0x2BFF
        or code in (0x2049, 0x203C, 0x2122, 0x2139)
    )
    return text if in_range else None


def llm_emoji(groq: Optional[GroqClient], phrase: str, *, logger: Optional[logging.Logger] = None) -> Optional[str]:
    """Ask Groq for a single emoji; ``None`` means "fall back to the dictionary"."""
    logger = logger or logging.getLogger(LOGGER_NAME)
    if groq is None:
        return None
    try:
        payload = groq.chat_json(EMOJI_SYSTEM_PROMPT, f'Phrase: "{phrase}"', max_tokens=20)
        emoji = validate_single_emoji(payload.get("emoji") if isinstance(payload, dict) else payload)
        if emoji:
            return emoji
        logger.debug("LLM emoji answer rejected: %r", payload)
    except (GroqError, ValueError, AttributeError) as exc:
        logger.warning("LLM emoji failed (%s) - dictionary fallback", exc)
    return None
