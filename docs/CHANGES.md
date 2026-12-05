# Changed and added files

Nothing in `main.py`, `website/` or `.github/` was touched - the original clipsai pipeline keeps
working exactly as before. `docs/EXISTING_STRUCTURE.md` is the STEP 0 analysis; this file is the
file-by-file change list.

## Added

| File | Purpose |
|---|---|
| `config.yaml` | single settings file (branding, captions, emoji, models, clip limits, schedule, DRY_RUN, render) |
| `clippedai/__init__.py` | package marker, version |
| `clippedai/config.py` | YAML settings + `.env` secrets, validation, colour helpers, placeholder guard, PyYAML-optional parser |
| `clippedai/utils.py` | logging + redaction, per-step `Timer`, ffmpeg/ffprobe discovery (imageio-ffmpeg fallback), `probe_video` with ffmpeg-only fallback, ASS/SRT time helpers |
| `clippedai/source.py` | YouTube URL / local file / other URL → local file (yt-dlp), clear "IP blocked, upload locally" message, cookies/proxy support |
| `clippedai/groq_client.py` | Groq Whisper (`verbose_json`, `timestamp_granularities=["word"]`), FFmpeg chunking with merged timestamps, chat + JSON validation with one strict retry, `extract_json` |
| `clippedai/llm.py` | clip selection prompt/validation/snapping/de-overlap + heuristic fallback, German copy prompt/validation/template fallback, LLM emoji mode with single-emoji validation |
| `clippedai/emoji.json` | 454 keywords (German + English) → 178 emoji |
| `clippedai/captions.py` | phrase grouping (2-4 words), font-metric wrapping, Emoji-Drop ASS (pop + karaoke + `\N` breaks), emoji spacing, SRT export |
| `clippedai/assets.py` | logo from SVG (CairoSVG → rsvg-convert → Pillow), brand text PNG with outline, colour emoji PNG rasteriser + cache, font resolution/fallback |
| `clippedai/render.py` | single-pass FFmpeg graph (crop/blur-bars, emoji overlays with pop, ASS burn-in, branding), `self_test_source`, `render_clip` |
| `clippedai/publish.py` | Buffer GraphQL (`createPost`, `customScheduled`), YouTube Data API upload, slot calculation, `posts.json`, DRY_RUN |
| `clippedai/pipeline.py` | orchestration (input → transcript → clips → copy → captions → render → publish), per-clip `metadata.json`/`run.json`, timings, `self_test` |
| `clippedai/web.py` | FastAPI: one-field form, upload, job polling API, `/media/<file>.mp4` public hosting for Buffer |
| `clippedai/templates/index.html` | the minimal web page (branding placeholder hint, job log, clip links) |
| `clippedai/__main__.py` | CLI: `run`, `serve`, `selftest`, `publish`, `--brand-name`, `--no-render`, `--no-dry-run` |
| `assets/logo.svg` | neutral, self-drawn play badge (no YouTube trademark) |
| `assets/NotoColorEmoji.ttf`, `assets/NotoColorEmoji-LICENSE.txt` | bundled emoji font (OFL 1.1) so Pillow rasterising works without system packages |
| `tests/conftest.py` | hermetic config, fake Groq (chat + Whisper), fake Buffer GraphQL session, lavfi sample video |
| `tests/test_render.py` | test 1 - 10 s clip with all features, ffprobe checks 1080x1920, ASS/animation/emoji assertions |
| `tests/test_pipeline.py` | test 2 - full pipeline with mocked Groq/Buffer → `posts.json` fields, live-mode GraphQL shape, failure paths |
| `tests/test_emoji.py` | test 3 - invalid emoji JSON → dictionary fallback, single-emoji validation, spacing |
| `tests/test_input_and_llm.py` | URL/file input, blocked-download message, clip snapping/overlap, copy validation/fallback |
| `tests/test_chunking.py` | Groq audio chunking: split, per-chunk transcription, merged/offset timestamps, cleanup |
| `tests/test_web_and_config.py` | config validation, colour conversion, Buffer channel parsing, schedule slots, YouTube backend (stubbed), FastAPI routes incl. upload |
| `Dockerfile` | CPU-only image: ffmpeg + libass, DejaVu, Noto Color Emoji, libcairo2, non-root user, `legacy` stage for `main.py` |
| `docker-compose.yml` | web UI on :8000, volumes for output/input/work/config |
| `pytest.ini`, `run_demo_local.sh` | test config and offline demo |
| `docs/EXISTING_STRUCTURE.md`, `docs/CHANGES.md` | STEP 0 summary and this list |

## Changed

| File | Change |
|---|---|
| `README.md` | new sections (two pipelines, VPS/Docker setup, BRAND_NAME + logo, emoji font, commands, DRY_RUN, Buffer/YouTube, caption rendering, yt-dlp blocking, config reference, tests); legacy sections kept, marked as such, project structure updated |
| `requirements.txt` | new core deps (pyyaml, requests, yt-dlp, Pillow, cairosvg, fastapi, uvicorn, jinja2, python-multipart, google-api-python-client, pytest) while keeping every legacy clip. The clipsai line lost its `# comment` (a `#` inside a requirement line is parsed as a flag) |
| `.env.example` | new secrets (Buffer, YouTube, PUBLIC_BASE_URL, yt-dlp cookies/proxy) plus the legacy HuggingFace settings |
| `.gitignore` | `.env.*`, token files, `work/`, `output/*`, `assets/emoji/`, `assets/logo.png` |
| `assets/logo.png` | generated at runtime from `assets/logo.svg` (git-ignored) |

## Not changed on purpose

* `main.py` - the existing feature set (clipsai transcription, engagement scoring, pyannote resize,
  the old subtitle style, Groq "viral title", `safe_filename`) is untouched.
* `fonts/`, `website/`, `.github/workflows/deploy-pages.yml`, `LICENSE`.

## Update 2 - öffentliche HTTPS-URL (Caddy) + Windows-Installer

| Datei | Änderung |
|-------|----------|
| `Caddyfile` | **neu** – Reverse Proxy vor `clippedai:8000`, automatisches HTTPS über `SITE_ADDRESS`/`ACME_EMAIL`, HTTP→HTTPS-Redirect, HSTS/nosniff, 24 h `Cache-Control` und `Accept-Ranges` auf `/media/*`, 2 GB Request-Limit, langes `read_timeout`/`write_timeout` für große Uploads im Web-UI |
| `docker-compose.yml` | **überarbeitet** – zweiter Service `caddy` (Ports 80/443/443-udp, `caddy_data`/`caddy_config`-Volumes für Zertifikate), `clippedai` nur noch auf `127.0.0.1:8000` gebunden, Healthcheck über `/api/health` |
| `clippedai/config.py` | `public_base_url_from_site()` – leitet `PUBLIC_BASE_URL=https://<SITE_ADDRESS>` ab, wenn die Variable fehlt (IP-Adressen und `:80` werden bewusst ignoriert) |
| `clippedai/__main__.py` | `serve --tunnel {cloudflared,none}` – startet optional einen Cloudflare-Quick-Tunnel und gibt die öffentliche HTTPS-URL aus (Windows/ohne Domain) |
| `install-windows.bat` | **neu** – vollständige Windows-Installation: winget (Git, Python 3.11, FFmpeg, Caddy, cloudflared), Fallback-Downloads, venv + `requirements-core.txt`, Noto-Color-Emoji + DejaVu, `.env`/`config.yaml`-Konfiguration, Selbsttest, Start-/Hilfsskripte |
| `tools/make_windows_starters.py` | **neu** – schreibt `ClippedAI starten.bat`, `Clip aus Link.bat`, `Clip aus Datei.bat`, `Tests ausfuehren.bat`, `Befehle.bat` (ASCII + CRLF, kein cmd-Escaping im Installer) |
| `requirements-core.txt` | **neu** – CPU-only Kernabhängigkeiten ohne Torch/clipsai; `Dockerfile` und Windows-Installer nutzen sie, `requirements.txt` inkludiert sie per `-r` |
| `Dockerfile` | installiert `requirements-core.txt` direkt statt `requirements.txt` zu filtern; `curl` für den Healthcheck |
| `.env.example` | neue Blöcke `SITE_ADDRESS`, `ACME_EMAIL`; `PUBLIC_BASE_URL` wird aus `SITE_ADDRESS` abgeleitet |
| `.gitattributes` | **neu** – `*.bat` immer CRLF |
| `tests/test_web_and_config.py` | +5 Tests: URL-Ableitung aus `SITE_ADDRESS`, Vorrang von `PUBLIC_BASE_URL`, Compose/Caddyfile-Wächter |
| `tests/test_windows_installer.py` | **neu** – 10 Tests: ASCII/BOM, Labels, Klammer-Balance, Pflichtschritte, keine Secrets im Log, Generator-Skripte |
| `README.md` | Caddy/HTTPS-Abschnitt im Docker-Teil, „Public HTTPS URL without Docker“, neuer Windows-Abschnitt mit Schritttabelle und Schaltern |

Nicht geändert: Rendering, Caption-/Emoji-Geometrie, Groq- und Buffer-Integration, `main.py`.

### Fix: Setup-Fenster schloss sich sofort

* Das Skript startet sich bei Doppelklick selbst in einem Kindprozess (`/__auto`); das Elternfenster
  pausiert **immer**, auch wenn cmd mitten im Skript mit einem Syntaxfehler abbricht.
* Ursachen behoben: PowerShell-Einzeiler mit `)` standen innerhalb von `if (...)`-Blöcken (cmd zählt
  Klammern auch in Anführungszeichen → „was unexpected at this time“) und `call :info` kollidierte mit
  `INFO.COM`. Alle Blöcke sind aufgelöst, Unterroutinen heißen `:note`, `:ok`, `:warn`, `:fail`.
* `set /p`-Abfragen liegen nur noch in Unterroutinen; die Registry-PATH-Abfrage ist durch
  `:fix_tool_paths` ersetzt (dort stehen `&` und Klammern, die cmd zerlegt).
* PowerShell bekommt Werte über `$env:`-Variablen statt über die Kommandozeile (Sonderzeichen wie
  `&` in Tokens brechen sonst die Zeile), und `exit 0` verhindert cmd-Fehler durch native stderr-Ausgaben.
* Neuer Schalter `/Debug`; Tests decken Struktur, Labels, Klammerbalance und den Fensterschutz ab.

### Neu: `uninstall-windows.bat`

| Datei | Änderung |
|-------|----------|
| `uninstall-windows.bat` | **neu** – vollständige Deinstallation: Prozesse (Server/Caddy/cloudflared) beenden, PATH bereinigen, Clips sichern, `%LOCALAPPDATA%\ClippedAI*` löschen, optional Zertifikate und winget-Pakete; Sicherheitsabfrage „JA", Fensterschutz wie im Setup, Protokoll in `%USERPROFILE%\clippedai-uninstall.log` |
| `tests/test_windows_installer.py` | +5 Tests für den Uninstaller (ASCII/Klammern, Labels/Fensterschutz, Pflichtschritte, vorsichtige Standardwerte, manuelle Restarbeiten) |
| `README.md` | Abschnitt „Windows: deinstallieren" mit Schritttabelle und Schaltern |
