"""Groq chunking: transcripts from several audio chunks must be merged with offset timestamps."""

from __future__ import annotations

from pathlib import Path

import pytest

from clippedai.groq_client import GroqClient, Transcript, Word
from clippedai.utils import run_ffmpeg


def _make_wav(path: Path, seconds: float = 6.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", path])
    return path


class ChunkRecordingClient(GroqClient):
    """GroqClient whose HTTP layer is replaced by a stub returning one word per chunk."""

    def __init__(self, **kwargs):
        super().__init__("test-key", **kwargs)
        self.uploaded: list = []

    def transcribe_file(self, audio: Path) -> Transcript:
        self.uploaded.append(audio.name)
        return Transcript(words=[Word("hallo", 0.5, 1.0), Word("welt", 1.2, 1.6)], text="hallo welt",
                          language="de")


def test_large_audio_is_split_and_timestamps_are_merged(tmp_path):
    wav = _make_wav(tmp_path / "audio.wav", seconds=8.0)
    client = ChunkRecordingClient()
    transcript = client.transcribe_audio(
        wav, max_bytes=10_000, chunk_seconds=3.0, work_dir=tmp_path / "chunks"
    )
    assert len(client.uploaded) >= 3, client.uploaded
    assert all(name.startswith("audio_chunk") for name in client.uploaded)
    starts = [w.start for w in transcript.words]
    assert starts == sorted(starts)
    # second chunk starts at 3 s -> its words are offset by 3 s
    assert transcript.words[2].start == pytest.approx(3.5, abs=0.01)
    assert transcript.words[4].start == pytest.approx(6.5, abs=0.01)
    # chunk files are cleaned up
    assert not list((tmp_path / "chunks").glob("*.wav"))


def test_small_audio_is_sent_once(tmp_path):
    wav = _make_wav(tmp_path / "small.wav", seconds=2.0)
    client = ChunkRecordingClient()
    transcript = client.transcribe_audio(wav, max_bytes=50 * 1024 * 1024)
    assert client.uploaded == ["small.wav"]
    assert len(transcript.words) == 2


def test_verbose_json_is_parsed():
    payload = {
        "text": "Hallo Welt",
        "language": "de",
        "words": [
            {"word": " Hallo", "start": 0.0, "end": 0.4},
            {"word": " Welt", "start": 0.4, "end": 0.9},
        ],
        "segments": [{"start": 0.0, "end": 0.9, "text": "Hallo Welt"}],
    }
    transcript = GroqClient._parse_transcription(payload)
    assert [w.word for w in transcript.words] == ["Hallo", "Welt"]
    assert transcript.language == "de"


def test_segments_are_used_when_words_are_missing():
    payload = {"text": "eins zwei drei", "segments": [{"start": 0.0, "end": 3.0, "text": "eins zwei drei"}]}
    transcript = GroqClient._parse_transcription(payload)
    assert len(transcript.words) == 3
    assert transcript.words[-1].end == pytest.approx(3.0)
