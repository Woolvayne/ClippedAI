"""Input handling (URL / local file / blocked downloads) and LLM output validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from clippedai.groq_client import GroqError, extract_json
from clippedai.llm import (
    _normalise_hashtags,
    _truncate_title,
    generate_copy,
    select_clips,
    snap_to_words,
    validate_single_emoji,
)
from clippedai.source import InputError, is_youtube_url, resolve_source
from tests.conftest import FakeGroq, make_transcript


# ---------------------------------------------------------------------------
# input
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ",
        "https://youtube.com/shorts/abc123",
        "http://m.youtube.com/watch?v=x",
    ],
)
def test_youtube_urls_are_recognised(url):
    assert is_youtube_url(url)


def test_local_file_is_accepted(sample_video: Path, tmp_path: Path):
    source = resolve_source(str(sample_video), tmp_path / "work")
    assert source.kind == "file"
    assert source.path == sample_video
    assert source.duration > 5
    assert source.title


def test_missing_file_gives_clear_error(tmp_path: Path):
    with pytest.raises(InputError) as excinfo:
        resolve_source(str(tmp_path / "nope.mp4"), tmp_path / "work")
    assert "not found" in str(excinfo.value).lower()


def test_unsupported_suffix_is_rejected(tmp_path: Path):
    bad = tmp_path / "notes.txt"
    bad.write_text("hello")
    with pytest.raises(InputError):
        resolve_source(str(bad), tmp_path / "work")


def test_blocked_youtube_download_suggests_local_upload(tmp_path: Path):
    def blocked(url, work_dir, logger):
        # what the real downloader raises after a yt-dlp 403
        from clippedai.source import YTDLP_HELP

        raise InputError(
            "YouTube download failed. YouTube regularly blocks requests from server/VPS IPs "
            "(and this one appears to be blocked):\n    403 Forbidden\n\n" + YTDLP_HELP
        )

    with pytest.raises(InputError) as excinfo:
        resolve_source("https://www.youtube.com/watch?v=abc", tmp_path / "work", downloader=blocked)
    message = str(excinfo.value)
    assert "blocks requests from server/VPS IPs" in message
    assert "input/your-video.mp4" in message


def test_youtube_download_uses_downloader_and_metadata(tmp_path: Path, sample_video: Path):
    downloaded = tmp_path / "work" / "source.mp4"
    downloaded.parent.mkdir(parents=True)
    downloaded.write_bytes(sample_video.read_bytes())

    def fake_download(url, work_dir, logger):
        return downloaded, {"title": "Ein langes Video", "id": "abc123", "duration": 12.0,
                            "uploader": "Kanal"}

    source = resolve_source("https://youtu.be/abc123", tmp_path / "work", downloader=fake_download)
    assert source.kind == "youtube"
    assert source.title == "Ein langes Video"
    assert source.source_id == "abc123"
    assert source.duration == 12.0


# ---------------------------------------------------------------------------
# transcript / JSON helpers
# ---------------------------------------------------------------------------
def test_extract_json_handles_fences_and_prose():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Sure! {"a": 2} hope that helps') == {"a": 2}
    with pytest.raises(ValueError):
        extract_json("no json here")


# ---------------------------------------------------------------------------
# clip selection
# ---------------------------------------------------------------------------
def test_clip_selection_snaps_to_words_and_durations(cfg):
    transcript = make_transcript(12.0)
    plans = select_clips(FakeGroq(clip_count=2), transcript, "Titel", cfg, total_duration=12.0)
    assert plans
    word_starts = {w.start for w in transcript.words}
    word_ends = {w.end for w in transcript.words}
    for plan in plans:
        assert plan.start in word_starts
        assert plan.end in word_ends
        assert cfg.clip_min_sec - 0.01 <= plan.duration <= cfg.clip_max_sec + 0.01


def test_snap_to_words_clamps_duration():
    transcript = make_transcript(30.0)
    start, end = snap_to_words(transcript, 0.0, 200.0, 8, 12, total_duration=30.0)
    assert 8 - 0.01 <= end - start <= 12 + 0.01


def test_selection_falls_back_when_the_llm_returns_garbage(cfg):
    class Broken(FakeGroq):
        def chat_json(self, system, user, **kwargs):
            raise GroqError("model did not return valid JSON")

    plans = select_clips(Broken(), make_transcript(40.0), "Titel", cfg, total_duration=40.0)
    assert plans, "heuristic fallback must still produce clips"
    assert all(cfg.clip_min_sec - 0.5 <= p.duration <= cfg.clip_max_sec + 0.5 for p in plans)


def test_selection_drops_overlaps(cfg):
    class Overlapping(FakeGroq):
        def chat_json(self, system, user, **kwargs):
            return {"clips": [
                {"start": 0.0, "end": 9.0, "title": "A", "score": 0.9},
                {"start": 2.0, "end": 10.0, "title": "B", "score": 0.8},
                {"start": 10.5, "end": 20.0, "title": "C", "score": 0.7},
            ]}

    plans = select_clips(Overlapping(), make_transcript(24.0), "Titel", cfg, total_duration=24.0)
    for a, b in zip(plans, plans[1:]):
        assert min(a.end, b.end) - max(a.start, b.start) <= 1.0


# ---------------------------------------------------------------------------
# copy
# ---------------------------------------------------------------------------
def test_copy_generation_validates_and_fills_all_platforms(cfg):
    copy = generate_copy(FakeGroq(), clip_text="Geld verdienen ist einfach.", hook_title="Hook",
                         video_title="Langvideo", cfg=cfg)
    assert copy.source == "llm"
    assert len(copy.title) <= 60
    assert 5 <= len(copy.hashtags) <= 8
    assert all(h.startswith("#") and " " not in h for h in copy.hashtags)
    assert set(copy.post_text) == {"tiktok", "instagram", "youtube_shorts"}
    assert "folge" in copy.description.lower() or "!" in copy.description


def test_copy_falls_back_to_template_on_bad_json(cfg):
    copy = generate_copy(FakeGroq(invalid_copy=True), clip_text="Das ist der Beweis. Geld kommt nicht von allein.",
                         hook_title="Geld kommt nicht von allein", video_title="Langvideo", cfg=cfg)
    assert copy.source == "template"
    assert copy.title and len(copy.title) <= 60
    assert 5 <= len(copy.hashtags) <= 8
    assert all(copy.post_text.values())


def test_copy_without_groq_uses_template(cfg):
    copy = generate_copy(None, clip_text="Text.", hook_title="Hook", video_title="T", cfg=cfg)
    assert copy.source == "template"


def test_hashtag_and_title_normalisation():
    tags = _normalise_hashtags(["geld", "#Geld", "#business tipps", "ü"])
    assert tags[0] == "#geld"
    assert sum(1 for t in tags if t.lower() == "#geld") == 1
    assert 5 <= len(tags) <= 8
    long_title = "Ein sehr langer Titel der definitiv über sechzig Zeichen hinausgeht und gekürzt werden muss"
    assert len(_truncate_title(long_title)) <= 60
    assert "#" not in _truncate_title("#hashtag Titel")


def test_validate_single_emoji_rejects_words():
    assert validate_single_emoji("Geld") is None
    assert validate_single_emoji("🔥") == "🔥"


def test_metadata_clip_id_and_structure(cfg, tmp_path):
    from clippedai.pipeline import ClipResult
    from clippedai.source import Source

    result = ClipResult(clip_id="run-01", index=1, start=1.0, end=9.0, score=0.5,
                        hook_title="Hook", clip_dir=tmp_path)
    meta = result.metadata(cfg=cfg, source=Source(path=tmp_path / "x.mp4", title="Video", source_id="id",
                                                  kind="file"))
    assert meta["clip_id"] == "run-01"
    assert meta["title"] == "Hook"
    assert meta["render"] == {"width": 1080, "height": 1920, "crf": 23, "preset": "veryfast"}
    assert meta["brand"]["name"] == cfg.brand_name
