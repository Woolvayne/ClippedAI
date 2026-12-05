"""Shared fixtures: hermetic config, fake Groq, fake Buffer, synthetic media."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from clippedai.config import _DEFAULTS, Config, build_config  # noqa: E402
from clippedai.groq_client import Transcript, Word  # noqa: E402

SAMPLE_SCRIPT = [
    ("Das", "ist", "der", "Beweis"), ("Geld", "kommt", "nicht", "von", "allein"),
    ("Ich", "habe", "es", "einfach", "gemacht"), ("Und", "du", "kannst", "das", "auch"),
    ("Feuer", "im", "Kopf"), ("Jeden", "Tag", "ein", "bisschen", "besser"),
]


def make_transcript(seconds: float = 10.0) -> Transcript:
    words: List[Word] = []
    timeline = 0.0
    while timeline < seconds - 0.4:
        for group in SAMPLE_SCRIPT:
            for word in group:
                if timeline >= seconds - 0.4:
                    break
                words.append(Word(word, round(timeline, 2), round(timeline + 0.32, 2)))
                timeline += 0.36
            timeline += 0.2
    return Transcript(words=words, text=" ".join(w.word for w in words), language="de")


@pytest.fixture()
def cfg(tmp_path: Path) -> Config:
    """Config pointing at the repository assets but writing into ``tmp_path``."""
    overrides = {
        "BRAND_NAME": "Testkanal",
        "DRY_RUN": True,
        "MAX_CLIPS_PER_VIDEO": 2,
        "CLIP_MIN_SEC": 8,
        "CLIP_MAX_SEC": 30,
        "SCHEDULE_TIMES": ["10:00", "18:00"],
        "PUBLIC_BASE_URL": "https://clips.example.com",
    }
    config = build_config(dict(_DEFAULTS, **overrides))
    config.output_dir = tmp_path / "output"
    config.work_dir = tmp_path / "work"
    return config


@pytest.fixture()
def placeholder_cfg(tmp_path: Path) -> Config:
    config = build_config(dict(_DEFAULTS), allow_placeholder=True)
    config.output_dir = tmp_path / "output"
    config.work_dir = tmp_path / "work"
    return config


# ---------------------------------------------------------------------------
# fake Groq
# ---------------------------------------------------------------------------
class FakeGroqResponse:
    def __init__(self, payload: Dict[str, Any], status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self) -> Dict[str, Any]:
        return self._payload


class FakeGroq:
    """Mimics :class:`clippedai.groq_client.GroqClient` for tests."""

    whisper_model = "whisper-large-v3-turbo"
    chat_model = "llama-3.3-70b-versatile"

    def __init__(self, transcript: Optional[Transcript] = None, clip_count: int = 2,
                 emoji_reply: Optional[Any] = None, invalid_copy: bool = False) -> None:
        self.transcript = transcript or make_transcript()
        self.clip_count = clip_count
        self.emoji_reply = emoji_reply
        self.invalid_copy = invalid_copy
        self.chat_calls: List[List[Dict[str, str]]] = []

    # --- transcription ---------------------------------------------------
    def transcribe_file(self, audio: Path) -> Transcript:
        return self.transcript

    def transcribe_audio(self, audio: Path, **kwargs) -> Transcript:
        return self.transcript

    # --- chat ------------------------------------------------------------
    def chat(self, messages, **kwargs) -> str:
        self.chat_calls.append(list(messages))
        system = messages[0]["content"].lower()
        if "short-form video editor" in system:  # clip selection
            clips = [
                {"start": 1.0 + i * 9.0, "end": 9.0 + i * 9.0, "title": f"Hook {i+1}", "score": 0.9 - i * 0.1,
                 "reason": "spannend"}
                for i in range(self.clip_count)
            ]
            return json.dumps({"clips": clips})
        if "social-media copy" in system:  # copy generation
            if self.invalid_copy:
                return "Sorry, I cannot do that."
            return json.dumps(
                {
                    "title": "So verdienst du dein erstes Geld",
                    "description": "Drei einfache Schritte. So fängst du heute an. Folge mir für mehr!",
                    "hashtags": ["#geld", "#business", "#motivation", "#erfolg", "#deutschland"],
                    "post_text": {
                        "tiktok": "So verdienst du dein erstes Geld 💰",
                        "instagram": "Geld kommt nicht von allein ✨",
                        "youtube_shorts": "Kannst du das auch?",
                    },
                }
            )
        if "one emoji" in system:  # llm emoji mode
            if self.emoji_reply is not None:
                return self.emoji_reply
            return json.dumps({"emoji": "💡"})
        return "{}"

    def chat_json(self, system: str, user: str, **kwargs) -> Any:
        from clippedai.groq_client import extract_json

        answer = self.chat([{"role": "system", "content": system}, {"role": "user", "content": user}])
        try:
            return extract_json(answer)
        except ValueError:
            # emulate the real client: one strict retry, then raise
            raise __import__("clippedai.groq_client", fromlist=["GroqError"]).GroqError(
                "model did not return valid JSON"
            )


@pytest.fixture()
def fake_groq() -> FakeGroq:
    return FakeGroq()


# ---------------------------------------------------------------------------
# fake HTTP session (Buffer GraphQL)
# ---------------------------------------------------------------------------
class FakeBufferSession:
    """Records ``createPost`` mutations and answers like the Buffer GraphQL API."""

    def __init__(self, fail: bool = False, message: str = "") -> None:
        self.calls: List[Dict[str, Any]] = []
        self.fail = fail
        self.message = message

    def post(self, url: str, json: Optional[dict] = None, headers: Optional[dict] = None, timeout: int = 60):
        self.calls.append({"url": url, "json": json, "headers": dict(headers or {})})
        if self.fail:
            return FakeGroqResponse({"errors": [{"message": self.message or "boom"}]})
        post_input = (json or {}).get("variables", {}).get("input", {})
        return FakeGroqResponse(
            {
                "data": {
                    "createPost": {
                        "__typename": "PostActionSuccess",
                        "post": {"id": f"buf-{len(self.calls)}", "text": post_input.get("text", ""),
                                 "dueAt": post_input.get("dueAt")},
                    }
                }
            }
        )


@pytest.fixture()
def fake_buffer() -> FakeBufferSession:
    return FakeBufferSession()


# ---------------------------------------------------------------------------
# media helpers
# ---------------------------------------------------------------------------
@pytest.fixture(scope="session")
def sample_video(tmp_path_factory) -> Path:
    """A 12 s 1920x1080 test pattern with audio (generated with ffmpeg)."""
    from clippedai.render import self_test_source

    out = tmp_path_factory.mktemp("media") / "sample.mp4"
    return self_test_source(out, seconds=12.0)


@pytest.fixture()
def repo_assets() -> Path:
    return REPO_ROOT / "assets"
