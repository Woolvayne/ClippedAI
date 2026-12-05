"""Tests for the web UI, config handling and the YouTube backend (stubbed)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clippedai.config import ConfigError, Secrets, build_config, _DEFAULTS, hex_to_ass, load_config
from clippedai.publish import Publisher, next_slots, youtube_upload


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------
def test_config_yaml_roundtrip():
    cfg = load_config(allow_placeholder=True)
    assert cfg.render_width == 1080 and cfg.render_height == 1920
    assert cfg.caption_y_ratio == pytest.approx(0.58)
    assert cfg.schedule_times == ["10:00", "18:00"]
    assert cfg.dry_run is True
    assert cfg.publish_backend == "buffer"
    assert cfg.emoji_mode in ("dictionary", "llm")
    assert cfg.groq_chat_model  # must not be empty


def test_placeholder_stops_the_pipeline():
    cfg = load_config(allow_placeholder=True)
    assert cfg.is_brand_placeholder
    with pytest.raises(ConfigError) as excinfo:
        cfg.assert_ready()
    assert "BRAND_NAME" in str(excinfo.value)


def test_brand_override_satisfies_check():
    cfg = load_config(allow_placeholder=True, overrides={"BRAND_NAME": "Mein Kanal"})
    cfg.assert_ready()
    assert not cfg.is_brand_placeholder


@pytest.mark.parametrize(
    "overrides,message",
    [
        ({"CAPTION_Y_RATIO": 1.5}, "CAPTION_Y_RATIO"),
        ({"CLIP_MIN_SEC": 90, "CLIP_MAX_SEC": 30}, "CLIP_MIN_SEC"),
        ({"EMOJI_MODE": "magic"}, "EMOJI_MODE"),
        ({"SCHEDULE_TIMES": ["9:00", "25:99"]}, "SCHEDULE_TIMES"),
    ],
)
def test_invalid_config_values_are_rejected(overrides, message):
    with pytest.raises(ConfigError) as excinfo:
        cfg = build_config(dict(_DEFAULTS, BRAND_NAME="Kanal", **overrides))
        cfg.assert_ready()
    assert message in str(excinfo.value)


def test_hex_colours_are_converted_to_ass_bgr():
    assert hex_to_ass("#FFD400") == "&H0000D4FF"
    assert hex_to_ass("#FFFFFF") == "&H00FFFFFF"
    assert hex_to_ass("#000") == "&H00000000"
    with pytest.raises(ConfigError):
        hex_to_ass("red")


def test_buffer_channel_parsing():
    assert Secrets(buffer_channel_ids="tiktok=1,instagram=2").buffer_channels() == {
        "tiktok": "1", "instagram": "2"
    }
    assert Secrets(buffer_channel_ids='{"tiktok": "1"}').buffer_channels() == {"tiktok": "1"}
    assert Secrets(buffer_channel_ids="").buffer_channels() == {}


def test_schedule_slots_are_utc_and_future():
    slots = next_slots(["10:00", "18:00"], 3)
    assert len(slots) == 3
    assert all(s.tzinfo is not None for s in slots)
    assert slots == sorted(slots)
    assert len(set(slots)) == 3


# ---------------------------------------------------------------------------
# youtube backend
# ---------------------------------------------------------------------------
def test_youtube_backend_uses_injected_uploader(cfg, tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"not really a video")
    calls = []

    def fake_upload(path, **kwargs):
        calls.append((path, kwargs))
        return {"post_id": "yt-123", "privacy": "private"}

    cfg.youtube_direct_upload = True
    cfg.dry_run = False
    secrets = Secrets(youtube_refresh_token="refresh", youtube_client_id="id", youtube_client_secret="secret")
    publisher = Publisher(cfg, secrets, uploader=fake_upload)
    posts = publisher.plan([{"clip_id": "c1", "video_path": str(video),
                            "post_text": {"youtube_shorts": "Text #tag"}, "title": "Titel"}])
    assert [p.platform for p in posts] == ["youtube_shorts"]
    assert posts[0].backend == "youtube"
    publisher.run(posts, posts_file=tmp_path / "posts.json", dry_run=False)
    assert posts[0].status == "uploaded"
    assert posts[0].remote_id == "yt-123"
    assert calls and calls[0][1]["privacy"] == "private"
    saved = json.loads((tmp_path / "posts.json").read_text(encoding="utf-8"))
    assert saved[0]["status"] == "uploaded"


def test_youtube_upload_without_credentials_fails_clearly(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    with pytest.raises(Exception) as excinfo:
        youtube_upload(video, secrets=Secrets(), title="t", description="d", hashtags=[])
    assert "YouTube credentials" in str(excinfo.value)


# ---------------------------------------------------------------------------
# web app
# ---------------------------------------------------------------------------
def test_web_index_renders_setup_hint(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from clippedai import web

    monkeypatch.setattr(web, "get_config", lambda: load_config(allow_placeholder=True))
    client = TestClient(web.app)
    response = client.get("/")
    assert response.status_code == 200
    assert "BRAND_NAME" in response.text
    assert 'name="source"' in response.text


def test_web_form_refuses_job_while_placeholder(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from clippedai import web

    monkeypatch.setattr(web, "get_config", lambda: load_config(allow_placeholder=True))
    client = TestClient(web.app)
    response = client.post("/api/jobs", data={"source": "https://www.youtube.com/watch?v=abc12345678"})
    assert response.status_code == 400
    assert "BRAND_NAME" in response.json()["detail"]


def test_web_media_route_serves_rendered_clip(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from clippedai import web

    cfg = load_config(allow_placeholder=True)
    cfg.output_dir = tmp_path
    clip_dir = tmp_path / "run-01"
    clip_dir.mkdir()
    (clip_dir / "clip.mp4").write_bytes(b"fake-mp4-bytes")
    monkeypatch.setattr(web, "get_config", lambda: cfg)
    client = TestClient(web.app)
    response = client.get("/media/clip.mp4")
    assert response.status_code == 200
    assert response.content == b"fake-mp4-bytes"
    assert client.get("/media/nope.mp4").status_code == 404


def test_web_config_endpoint(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from clippedai import web

    monkeypatch.setattr(web, "get_config", lambda: load_config(allow_placeholder=True))
    payload = TestClient(web.app).get("/api/config").json()
    assert payload["render"] == [1080, 1920]
    assert payload["dry_run"] is True
    assert payload["brand_placeholder"] is True


def test_web_upload_starts_a_job(monkeypatch, tmp_path):
    """The upload path saves the file into input/ and hands it to the pipeline."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from clippedai import web

    repo_cfg = load_config(allow_placeholder=True)
    repo_cfg.brand_name = "Testkanal"
    repo_cfg.brand_logo_path = str(Path(__file__).resolve().parent.parent / "assets" / "logo.png")
    repo_cfg.output_dir = tmp_path / "out"
    repo_cfg.work_dir = tmp_path / "work"
    repo_cfg.source_path = tmp_path
    monkeypatch.setattr(web, "get_config", lambda: repo_cfg)

    seen = {}

    class FakePipeline:
        def __init__(self, cfg, secrets=None, progress=None):
            self.cfg = cfg

        def run(self, source, **kwargs):
            seen["source"] = source
            out = tmp_path / "out" / "run"
            out.mkdir(parents=True, exist_ok=True)
            (out / "posts.json").write_text("[]", encoding="utf-8")
            return type(
                "R", (), {
                    "out_dir": out,
                    "dry_run": True,
                    "as_dict": lambda self: {"clips": [{"title": "T", "video": str(out / "a.mp4")}]},
                }
            )()

    monkeypatch.setattr("clippedai.pipeline.Pipeline", FakePipeline)
    client = TestClient(web.app)
    response = client.post("/api/upload", files={"file": ("talk.mp4", b"fake video bytes", "video/mp4")})
    assert response.status_code == 200, response.text
    job_id = response.json()["job_id"]

    import time as _time

    for _ in range(100):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["state"] in ("done", "error"):
            break
        _time.sleep(0.05)
    assert job["state"] == "done", job
    assert job["dry_run"] is True
    assert Path(seen["source"]).exists()
    assert Path(seen["source"]).parent == tmp_path / "input"


# ---------------------------------------------------------------------------
# Caddy / public HTTPS URL
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "site,expected",
    [
        ("clips.example.com", "https://clips.example.com"),
        ("clips.example.com,www.clips.example.com", "https://clips.example.com"),
        (":80", ""),
        (":443", ""),
        ("localhost", ""),
        ("127.0.0.1", ""),
        ("1.2.3.4", ""),
        ("", ""),
        ("https://clips.example.com/", "https://clips.example.com"),
    ],
)
def test_public_base_url_is_derived_from_site_address(site, expected):
    from clippedai.config import public_base_url_from_site

    assert public_base_url_from_site(site) == expected


def test_site_address_used_when_public_base_url_missing(monkeypatch):
    from clippedai.config import load_config

    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv("SITE_ADDRESS", "shorts.example.org")
    assert load_config(allow_placeholder=True).public_base_url == "https://shorts.example.org"


def test_explicit_public_base_url_wins(monkeypatch):
    from clippedai.config import load_config

    monkeypatch.setenv("SITE_ADDRESS", "shorts.example.org")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://cdn.example.net")
    assert load_config(allow_placeholder=True).public_base_url == "https://cdn.example.net"


def test_compose_has_caddy_https_front_door():
    """Guard rail: the compose stack must publish 80/443 via Caddy and keep certs on a volume."""
    root = Path(__file__).resolve().parent.parent
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "caddy:2-alpine" in compose
    assert '"443:443"' in compose and '"80:80"' in compose
    assert "./Caddyfile:/etc/caddy/Caddyfile" in compose
    assert "caddy_data:/data" in compose
    assert "SITE_ADDRESS" in compose
    caddyfile = (root / "Caddyfile").read_text(encoding="utf-8")
    assert "reverse_proxy clippedai:8000" in caddyfile
    assert "{$SITE_ADDRESS}" in caddyfile
