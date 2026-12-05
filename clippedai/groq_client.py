"""Groq API client: Whisper transcription (with chunking) and strict-JSON chat calls.

Only the endpoints already used by ClippedAI are used (``/audio/transcriptions`` and
``/chat/completions``); the new code adds chunking, JSON mode, validation and retries.
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .utils import LOGGER_NAME, probe_duration, run_ffmpeg

#: Groq free tier accepts 25 MB, the developer tier 100 MB.  Chunk well below both.
DEFAULT_CHUNK_BYTES = 20 * 1024 * 1024
CHUNK_SECONDS = 600.0


class GroqError(RuntimeError):
    """A Groq call failed (HTTP error, bad payload, missing key …)."""


@dataclass
class Word:
    word: str
    start: float
    end: float

    def as_dict(self) -> Dict[str, Any]:
        return {"word": self.word, "start": self.start, "end": self.end}


@dataclass
class Transcript:
    words: List[Word] = field(default_factory=list)
    text: str = ""
    language: str = ""

    def text_between(self, start: float, end: float) -> str:
        return " ".join(w.word for w in self.words if w.start >= start - 0.05 and w.end <= end + 0.05)

    def words_between(self, start: float, end: float) -> List[Word]:
        return [w for w in self.words if w.end > start and w.start < end]

    def as_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "language": self.language,
            "words": [w.as_dict() for w in self.words],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Transcript":
        return cls(
            words=[Word(w["word"], float(w["start"]), float(w["end"])) for w in data.get("words", [])],
            text=data.get("text", ""),
            language=data.get("language", ""),
        )


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------
def extract_json(text: str) -> Any:
    """Parse JSON from an LLM answer, tolerating code fences and leading prose."""
    if text is None:
        raise ValueError("empty answer")
    candidate = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.+?)```", candidate, re.S)
    if fenced:
        candidate = fenced.group(1).strip()
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        pass
    # first {...} or [...] block
    for opener, closer in (("{", "}"), ("[", "]")):
        start = candidate.find(opener)
        end = candidate.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(candidate[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError(f"no JSON found in answer: {candidate[:200]!r}")


# ---------------------------------------------------------------------------
# client
# ---------------------------------------------------------------------------
class GroqClient:
    """Thin wrapper around the OpenAI-compatible Groq REST API."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.groq.com/openai/v1",
        chat_model: str = "llama-3.3-70b-versatile",
        whisper_model: str = "whisper-large-v3-turbo",
        session: Any = None,
        timeout: int = 300,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.api_key = api_key or ""
        self.base_url = base_url.rstrip("/")
        self.chat_model = chat_model
        self.whisper_model = whisper_model
        self.timeout = timeout
        self.logger = logger or logging.getLogger(LOGGER_NAME)
        if session is None:
            import requests

            session = requests.Session()
        self.session = session

    # -- low level ---------------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        if not self.api_key:
            raise GroqError("GROQ_API_KEY is not set (put it in .env)")
        return {"Authorization": f"Bearer {self.api_key}"}

    def _post(self, path: str, *, json_body: Optional[dict] = None, files=None, data=None):
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = self._headers()
        payload: Dict[str, Any] = {}
        if json_body is not None:
            headers["Content-Type"] = "application/json"
            payload["json"] = json_body
        if files is not None:
            payload["files"] = files
        if data is not None:
            payload["data"] = data
        try:
            resp = self.session.post(url, headers=headers, timeout=self.timeout, **payload)
        except Exception as exc:  # network error
            raise GroqError(f"request to {url} failed: {exc}") from exc
        if resp.status_code >= 400:
            snippet = (resp.text or "")[:400]
            raise GroqError(f"Groq HTTP {resp.status_code} on {path}: {snippet}")
        try:
            return resp.json()
        except ValueError as exc:
            raise GroqError(f"Groq returned non-JSON on {path}") from exc

    # -- chat --------------------------------------------------------------
    def chat(
        self,
        messages: Sequence[Dict[str, str]],
        *,
        json_mode: bool = False,
        temperature: float = 0.4,
        max_tokens: int = 1200,
        model: Optional[str] = None,
    ) -> str:
        body: Dict[str, Any] = {
            "model": model or self.chat_model,
            "messages": list(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        payload = self._post("chat/completions", json_body=body)
        try:
            return payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise GroqError(f"unexpected chat payload: {str(payload)[:200]}") from exc

    def chat_json(
        self,
        system: str,
        user: str,
        *,
        retry_system: Optional[str] = None,
        max_tokens: int = 1200,
    ) -> Any:
        """Ask for JSON, validate it parses, retry once with a stricter prompt."""
        first = self.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            json_mode=True,
            max_tokens=max_tokens,
        )
        try:
            return extract_json(first)
        except ValueError as exc:
            self.logger.warning("Groq returned invalid JSON (%s) - retrying once", exc)
        strict = retry_system or (
            system
            + "\n\nSTRICT: respond with a single minified JSON object and nothing else. "
            "No prose, no markdown fence, no comments."
        )
        second = self.chat(
            [{"role": "system", "content": strict}, {"role": "user", "content": user}],
            json_mode=True,
            max_tokens=max_tokens,
            temperature=0.0,
        )
        try:
            return extract_json(second)
        except ValueError as exc:
            raise GroqError(f"model did not return valid JSON: {exc}") from exc

    # -- transcription -----------------------------------------------------
    def transcribe_file(self, audio: Path) -> Transcript:
        """Transcribe one file with word timestamps (verbose_json)."""
        data = {
            "model": self.whisper_model,
            "response_format": "verbose_json",
            "timestamp_granularities[]": "word",
        }
        with open(audio, "rb") as fh:
            files = {"file": (audio.name, fh.read(), "audio/wav")}
        payload = self._post("audio/transcriptions", files=files, data=data)
        return self._parse_transcription(payload)

    @staticmethod
    def _parse_transcription(payload: Dict[str, Any]) -> Transcript:
        words: List[Word] = []
        for item in payload.get("words") or []:
            try:
                text = (item.get("word") or "").strip()
                if not text:
                    continue
                words.append(Word(text, float(item["start"]), float(item["end"])))
            except (KeyError, TypeError, ValueError):
                continue
        if not words:
            # fall back to segment timestamps so captions are still possible
            for seg in payload.get("segments") or []:
                text = (seg.get("text") or "").strip()
                if not text:
                    continue
                start, end = float(seg.get("start", 0)), float(seg.get("end", 0))
                pieces = text.split()
                if not pieces:
                    continue
                step = (end - start) / len(pieces)
                for i, piece in enumerate(pieces):
                    words.append(Word(piece, start + i * step, start + (i + 1) * step))
        return Transcript(words=words, text=payload.get("text", ""), language=payload.get("language", ""))

    def transcribe_audio(
        self,
        audio: Path,
        *,
        max_bytes: int = DEFAULT_CHUNK_BYTES,
        chunk_seconds: float = CHUNK_SECONDS,
        work_dir: Optional[Path] = None,
    ) -> Transcript:
        """Transcribe an audio file, chunking with FFmpeg when it exceeds the upload limit."""
        audio = Path(audio)
        size = audio.stat().st_size
        duration = probe_duration(audio)
        if size <= max_bytes:
            self.logger.info("Groq transcription: %s (%.1f MB, %.0fs)", audio.name, size / 1e6, duration)
            return self.transcribe_file(audio)

        work_dir = Path(work_dir or tempfile.mkdtemp(prefix="groq-audio-"))
        work_dir.mkdir(parents=True, exist_ok=True)
        # choose a chunk length that keeps every chunk below the byte budget
        bytes_per_sec = size / duration if duration > 0 else 0
        allowed = chunk_seconds
        if bytes_per_sec > 0:
            allowed = min(chunk_seconds, max(60.0, (max_bytes * 0.85) / bytes_per_sec))
        count = max(1, int((duration + allowed - 1) // allowed))
        self.logger.info(
            "Audio is %.1f MB (> %.1f MB limit) - splitting into %d chunks of ~%.0fs",
            size / 1e6, max_bytes / 1e6, count, allowed,
        )
        merged = Transcript()
        for index in range(count):
            start = index * allowed
            part = work_dir / f"{audio.stem}_chunk{index:02d}.wav"
            run_ffmpeg(
                ["-ss", str(start), "-t", str(allowed), "-i", audio,
                 "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", part],
                logger=self.logger,
            )
            part_transcript = self.transcribe_file(part)
            for word in part_transcript.words:
                merged.words.append(Word(word.word, word.start + start, word.end + start))
            merged.language = merged.language or part_transcript.language
            merged.text = (merged.text + " " + part_transcript.text).strip()
            try:
                part.unlink()
            except OSError:
                pass
        return merged


def extract_audio_wav(video: Path, out: Path, *, sample_rate: int = 16000) -> Path:
    """Extract a mono 16 kHz WAV mono track - small uploads, no quality loss for Whisper."""
    out.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        ["-i", video, "-vn", "-ac", "1", "-ar", str(sample_rate), "-c:a", "pcm_s16le", out],
    )
    return out
