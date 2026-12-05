"""Test 2: full pipeline with mocked Groq + mocked Buffer; posts.json must be complete."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clippedai.config import Config, Secrets
from clippedai.pipeline import Pipeline
from clippedai.publish import Publisher
from clippedai.utils import probe_video
from tests.conftest import FakeBufferSession, FakeGroq, make_transcript


def _pipeline(cfg: Config, groq: FakeGroq, session: FakeBufferSession) -> Pipeline:
    cfgs = Config(**{**cfg.__dict__, "dry_run": True})
    cfgs.output_dir = cfg.output_dir
    cfgs.work_dir = cfg.work_dir
    secrets = Secrets(
        groq_api_key="test-key",
        buffer_access_token="test-token",
        buffer_channel_ids="tiktok=tt-channel,instagram=ig-channel,youtube_shorts=yt-channel",
    )
    publisher = Publisher(cfgs, secrets, session=session)
    return Pipeline(cfgs, secrets=secrets, groq=groq, publisher=publisher)


def test_full_pipeline_dry_run_writes_posts(cfg: Config, sample_video: Path, fake_groq: FakeGroq,
                                           fake_buffer: FakeBufferSession):
    cfg.dry_run = True
    pipeline = _pipeline(cfg, fake_groq, fake_buffer)
    result = pipeline.run(str(sample_video), out_root=cfg.output_dir, run_id="pytest-run",
                          transcript=make_transcript(12.0))

    assert result.clips, "no clips produced"
    for clip in result.clips:
        assert clip.video_path and clip.video_path.exists(), clip.error
        info = probe_video(clip.video_path)
        assert (info["width"], info["height"]) == (1080, 1920)

        meta_file = clip.clip_dir / "metadata.json"
        assert meta_file.exists()
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        assert meta["title"] and len(meta["title"]) <= 60
        assert meta["description"]
        assert 5 <= len(meta["hashtags"]) <= 8
        assert set(meta["post_text"]) == {"tiktok", "instagram", "youtube_shorts"}
        assert all(meta["post_text"].values())
        assert meta["copy_source"] == "llm"
        assert (clip.clip_dir / "captions.ass").exists()
        assert (clip.clip_dir / "captions.srt").exists()

    posts_file = result.out_dir / "posts.json"
    assert posts_file.exists(), "posts.json missing"
    posts = json.loads(posts_file.read_text(encoding="utf-8"))
    assert posts, "posts.json is empty"
    expected_fields = {
        "clip_id", "platform", "channel_id", "video_path", "media_url", "text", "due_at",
        "title", "backend", "status", "remote_id", "error", "privacy",
    }
    for post in posts:
        assert expected_fields <= set(post), post
        assert post["backend"] == "buffer"
        assert post["status"] == "dry_run"
        assert post["media_url"].startswith("https://clips.example.com/media/")
        assert post["due_at"].endswith("Z")
        assert post["channel_id"], "channel id must come from BUFFER_CHANNEL_IDS"
        assert post["text"], "post text must not be empty"
    platforms = {p["platform"] for p in posts}
    assert platforms == {"tiktok", "instagram", "youtube_shorts"}
    # DRY_RUN must not touch the network
    assert fake_buffer.calls == []

    # a run.json summary exists as well
    assert (result.out_dir / "run.json").exists()


def test_live_mode_schedules_posts_through_buffer(cfg: Config, sample_video: Path,
                                                  fake_groq: FakeGroq, fake_buffer: FakeBufferSession):
    cfg.dry_run = False
    pipeline = _pipeline(cfg, fake_groq, fake_buffer)
    result = pipeline.run(str(sample_video), out_root=cfg.output_dir, run_id="pytest-live",
                          transcript=make_transcript(12.0), dry_run=False)

    posts = json.loads((result.out_dir / "posts.json").read_text(encoding="utf-8"))
    assert posts and all(p["status"] == "scheduled" for p in posts), posts
    assert all(p["remote_id"].startswith("buf-") for p in posts)
    assert len(fake_buffer.calls) == len(posts)

    # GraphQL payload shape (Buffer public API)
    call = fake_buffer.calls[0]
    assert call["url"] == "https://api.buffer.com"
    assert call["headers"]["Authorization"] == "Bearer test-token"
    body = call["json"]
    assert "createPost" in body["query"]
    post_input = body["variables"]["input"]
    assert post_input["schedulingType"] == "automatic"
    assert post_input["mode"] == "customScheduled"
    assert post_input["assets"][0]["video"]["url"].startswith("https://clips.example.com/media/")
    assert post_input["dueAt"].endswith("Z")
    # tokens must never be logged
    assert "test-token" not in json.dumps([p["error"] for p in posts])


def test_buffer_failure_is_recorded_per_post(cfg: Config, sample_video: Path, fake_groq: FakeGroq):
    cfg.dry_run = False
    failing = FakeBufferSession(fail=True, message="Queue limit reached")
    pipeline = _pipeline(cfg, fake_groq, failing)
    result = pipeline.run(str(sample_video), out_root=cfg.output_dir, run_id="pytest-fail",
                          transcript=make_transcript(12.0), dry_run=False)
    posts = json.loads((result.out_dir / "posts.json").read_text(encoding="utf-8"))
    assert posts and all(p["status"] == "failed" for p in posts)
    assert "Queue limit reached" in posts[0]["error"]


def test_missing_public_url_fails_fast(cfg: Config, sample_video: Path, fake_groq: FakeGroq):
    cfg.dry_run = False
    cfg.public_base_url = ""
    pipeline = _pipeline(cfg, fake_groq, FakeBufferSession())
    result = pipeline.run(str(sample_video), out_root=cfg.output_dir, run_id="pytest-nourl",
                          transcript=make_transcript(12.0), dry_run=False)
    # pre-flight refuses to publish, but the rendered clips survive
    assert result.clips and all(c.video_path for c in result.clips)
    assert result.posts == []
    # posts.json is (re)written empty so a stale plan can never be published later
    assert json.loads((result.out_dir / "posts.json").read_text(encoding="utf-8")) == []

    planned = pipeline.publisher.plan([
        {"clip_id": "x", "video_path": str(result.clips[0].video_path),
         "post_text": {"tiktok": "t"}, "title": "t"}
    ])
    with pytest.raises(Exception) as excinfo:
        pipeline.publisher.run(planned, posts_file=cfg.output_dir / "posts.json", dry_run=False)
    assert "PUBLIC_BASE_URL" in str(excinfo.value)


def test_placeholder_brand_name_stops_the_run(placeholder_cfg: Config, sample_video: Path):
    with pytest.raises(Exception) as excinfo:
        Pipeline(placeholder_cfg, secrets=Secrets(groq_api_key="x"), groq=FakeGroq())
    assert "BRAND_NAME" in str(excinfo.value)
