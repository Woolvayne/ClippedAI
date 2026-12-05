"""Command line interface: ``python -m clippedai <command>``.

    python -m clippedai run --url "https://www.youtube.com/watch?v=…"      # URL in
    python -m clippedai run --file input/talk.mp4                          # local file
    python -m clippedai run --url … --no-render                           # plan only (no ffmpeg)
    python -m clippedai serve --port 8000                                  # web UI + /media
    python -m clippedai selftest                                           # 10 s render check
    python -m clippedai publish --out-dir output/2026-01-01-120000         # (re)plan posts
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import ConfigError, load_config, load_secrets
from .utils import setup_logging


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clippedai", description="Long video in, scheduled Shorts out.")
    parser.add_argument("--config", default=None, help="path to config.yaml (default: ./config.yaml)")
    parser.add_argument("--brand-name", default=None, help="override BRAND_NAME for this run")
    parser.add_argument("--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="process one video (URL or file)")
    run.add_argument("--url", default=None, help="YouTube (or other) URL")
    run.add_argument("--file", default=None, help="local video file")
    run.add_argument("--input", default=None, help="URL or file (alias for --url/--file)")
    run.add_argument("--no-render", action="store_true", help="skip ffmpeg (plan + copy only)")
    run.add_argument("--no-publish", action="store_true", help="skip the publishing step")
    run.add_argument("--no-dry-run", action="store_true", help="actually publish (needs DRY_RUN=false setup)")
    run.add_argument("--out-root", default=None, help="output directory (default: ./output)")
    run.add_argument("--run-id", default=None)
    run.add_argument("--emoji-mode", choices=("dictionary", "llm"), default=None)

    serve = sub.add_parser("serve", help="start the FastAPI web page (and optionally a local HTTPS tunnel)")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument(
        "--tunnel",
        choices=("cloudflared", "none"),
        default="cloudflared",
        help="public HTTPS tunnel for Buffer uploads (default: cloudflared quick tunnel)",
    )

    self_test = sub.add_parser("selftest", help="render a 10 s test clip with all features")
    self_test.add_argument("--out-root", default=None)

    publish = sub.add_parser("publish", help="plan/schedule posts for already rendered clips")
    publish.add_argument("--out-dir", required=True, help="run directory containing clip folders")
    publish.add_argument("--no-dry-run", action="store_true")
    return parser


def _start_cloudflared_tunnel(port: int, logger, overrides: dict):
    """Start ``cloudflared tunnel --url http://127.0.0.1:<port>`` and print the public HTTPS URL.

    Useful on Windows or on a VPS without a domain: the quick tunnel needs no account and gives a
    ``https://*.trycloudflare.com`` URL that Buffer can fetch. Returns the process or ``None``.
    """
    import re
    import shutil
    import subprocess
    import threading

    binary = shutil.which("cloudflared")
    if not binary:
        logger.warning(
            "cloudflared not found - continuing without a public tunnel. "
            "Install it (https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/) "
            "or use Caddy with SITE_ADDRESS=<domain> for HTTPS."
        )
        return None
    cmd = [binary, "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"]
    logger.info("Starting Cloudflare quick tunnel: %s", " ".join(cmd))
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    found = {"url": ""}

    def pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
            if match and not found["url"]:
                found["url"] = match.group(0)
                print(f"\n  PUBLIC HTTPS URL: {found['url']}")
                print(f"  Clip media:       {found['url']}/media/<file>.mp4")
                if overrides.get("PUBLIC_BASE_URL") in (None, ""):
                    logger.info("Set PUBLIC_BASE_URL=%s for Buffer publishing", found["url"])
                print()
                logger.info("Public HTTPS URL: %s (set PUBLIC_BASE_URL=%s)", found["url"], found["url"])
    threading.Thread(target=pump, daemon=True).start()
    return proc


def _apply_overrides(args) -> dict:
    overrides = {}
    if getattr(args, "brand_name", None):
        overrides["BRAND_NAME"] = args.brand_name
    if getattr(args, "emoji_mode", None):
        overrides["EMOJI_MODE"] = args.emoji_mode
    return overrides


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    logger = setup_logging(args.verbose)
    command = args.command or "run"
    overrides = _apply_overrides(args)

    try:
        if command == "serve":
            import uvicorn

            tunnel = None
            if args.tunnel == "cloudflared":
                tunnel = _start_cloudflared_tunnel(args.port, logger, overrides)
            try:
                uvicorn.run("clippedai.web:app", host=args.host, port=args.port, log_level="info")
            finally:
                if tunnel:
                    tunnel.terminate()
            return 0

        cfg = load_config(
            Path(args.config) if args.config else None,
            allow_placeholder=True,
            overrides=overrides,
        )

        if command == "selftest":
            from .pipeline import self_test
            from .utils import probe_video

            if cfg.is_brand_placeholder:
                overrides.setdefault("BRAND_NAME", "ClippedAI Testkanal")
                cfg = load_config(
                    Path(args.config) if args.config else None, allow_placeholder=True, overrides=overrides
                )
            cfg.dry_run = True
            out_root = Path(args.out_root or "output")
            video = self_test(out_root, cfg)
            info = probe_video(video)
            print(f"\nSelf-test clip: {video}")
            print(f"  resolution: {info['width']}x{info['height']}  duration: {info['duration']:.1f}s")
            ok = info["width"] == cfg.render_width and info["height"] == cfg.render_height
            print("  RESULT:", "OK" if ok else "UNEXPECTED SIZE")
            return 0 if ok else 1

        if command == "publish":
            from .publish import Publisher

            out_dir = Path(args.out_dir)
            if not out_dir.exists():
                raise ConfigError(f"{out_dir} does not exist")
            cfg.assert_ready()
            secrets = load_secrets()
            publisher = Publisher(cfg, secrets, logger=logger)
            clips = []
            for folder in sorted(p for p in out_dir.iterdir() if p.is_dir()):
                meta_file = folder / "metadata.json"
                if not meta_file.exists():
                    continue
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                video = folder / meta.get("video", "")
                if not video.name or not video.exists():
                    continue
                clips.append(
                    {
                        "clip_id": meta.get("clip_id", folder.name),
                        "video_path": str(video),
                        "post_text": meta.get("post_text", {}),
                        "title": meta.get("title", ""),
                    }
                )
            posts = publisher.plan(clips)
            publisher.run(posts, posts_file=out_dir / "posts.json", dry_run=not args.no_dry_run)
            print(f"posts.json written to {out_dir / 'posts.json'}")
            return 0

        # ---- run ------------------------------------------------------
        source = args.url or args.file or args.input
        if not source:
            raise ConfigError("Nothing to process: pass --url <youtube-url> or --file <path>.")
        # fail fast *before* downloading when the channel name is still a placeholder
        cfg.assert_ready()
        cfg.dry_run = False if args.no_dry_run else cfg.dry_run

        from .pipeline import Pipeline, PipelineError
        from .source import InputError

        pipeline = Pipeline(cfg, progress=lambda stage, info: logger.info("stage=%s %s", stage, info))
        try:
            result = pipeline.run(
                source,
                out_root=Path(args.out_root) if args.out_root else None,
                run_id=args.run_id,
                render=not args.no_render,
                publish=not args.no_publish,
                dry_run=cfg.dry_run,
            )
        except (InputError, PipelineError) as exc:
            logger.error("%s", exc)
            return 2

        print("\n" + "=" * 70)
        print(f"Run {result.run_id} -> {result.out_dir}")
        for clip in result.clips:
            state = "ok" if clip.video_path else f"FAILED ({clip.error[:120]})"
            print(f"  {clip.clip_id}: {(clip.copy.title if clip.copy else clip.hook_title)} [{state}]")
        if result.posts_file:
            print(f"  posts: {len(result.posts)} planned -> {result.posts_file} (dry_run={result.dry_run})")
        print("=" * 70)
        print(pipeline.timer.summary())
        return 0 if result.ok else 1
    except ConfigError as exc:
        logger.error("Configuration problem: %s", exc)
        print("\nHint: set BRAND_NAME in config.yaml (or use --brand-name \"Mein Kanal\").", file=sys.stderr)
        return 3
    except KeyboardInterrupt:  # pragma: no cover
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
