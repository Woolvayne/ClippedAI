"""Test 1: render a 10-second sample clip with every feature on, verify it with ffprobe."""

from __future__ import annotations

from pathlib import Path

import pytest

from clippedai.captions import EmojiDictionary
from clippedai.config import Config
from clippedai.utils import probe_video
from tests.conftest import make_transcript


def test_sample_clip_is_1080x1920(cfg: Config, sample_video: Path, tmp_path: Path):
    from clippedai.pipeline import self_test

    cfg.brand_enabled = True
    video = self_test(tmp_path / "selftest", cfg, seconds=10.0)

    assert video.exists(), "the self-test clip was not written"
    info = probe_video(video)
    assert info["width"] == 1080, f"expected 1080 px width, got {info}"
    assert info["height"] == 1920, f"expected 1920 px height, got {info}"
    assert info["duration"] == pytest.approx(10.0, abs=0.6)
    assert info["has_audio"]


def test_captions_and_plan_are_written(cfg: Config, sample_video: Path, tmp_path: Path):
    from clippedai.render import brand_overlay_inputs, build_plan, render_clip
    from clippedai.utils import probe_video as probe

    transcript = make_transcript(9.0)
    logo, brand_text, _ = brand_overlay_inputs(cfg, out_dir=tmp_path / "brand")
    plan = build_plan(
        words=transcript.words,
        clip_start=0.0,
        clip_end=9.0,
        cfg=cfg,
        out_dir=tmp_path / "clip01",
        src_size=(1920, 1080),
        dictionary=EmojiDictionary.load(),
        logo=logo,
        brand_text=brand_text,
    )
    ass = plan.ass_path.read_text(encoding="utf-8")
    assert "Dialogue:" in ass
    # phrase pops + karaoke highlight from the config
    assert "\\fscx60" in ass and "\\t(0,150" in ass
    assert "\\c&H0000D4FF" in ass  # #FFD400 -> BGR
    # emoji are overlaid, never inlined into the ASS text
    assert plan.emoji_layers, "expected at least one emoji overlay"
    assert "💡" not in ass
    out = tmp_path / "clip01.mp4"
    render_clip(
        source=sample_video,
        plan=plan,
        cfg=cfg,
        out_path=out,
        start=0.0,
        end=9.0,
        src_size=(1920, 1080),
        has_audio=True,
    )
    info = probe(out)
    assert (info["width"], info["height"]) == (1080, 1920)


def test_emoji_spacing_respects_min_interval(cfg: Config):
    from clippedai.captions import assign_emojis, group_phrases

    cfg.emoji_min_interval_sec = 2.0
    words = make_transcript(6.0).words
    phrases = group_phrases(words, cfg)
    assign_emojis(phrases, cfg, EmojiDictionary.load())
    stamps = [(p.emoji_start, p.emoji_end) for p in phrases if p.emoji]
    for (_, prev_end), (next_start, _) in zip(stamps, stamps[1:]):
        assert next_start - prev_end >= cfg.emoji_min_interval_sec - 1e-6


def test_dictionary_has_150_plus_keywords():
    data = EmojiDictionary.load()
    assert len(data) >= 150


def test_caption_wrapping_marks_line_breaks(cfg: Config):
    from clippedai.captions import CaptionWord, Phrase, build_ass

    phrase = Phrase(
        words=[CaptionWord(t, i * 0.3, i * 0.3 + 0.28) for i, t in enumerate(
            "das ist ein ziemlich langer satz fuer zwei zeilen".split()
        )]
    )
    path = build_ass([phrase], cfg, Path(cfg.output_dir or ".") / "wrap.ass")
    text = path.read_text(encoding="utf-8")
    dialogue = [l for l in text.splitlines() if l.startswith("Dialogue")][0]
    assert "\\N" in dialogue
    assert dialogue.count("\\pos(") == 1
