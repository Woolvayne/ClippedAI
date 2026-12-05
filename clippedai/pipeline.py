"""End-to-end orchestration: URL/local file in, clips + metadata + planned posts out."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import assets as assets_mod
from .captions import EmojiDictionary
from .config import Config, Secrets, load_secrets
from .groq_client import GroqClient, GroqError, Transcript, Word, extract_audio_wav
from .llm import ClipCopy, ClipPlan, generate_copy, select_clips
from .publish import PlannedPost, Publisher
from .render import (
    RenderPlan,
    brand_overlay_inputs,
    build_plan,
    render_clip,
    self_test_source,
)
from .source import Source, resolve_source
from .utils import Timer, ensure_dir, get_logger, probe_video, safe_name


class PipelineError(RuntimeError):
    """A pipeline step failed in a way the caller must report to the user."""


@dataclass
class ClipResult:
    clip_id: str
    index: int
    start: float
    end: float
    score: float
    hook_title: str
    clip_dir: Path
    video_path: Optional[Path] = None
    copy: Optional[ClipCopy] = None
    plan: Optional[RenderPlan] = None
    error: str = ""

    def metadata(self, *, cfg: Config, source: Source) -> Dict[str, Any]:
        copy = self.copy
        return {
            "clip_id": self.clip_id,
            "index": self.index,
            "source": {
                "title": source.title,
                "id": source.source_id,
                "kind": source.kind,
                "url": source.url,
            },
            "start": round(self.start, 2),
            "end": round(self.end, 2),
            "duration": round(self.end - self.start, 2),
            "score": self.score,
            "hook_title": self.hook_title,
            "title": copy.title if copy else self.hook_title,
            "description": copy.description if copy else "",
            "hashtags": copy.hashtags if copy else [],
            "post_text": copy.post_text if copy else {},
            "copy_source": copy.source if copy else "none",
            "video": self.video_path.name if self.video_path else "",
            "captions": {
                "ass": self.plan.ass_path.name if self.plan else "",
                "srt": self.plan.srt_path.name if self.plan else "",
                "font": self.plan.font_name if self.plan else "",
                "emoji": [p.emoji for p in (self.plan.phrases if self.plan else []) if p.emoji],
                "y_ratio": cfg.caption_y_ratio,
            },
            "brand": {"name": cfg.brand_name, "enabled": cfg.brand_enabled},
            "render": {
                "width": cfg.render_width,
                "height": cfg.render_height,
                "crf": cfg.render_crf,
                "preset": cfg.render_preset,
            },
            "error": self.error,
        }


@dataclass
class PipelineResult:
    run_id: str
    source: Optional[Source] = None
    out_dir: Optional[Path] = None
    clips: List[ClipResult] = field(default_factory=list)
    posts: List[PlannedPost] = field(default_factory=list)
    posts_file: Optional[Path] = None
    dry_run: bool = True
    timings: List[Any] = field(default_factory=list)
    language: str = ""
    transcript_words: int = 0

    @property
    def ok(self) -> bool:
        return bool(self.clips) and all(c.video_path for c in self.clips)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "out_dir": str(self.out_dir) if self.out_dir else "",
            "dry_run": self.dry_run,
            "language": self.language,
            "transcript_words": self.transcript_words,
            "source": {
                "title": self.source.title if self.source else "",
                "kind": self.source.kind if self.source else "",
                "url": self.source.url if self.source else "",
            },
            "clips": [
                {
                    "clip_id": c.clip_id,
                    "title": c.copy.title if c.copy else c.hook_title,
                    "duration": round(c.end - c.start, 2),
                    "video": str(c.video_path) if c.video_path else "",
                    "error": c.error,
                }
                for c in self.clips
            ],
            "posts_file": str(self.posts_file) if self.posts_file else "",
            "posts": [p.as_dict() for p in self.posts],
            "timings": [{"step": t.name, "seconds": round(t.seconds, 2)} for t in self.timings],
        }


class Pipeline:
    """The main entry point used by the CLI and the web app."""

    def __init__(
        self,
        cfg: Config,
        *,
        secrets: Optional[Secrets] = None,
        groq: Optional[GroqClient] = None,
        publisher: Optional[Publisher] = None,
        logger: Optional[logging.Logger] = None,
        progress: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ) -> None:
        self.cfg = cfg
        self.secrets = secrets if secrets is not None else load_secrets()
        self.logger = logger or get_logger()
        self.timer = Timer(self.logger)
        self.progress = progress or (lambda stage, info: None)
        cfg.assert_ready()
        if groq is None and self.secrets.groq_api_key:
            groq = GroqClient(
                self.secrets.groq_api_key,
                base_url=cfg.groq_base_url,
                chat_model=cfg.groq_chat_model,
                whisper_model=cfg.whisper_model,
                logger=self.logger,
            )
        self.groq = groq
        self.publisher = publisher or Publisher(cfg, self.secrets, logger=self.logger)
        self._dictionary: Optional[EmojiDictionary] = None

    # ------------------------------------------------------------------
    @property
    def dictionary(self) -> EmojiDictionary:
        if self._dictionary is None:
            self._dictionary = EmojiDictionary.load()
        return self._dictionary

    def _emit(self, stage: str, **info: Any) -> None:
        try:
            self.progress(stage, info)
        except Exception:  # pragma: no cover - UI callbacks must never break the run
            self.logger.debug("progress callback failed", exc_info=True)

    # ------------------------------------------------------------------
    def run(
        self,
        source_input: str,
        *,
        out_root: Optional[Path] = None,
        run_id: Optional[str] = None,
        render: bool = True,
        publish: bool = True,
        dry_run: Optional[bool] = None,
        transcript: Optional[Transcript] = None,
    ) -> PipelineResult:
        run_id = run_id or time.strftime("%Y%m%d-%H%M%S")
        out_root = ensure_dir(Path(out_root or self.cfg.output_dir))
        work_root = ensure_dir(Path(self.cfg.work_dir) / run_id)
        result = PipelineResult(run_id=run_id, dry_run=self.cfg.dry_run if dry_run is None else dry_run)
        self._emit("start", run_id=run_id, source=source_input)

        # 1 - input ------------------------------------------------------
        with self.timer.step("input"):
            result.source = resolve_source(source_input, work_root, logger=self.logger)
        result.language = self.cfg.language
        self._emit("input_done", title=result.source.title, kind=result.source.kind)
        source = result.source

        # 2 - transcription ---------------------------------------------
        if transcript is None:
            with self.timer.step("transcription", f"{self.cfg.whisper_model}"):
                audio = extract_audio_wav(source.path, work_root / "audio.wav")
                self._emit("transcribing")
                if self.groq is None:
                    raise PipelineError(
                        "GROQ_API_KEY is missing - Whisper transcription runs through the Groq API "
                        "(or inject a transcript in tests)."
                    )
                try:
                    transcript = self.groq.transcribe_audio(audio, work_dir=work_root)
                except GroqError as exc:
                    raise PipelineError(f"Transcription failed: {exc}") from exc
                try:
                    audio.unlink()
                except OSError:
                    pass
        if not transcript.words and not transcript.text:
            raise PipelineError("The transcript is empty - is there speech in the video?")
        result.transcript_words = len(transcript.words)
        (work_root / "transcript.json").write_text(
            json.dumps(transcript.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self._emit("transcribed", words=result.transcript_words)

        # 3 - clip selection --------------------------------------------
        info = probe_video(source.path)
        total = source.duration or info["duration"]
        with self.timer.step("clip_selection"):
            plans: List[ClipPlan] = select_clips(
                self.groq, transcript, source.title, self.cfg,
                total_duration=total, logger=self.logger,
            )
        if not plans:
            raise PipelineError("No usable clip found (check CLIP_MIN_SEC / CLIP_MAX_SEC).")
        self._emit("clips_selected", count=len(plans), clips=[p.__dict__ for p in plans])

        # 4 - branding assets -------------------------------------------
        brand_logo = brand_text = None
        if self.cfg.brand_enabled:
            with self.timer.step("branding_assets"):
                brand_logo, brand_text, _ = brand_overlay_inputs(
                    self.cfg, out_dir=work_root, logger=self.logger
                )
        font_name, font_file = assets_mod.resolve_font(self.cfg, "caption")
        if self.cfg.caption_font not in ("", font_name):
            self.logger.info("Caption font %r resolved to %r", self.cfg.caption_font, font_name)

        # 5 - per clip ---------------------------------------------------
        for index, plan in enumerate(plans, 1):
            clip_id = f"{run_id}-{index:02d}"
            clip_dir = ensure_dir(out_root / clip_id)
            item = ClipResult(
                clip_id=clip_id,
                index=index,
                start=plan.start,
                end=plan.end,
                score=plan.score,
                hook_title=plan.title or f"Clip {index}",
                clip_dir=clip_dir,
            )
            result.clips.append(item)
            try:
                clip_words = transcript.words_between(plan.start, plan.end) or transcript.words
                clip_text = transcript.text_between(plan.start, plan.end) or " ".join(w.word for w in clip_words)

                # copy BEFORE rendering so metadata.json exists even if ffmpeg fails
                with self.timer.step(f"copy[{clip_id}]"):
                    item.copy = generate_copy(
                        self.groq,
                        clip_text=clip_text,
                        hook_title=item.hook_title,
                        video_title=source.title,
                        cfg=self.cfg,
                        logger=self.logger,
                    )
                with self.timer.step(f"captions[{clip_id}]"):
                    item.plan = build_plan(
                        words=clip_words,
                        clip_start=plan.start,
                        clip_end=plan.end,
                        cfg=self.cfg,
                        out_dir=clip_dir,
                        src_size=(info["width"], info["height"]),
                        dictionary=self.dictionary,
                        groq=self.groq,
                        logger=self.logger,
                        logo=brand_logo,
                        brand_text=brand_text,
                        font_name=font_name,
                    )
                if render:
                    with self.timer.step(f"render[{clip_id}]"):
                        video_path = clip_dir / f"{safe_name(item.copy.title if item.copy else clip_id)}.mp4"
                        try:
                            render_clip(
                                source=source.path,
                                plan=item.plan,
                                cfg=self.cfg,
                                out_path=video_path,
                                start=plan.start,
                                end=plan.end,
                                src_size=(info["width"], info["height"]),
                                has_audio=info["has_audio"],
                                font_file=font_file,
                                logger=self.logger,
                            )
                            item.video_path = video_path
                        except Exception as exc:  # keep the metadata, report the failure
                            item.error = str(exc)[:800]
                            self.logger.error("Rendering %s failed: %s", clip_id, exc)
            except Exception as exc:  # noqa: BLE001
                item.error = str(exc)[:800]
                self.logger.exception("Clip %s failed: %s", clip_id, exc)
            # metadata.json next to the clip (with the German copy)
            (clip_dir / "metadata.json").write_text(
                json.dumps(item.metadata(cfg=self.cfg, source=source), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._emit("clip_done", clip_id=clip_id, video=str(item.video_path or ""), error=item.error)

        result.out_dir = out_root

        # 6 - publishing -------------------------------------------------
        if publish:
            clips_payload = [
                {
                    "clip_id": c.clip_id,
                    "video_path": str(c.video_path),
                    "post_text": c.copy.post_text if c.copy else {},
                    "title": c.copy.title if c.copy else c.hook_title,
                }
                for c in result.clips
                if c.video_path
            ]
            with self.timer.step("publishing"):
                try:
                    posts = self.publisher.plan(clips_payload)
                    result.posts = self.publisher.run(
                        posts, posts_file=out_root / "posts.json", dry_run=result.dry_run
                    )
                except Exception as exc:  # publishing must never lose the rendered clips
                    self.logger.error("Publishing aborted: %s", exc)
                    try:
                        self.publisher.write_posts(result.posts, out_root / "posts.json")
                    except Exception:  # pragma: no cover
                        pass
            result.posts_file = out_root / "posts.json"
            result.posts_file = out_root / "posts.json"
            self._emit(
                "published",
                dry_run=result.dry_run,
                scheduled=sum(1 for p in result.posts if p.status == "scheduled"),
                failed=sum(1 for p in result.posts if p.status == "failed"),
            )

        (out_root / "run.json").write_text(
            json.dumps(result.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        result.timings = self.timer.steps
        self.logger.info("Step timings:\n%s", self.timer.summary())
        self._emit("done", out_dir=str(out_root))
        return result


def run_pipeline(
    source: str,
    *,
    cfg: Optional[Config] = None,
    **kwargs: Any,
) -> PipelineResult:
    """Convenience wrapper: ``run_pipeline("https://youtu.be/…")``."""
    if cfg is None:
        from .config import load_config

        cfg = load_config()
    return Pipeline(cfg).run(source, **kwargs)


def self_test(out_root: Path, cfg: Config, *, seconds: float = 10.0) -> Path:
    """Build a synthetic source and render a 10 s clip with every feature enabled."""
    out_root = ensure_dir(Path(out_root))
    source = self_test_source(out_root / "selftest_source.mp4", seconds=seconds)
    info = probe_video(source)
    words: List[Word] = []
    script = [
        ("Das", "ist", "der", "Beweis"), ("Geld", "kommt", "nicht", "von", "allein"),
        ("Ich", "habe", "es", "einfach", "gemacht"), ("Und", "du", "kannst", "das", "auch"),
        ("Feuer", "im", "Kopf"), ("Jeden", "Tag", "ein", "bisschen", "besser"),
    ]
    timeline = 0.0
    for group in script:
        for word in group:
            words.append(Word(word, round(timeline, 2), round(timeline + 0.32, 2)))
            timeline += 0.36
        timeline += 0.25
    out_dir = ensure_dir(out_root / "selftest-clip")
    logo, brand_text, _ = brand_overlay_inputs(cfg, out_dir=out_root)
    font_name, font_file = assets_mod.resolve_font(cfg, "caption")
    plan = build_plan(
        words=words,
        clip_start=0.0,
        clip_end=min(seconds, timeline),
        cfg=cfg,
        out_dir=out_dir,
        src_size=(info["width"], info["height"]),
        dictionary=EmojiDictionary.load(),
        logo=logo,
        brand_text=brand_text,
        font_name=font_name,
    )
    video = out_dir / "selftest_clip.mp4"
    render_clip(
        source=source,
        plan=plan,
        cfg=cfg,
        out_path=video,
        start=0.0,
        end=min(seconds, timeline),
        src_size=(info["width"], info["height"]),
        has_audio=info["has_audio"],
        font_file=font_file,
    )
    return video
