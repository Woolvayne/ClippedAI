"""Test 3: invalid emoji JSON must fall back to the dictionary (never break the render)."""

from __future__ import annotations

import pytest

from clippedai.captions import EmojiDictionary, assign_emojis, group_phrases
from clippedai.config import Config
from clippedai.llm import llm_emoji, validate_single_emoji
from tests.conftest import FakeGroq, make_transcript


def _phrases(cfg: Config, seconds: float = 12.0):
    return group_phrases(make_transcript(seconds).words, cfg)


@pytest.mark.parametrize(
    "reply",
    [
        "not json at all",
        '{"emoji": "moneybag"}',
        '{"emoji": "ab"}',
        '{"emoji": 42}',
        '{"wrong_key": "🔥"}',
        "{}",
    ],
)
def test_invalid_emoji_json_uses_dictionary(cfg: Config, reply: str):
    cfg.emoji_mode = "llm"
    groq = FakeGroq(emoji_reply=reply)
    phrases = _phrases(cfg)
    assign_emojis(phrases, cfg, EmojiDictionary.load(), groq)

    used = [p.emoji for p in phrases if p.emoji]
    # the dictionary knows "Geld" -> 💰 and "Feuer" -> 🔥, so emoji must still be there
    assert used, "dictionary fallback produced no emoji"
    assert "💰" in used or "🔥" in used
    # ... and never the bogus value from the broken answer
    assert "moneybag" not in used and "ab" not in used and "42" not in used


def test_llm_mode_accepts_a_valid_answer(cfg: Config):
    cfg.emoji_mode = "llm"
    cfg.emoji_min_interval_sec = 0
    groq = FakeGroq(emoji_reply='{"emoji": "🚀"}')
    phrases = _phrases(cfg)
    assign_emojis(phrases, cfg, EmojiDictionary.load(), groq)
    assert [p.emoji for p in phrases if p.emoji] == ["🚀"] * len([p for p in phrases if p.emoji])


def test_llm_emoji_helper_returns_none_on_garbage(cfg: Config):
    assert llm_emoji(FakeGroq(emoji_reply="🎉🎉"), "Geld verdienen") is None
    assert llm_emoji(FakeGroq(emoji_reply='{"emoji": "🎉"}'), "Party") == "🎉"


@pytest.mark.parametrize(
    "value,expected",
    [
        ("🔥", "🔥"),
        ("❤️", "❤️"),
        ("👨‍👩‍👧", None),  # ZWJ sequence is rejected (single emoji only)
        ("Hallo", None),
        ("", None),
        (None, None),
        (7, None),
    ],
)
def test_validate_single_emoji(value, expected):
    assert validate_single_emoji(value) == expected


def test_dictionary_lookup_is_umlaut_and_compound_tolerant():
    data = EmojiDictionary.load()
    assert data.lookup("Geld!") == "💰"
    assert data.lookup_word("Gelddrucker") == "💰"
    assert data.lookup("Gesundheit") == "🩺"
    assert data.lookup("Gesundheit") == data.lookup("gesundheit")
    assert data.lookup("xyz") is None


def test_only_one_emoji_per_phrase_and_spacing(cfg: Config):
    cfg.emoji_mode = "dictionary"
    phrases = _phrases(cfg, seconds=12.0)
    assign_emojis(phrases, cfg, EmojiDictionary.load())
    for phrase in phrases:
        assert phrase.emoji is None or isinstance(phrase.emoji, str)
        assert len(phrase.emoji or "") <= 3  # one glyph (possibly with variation selector)


def test_emoji_json_stays_out_of_the_ass_file(cfg: Config, tmp_path):
    from clippedai.captions import build_ass

    phrases = _phrases(cfg)
    assign_emojis(phrases, cfg, EmojiDictionary.load())
    path = build_ass(phrases, cfg, tmp_path / "captions.ass")
    text = path.read_text(encoding="utf-8")
    assert "Dialogue:" in text
    assert "💰" not in text  # colour emoji are overlaid as PNGs
