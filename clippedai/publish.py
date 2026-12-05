"""Publishing: Buffer (GraphQL) or the YouTube Data API, behind a DRY_RUN switch.

Buffer
------
The current Buffer API (since 2024/25) is a **GraphQL** endpoint at ``https://api.buffer.com``
with a personal API key sent as ``Authorization: Bearer …``.  The old REST API
(``api.bufferapp.com/1/...``) no longer accepts new keys and is being shut down, so it is not used.
Posts are created with::

    mutation { createPost(input: {
        text, channelId, schedulingType: automatic,
        mode: customScheduled, dueAt: "2026-01-01T10:00:00.000Z",
        assets: [{ video: { url: "https://…/clip.mp4" } }]
    }) { ... on PostActionSuccess { post { id dueAt } } ... on MutationError { message } } }

There is **no upload endpoint**: the media has to live at a public, stable HTTPS URL until the post
is published.  :func:`clippedai.publish.media_url` therefore combines ``PUBLIC_BASE_URL`` with the
path that the FastAPI app serves under ``/media`` (see README).

YouTube
-------
Uploads with the YouTube Data API v3 and an OAuth refresh token kept outside the repository.  New
Google Cloud projects stay in "testing": uploads are private until the project is verified.

Nothing here logs a token; only clip IDs and platform names are logged.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .config import Config, Secrets
from .utils import LOGGER_NAME, redact

BUFFER_MUTATION = """
mutation CreatePost($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id text dueAt } }
    ... on MutationError { message }
  }
}
"""


class PublishError(RuntimeError):
    """A publish request failed."""


@dataclass
class PlannedPost:
    clip_id: str
    platform: str
    channel_id: str
    video_path: str
    media_url: str
    text: str
    due_at: str
    title: str = ""
    backend: str = "buffer"
    status: str = "planned"  # planned | dry_run | scheduled | failed | uploaded
    remote_id: str = ""
    error: str = ""
    privacy: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# scheduling helpers
# ---------------------------------------------------------------------------
def next_slots(
    schedule_times: Sequence[str],
    count: int,
    *,
    start: Optional[_dt.datetime] = None,
    min_lead_minutes: int = 40,
) -> List[_dt.datetime]:
    """Return ``count`` UTC datetimes following the ``HH:MM`` local schedule.

    ``SCHEDULE_TIMES`` are interpreted in the local timezone of the machine (the VPS), converted
    to UTC for the API, and always at least ``min_lead_minutes`` in the future.
    """
    now = start or _dt.datetime.now().astimezone()
    earliest = now + _dt.timedelta(minutes=min_lead_minutes)
    slots: List[_dt.datetime] = []
    day = earliest.date()
    times = sorted(schedule_times) or ["10:00"]
    guard = 0
    while len(slots) < max(1, count) and guard < 366:
        guard += 1
        for hhmm in times:
            hour, minute = (int(x) for x in hhmm.split(":"))
            candidate = _dt.datetime.combine(day, _dt.time(hour, minute)).astimezone()
            if candidate >= earliest and len(slots) < count:
                slots.append(candidate.astimezone(_dt.timezone.utc))
        day += _dt.timedelta(days=1)
    return slots


def iso_utc(when: _dt.datetime) -> str:
    return when.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def media_url(cfg: Config, video_path: Path) -> str:
    """Public URL of a rendered clip (``PUBLIC_BASE_URL`` + ``/media/<clip>.mp4``)."""
    base = (cfg.public_base_url or "").rstrip("/")
    if not base:
        return ""
    return f"{base}/media/{Path(video_path).name}"


# ---------------------------------------------------------------------------
# buffer
# ---------------------------------------------------------------------------
def create_buffer_post(
    session: Any,
    api_url: str,
    token: str,
    *,
    channel_id: str,
    text: str,
    due_at: str,
    video_url: str = "",
    mode: str = "customScheduled",
) -> Dict[str, Any]:
    """One ``createPost`` mutation. Returns ``{"post_id": …, "due_at": …}``."""
    if not token:
        raise PublishError("BUFFER_ACCESS_TOKEN is not set in .env")
    post_input: Dict[str, Any] = {
        "text": text,
        "channelId": channel_id,
        "schedulingType": "automatic",
        "mode": mode,
    }
    if mode == "customScheduled":
        post_input["dueAt"] = due_at
    if video_url:
        post_input["assets"] = [{"video": {"url": video_url}}]
    payload = {"query": BUFFER_MUTATION, "variables": {"input": post_input}}
    resp = session.post(
        api_url,
        json=payload,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        timeout=60,
    )
    if resp.status_code >= 400:
        raise PublishError(f"Buffer HTTP {resp.status_code}: {redact((resp.text or '')[:300])}")
    try:
        body = resp.json()
    except ValueError as exc:
        raise PublishError("Buffer returned a non-JSON response") from exc
    if body.get("errors"):
        raise PublishError(f"Buffer GraphQL error: {redact(str(body['errors'])[:300])}")
    result = (body.get("data") or {}).get("createPost") or {}
    if result.get("message"):
        raise PublishError(f"Buffer rejected the post: {result['message']}")
    post = result.get("post") or {}
    if not post.get("id"):
        raise PublishError(f"Unexpected Buffer response: {redact(str(body)[:300])}")
    return {"post_id": post["id"], "due_at": post.get("dueAt", due_at)}


def _channel_for(platform: str, channels: Dict[str, str], backend: str) -> str:
    if platform in channels:
        return channels[platform]
    aliases = {
        "youtube": ("youtube", "youtubeshorts"),
        "youtube_shorts": ("youtube", "youtubeshorts", "youtube_shorts"),
        "instagram": ("instagram", "ig"),
        "tiktok": ("tiktok", "tt"),
    }
    for key in aliases.get(platform, ()):
        if key in channels:
            return channels[key]
    return ""


# ---------------------------------------------------------------------------
# youtube
# ---------------------------------------------------------------------------
def youtube_upload(
    video_path: Path,
    *,
    secrets: Secrets,
    title: str,
    description: str,
    hashtags: Sequence[str],
    privacy: str = "private",
    publish_at: Optional[str] = None,
) -> Dict[str, Any]:
    """Upload via the YouTube Data API v3 (OAuth refresh token from ``.env``)."""
    try:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
    except ImportError as exc:  # pragma: no cover
        raise PublishError(
            "YouTube upload needs google-api-python-client and google-auth-oauthlib "
            "(pip install -r requirements.txt)"
        ) from exc

    creds = None
    token_file = os.environ.get("YOUTUBE_TOKEN_FILE", "").strip()
    if token_file and Path(token_file).exists():
        creds = Credentials.from_authorized_user_file(token_file)
    if creds is None and secrets.youtube_refresh_token:
        creds = Credentials(
            token=None,
            refresh_token=secrets.youtube_refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=secrets.youtube_client_id,
            client_secret=secrets.youtube_client_secret,
            scopes=["https://www.googleapis.com/auth/youtube.upload"],
        )
    if creds is None:
        raise PublishError(
            "No YouTube credentials: set YOUTUBE_REFRESH_TOKEN (+ YOUTUBE_CLIENT_ID/SECRET) in .env "
            "or YOUTUBE_TOKEN_FILE (kept outside the repository)."
        )

    body = {
        "snippet": {
            "title": title[:100],
            "description": (description + "\n\n" + " ".join(hashtags))[:4900],
            "tags": [h.lstrip("#") for h in hashtags][:15],
            "categoryId": "22",
        },
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    if publish_at and privacy == "private":
        body["status"]["publishAt"] = publish_at
    service = build("youtube", "v3", credentials=creds, cache_discovery=False)
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    request = service.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = request.next_chunk()
    return {"post_id": response.get("id", ""), "privacy": body["status"]["privacyStatus"]}


# ---------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------
class Publisher:
    """Plans/schedules one post per clip and platform; DRY_RUN only writes ``posts.json``."""

    def __init__(
        self,
        cfg: Config,
        secrets: Secrets,
        *,
        logger: Optional[logging.Logger] = None,
        session: Any = None,
        uploader: Any = None,
    ) -> None:
        self.cfg = cfg
        self.secrets = secrets
        self.logger = logger or logging.getLogger(LOGGER_NAME)
        if session is None:
            import requests

            session = requests.Session()
        self.session = session
        self.uploader = uploader or youtube_upload
        self.platforms = list(_get_platforms(secrets))

    # -- planning ----------------------------------------------------------
    def plan(
        self,
        clips: Sequence[Dict[str, Any]],
        *,
        start: Optional[_dt.datetime] = None,
    ) -> List[PlannedPost]:
        """Build the full list of planned posts (no network calls)."""
        channels = self.secrets.buffer_channels()
        backend = "youtube" if self.cfg.youtube_direct_upload or self.cfg.publish_backend == "youtube" else "buffer"
        if backend == "youtube":
            platforms = ["youtube_shorts"]
        else:
            platforms = self.platforms
        total = len(clips) * len(platforms)
        slots = next_slots(self.cfg.schedule_times, total, start=start)

        posts: List[PlannedPost] = []
        index = 0
        for clip in clips:
            video = Path(clip["video_path"])
            url = media_url(self.cfg, video)
            for platform in platforms:
                slot = slots[index] if index < len(slots) else _dt.datetime.now(_dt.timezone.utc)
                index += 1
                channel = "" if backend == "youtube" else _channel_for(platform, channels, backend)
                posts.append(
                    PlannedPost(
                        clip_id=clip["clip_id"],
                        platform=platform,
                        channel_id=channel,
                        video_path=str(video),
                        media_url=url,
                        text=clip["post_text"].get(platform, clip.get("title", "")),
                        due_at=iso_utc(slot),
                        title=clip.get("title", ""),
                        backend=backend,
                    )
                )
        return posts

    # -- execution ---------------------------------------------------------
    def run(
        self,
        posts: List[PlannedPost],
        *,
        posts_file: Path,
        dry_run: Optional[bool] = None,
    ) -> List[PlannedPost]:
        dry_run = self.cfg.dry_run if dry_run is None else dry_run
        if not dry_run and posts:
            self._preflight(posts)
        for post in posts:
            self.logger.info(
                "publish %s clip=%s platform=%s backend=%s due=%s%s",
                "DRY-RUN" if dry_run else "REQUEST",
                post.clip_id,
                post.platform,
                post.backend,
                post.due_at,
                "" if dry_run else f" channel={post.channel_id or '-'}",
            )
            if dry_run:
                post.status = "dry_run"
                continue
            try:
                if post.backend == "youtube":
                    result = self.uploader(
                        Path(post.video_path),
                        secrets=self.secrets,
                        title=post.title or post.text[:90],
                        description=post.text,
                        hashtags=_hashtags_from_text(post.text),
                        privacy="private",
                        publish_at=post.due_at,
                    )
                    post.privacy = result.get("privacy", "private")
                    post.status = "uploaded"
                else:
                    if not post.media_url:
                        raise PublishError(
                            "PUBLIC_BASE_URL is not configured - Buffer needs a public HTTPS URL "
                            "for the clip (see README: serving the output folder)."
                        )
                    result = create_buffer_post(
                        self.session,
                        self.cfg.buffer_api_url,
                        self.secrets.buffer_access_token,
                        channel_id=post.channel_id,
                        text=post.text,
                        due_at=post.due_at,
                        video_url=post.media_url,
                    )
                    post.status = "scheduled"
                post.remote_id = str(result.get("post_id", ""))
                self.logger.info("  -> %s id=%s", post.status, post.remote_id)
            except Exception as exc:  # noqa: BLE001 - every failure is per-post
                post.status = "failed"
                post.error = redact(str(exc))[:500]
                self.logger.error("  -> failed: %s", post.error)
        self.write_posts(posts, posts_file)
        return posts

    def _preflight(self, posts: List[PlannedPost]) -> None:
        if not posts:
            return
        if posts[0].backend == "buffer":
            if not self.secrets.buffer_access_token:
                raise PublishError("DRY_RUN=false but BUFFER_ACCESS_TOKEN is empty")
            missing = sorted({p.platform for p in posts if not p.channel_id})
            if missing:
                raise PublishError(
                    "BUFFER_CHANNEL_IDS has no channel for: " + ", ".join(missing)
                    + " (format: tiktok=<id>,instagram=<id>,youtube_shorts=<id>)"
                )
            if not self.cfg.public_base_url:
                raise PublishError(
                    "PUBLIC_BASE_URL is not set. Buffer fetches the video from a public URL - "
                    "serve ./output (uvicorn clippedai.web:app) and set PUBLIC_BASE_URL."
                )

    @staticmethod
    def write_posts(posts: Sequence[PlannedPost], path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps([p.as_dict() for p in posts], ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return path


def _get_platforms(secrets: Secrets) -> List[str]:
    configured = (secrets.buffer_channel_ids or "").lower()
    checks = {
        "tiktok": "tiktok" in configured,
        "instagram": "instagram" in configured,
        "youtube_shorts": "youtube" in configured,
    }
    found = [platform for platform, present in checks.items() if present]
    return found or ["tiktok", "instagram", "youtube_shorts"]


def _hashtags_from_text(text: str) -> List[str]:
    import re

    return re.findall(r"#\w+", text or "")[:8]
