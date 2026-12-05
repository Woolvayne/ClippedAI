# ClippedAI - AI-Powered YouTube Shorts Generator

[![Python](https://img.shields.io/badge/Python-3.8+-blue.svg)](https://www.python.org/downloads/)
[![Status](https://img.shields.io/badge/Status-Active-brightgreen.svg)]()

**Open-source alternative to OpusClip** - Transform long-form videos into engaging YouTube Shorts automatically using AI-powered transcription, clip detection, and viral title generation. Built on the powerful [clipsai](https://github.com/ClipsAI/clipsai) library.

## Features

- **Smart Clip Detection**: AI identifies the most engaging moments in your videos
- **Auto-Resize**: Automatically crops videos to 9:16 aspect ratio for YouTube Shorts
- **Animated Subtitles**: Clean, bold subtitles with smart styling (white text, yellow for numbers/currency)
- **Viral Title Generation**: AI generates catchy, titles optimized for engagement
- **Transcription Caching**: Save time by reusing existing transcriptions
- **Multiple Video Support**: Process multiple videos in one session
- **Engagement Scoring**: Intelligent clip selection based on content engagement metrics

## Two pipelines in one repository

| | `main.py` (original, untouched) | `clippedai/` (new, CPU-only) |
|---|---|---|
| Input | mp4 dropped into `input/`, interactive prompts | YouTube URL **or** local file, CLI + web form |
| Transcription | local Whisper via clipsai (+ pyannote diarisation) | Groq `whisper-large-v3-turbo`, word timestamps, chunking |
| Clip selection | clipsai ClipFinder + engagement score | Groq chat model, strict JSON, word-boundary snapping |
| Captions | static white/yellow ASS, top centre | **Emoji-Drop**: 2-4 word phrases that pop in, karaoke highlight, emoji overlays |
| Branding | none | play icon + channel name, top left, whole clip |
| Output | whatever the speaker crop produced | fixed **1080x1920**, CRF/preset from `config.yaml`, one ffmpeg pass |
| Copy | one "viral" title | German title, description, 5-8 hashtags, per-platform post texts |
| Publishing | none | Buffer or YouTube Data API, **DRY_RUN by default** |

Everything below describes the new pipeline. The original instructions still work unchanged.
Design notes and the file-by-file change list are in [`docs/EXISTING_STRUCTURE.md`](docs/EXISTING_STRUCTURE.md)
and [`docs/CHANGES.md`](docs/CHANGES.md).

## Setup on a VPS with Docker

```bash
git clone <your-fork> clippedai && cd clippedai

# 1) DNS: point an A/AAAA record (e.g. clips.example.com) at this server's public IP.

# 2) secrets + public URL
cp .env.example .env
$EDITOR .env            # GROQ_API_KEY, BUFFER_ACCESS_TOKEN, BUFFER_CHANNEL_IDS
                        # SITE_ADDRESS=clips.example.com   ACME_EMAIL=du@example.com

# 3) branding + schedule
$EDITOR config.yaml     # BRAND_NAME: "Mein Kanal", SCHEDULE_TIMES, DRY_RUN …

# 4) bring up ClippedAI + Caddy (automatic HTTPS)
docker compose up -d --build
```

The stack is **ClippedAI + Caddy**:

```
Browser / Buffer ──443/80──► caddy (Let's Encrypt cert, http→https redirect) ──► clippedai:8000
```

* `SITE_ADDRESS=clips.example.com` → `https://clips.example.com` with an automatic, auto-renewed
  certificate. Caddy needs ports **80 and 443** open (`ufw allow 80,443/tcp`) and the DNS record
  in place *before* the first start.
* `SITE_ADDRESS=:80` → plain HTTP only (servers without a domain; no certificate).
* `SITE_ADDRESS=localhost` → local HTTPS with Caddy's internal CA (development).
* Certificates live in the `caddy_data` volume - do not delete it, or Caddy re-requests certs
  (Let's Encrypt rate limit).
* `PUBLIC_BASE_URL` is derived automatically from `SITE_ADDRESS` (`https://<SITE_ADDRESS>`), so
  Buffer gets `https://clips.example.com/media/<clip>.mp4`. Set `PUBLIC_BASE_URL` explicitly if the
  media is served from a CDN/bucket instead.
* The app itself only binds `127.0.0.1:8000` in compose - nothing bypasses TLS.
* `docker compose logs -f caddy` shows certificate issuance; `/media/*` responses get a 24 h
  `Cache-Control` header so Buffer's fetches stay cheap.

Requirements: x86_64/arm64 Linux, **no GPU**, 2 vCPU / 2 GB RAM is enough for 1080x1920 renders
(ffmpeg is the only heavy part).

Without Docker (Ubuntu/Debian):

```bash
sudo apt update && sudo apt install -y ffmpeg fonts-dejavu-core fonts-noto-color-emoji libcairo2
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt          # clipsai/torch are only needed for main.py
cp .env.example .env && $EDITOR .env
python -m clippedai selftest             # renders a 10 s clip with every feature, no API key needed
python -m clippedai serve --port 8000    # local UI + public Cloudflare tunnel (see below)
```

### Public HTTPS URL without Docker (or on Windows)

Buffer only accepts public HTTPS media URLs. Two options:

```bash
# A) Caddy directly on the host (same Caddyfile works without Docker)
caddy run --config Caddyfile --adapter caddyfile   # needs SITE_ADDRESS + ACME_EMAIL in the env

# B) Cloudflare quick tunnel - no account, no DNS, works on Windows too
python -m clippedai serve --port 8000              # prints https://<random>.trycloudflare.com
python -m clippedai serve --port 8000 --tunnel none   # without tunnel
```

The tunnel URL changes on every start, so set `PUBLIC_BASE_URL` to it (or run the app through Caddy
with your own domain for a stable URL).

## Windows: one-file setup (`install-windows.bat`)

From a fresh Windows 10/11 machine to a running instance with a public HTTPS URL:

1. `install-windows.bat` doppelklicken (or `install-windows.bat /S` for unattended).
2. Answer the prompts: domain (optional), Groq key, Buffer token, brand name.

What the script does, in order:

| # | Step | How |
|---|------|-----|
| 1 | Preflight | Windows 10/11, admin rights, `winget` detection |
| 2 | Project files | `git clone https://github.com/Woolvayne/ClippedAI.git` into `%LOCALAPPDATA%\ClippedAI` (or use the folder it sits in) |
| 3 | Python 3.11 | `winget install Python.Python.3.11` (user scope) |
| 4 | FFmpeg + ffprobe | `winget install Gyan.FFmpeg`, fallback: essentials ZIP from gyan.dev into `%LOCALAPPDATA%\ClippedAI\tools` |
| 5 | Python packages | `.venv` + `requirements-core.txt` (CPU only - **no Torch**, no GPU) |
| 6 | Fonts | Noto Color Emoji (~11 MB) + DejaVu Sans Bold fallback |
| 7 | Caddy | `winget install CaddyServer.Caddy`, writes `SITE_ADDRESS`/`ACME_EMAIL` to `.env` |
| 8 | Cloudflare Tunnel | `winget install Cloudflare.cloudflared` - HTTPS URL without a domain |
| 9 | Config | `.env` from `.env.example`, `BRAND_NAME` in `config.yaml`, folders |
| 10 | Self-test | `python -m clippedai selftest` → 1080x1920 / 10 s clip |

Then the script writes five helper scripts into the same folder:

* `ClippedAI starten.bat` - starts Caddy (if configured) and the web UI, opens the browser
* `Clip aus Link.bat` - YouTube URL → clips (`DRY_RUN` still on by default)
* `Clip aus Datei.bat` - local video → clips
* `Tests ausfuehren.bat` - full test suite
* `Befehle.bat` - `clippedai --help`

Command line switches: `/S` (silent), `/NoCaddy`, `/NoTunnel`, `/Debug`,
`/Domain=clips.example.com`, `/Mail=du@example.com`. Everything is logged to
`%LOCALAPPDATA%\ClippedAI\logs\install.log` (secrets are never written to that log).

The window always stays open: a double click runs the script in a child process, so even if cmd
aborts on a syntax error the parent window shows the log path and waits for a keypress. If a run
fails, start it with `/Debug` to see every line.

**Public HTTPS on Windows** needs one of these:

* **Own domain**: A/AAAA record → your public IP, ports 80+443 forwarded in the router, then
  Caddy obtains a Let's Encrypt certificate for `https://<domain>` and `PUBLIC_BASE_URL` is set
  automatically. The Caddy process keeps running in its own console window.
* **No domain**: choose the Cloudflare Tunnel; it prints a `https://<random>.trycloudflare.com`
  URL. That URL changes on every start, so set `PUBLIC_BASE_URL` to it before publishing.
* Local-only Windows machines cannot serve Buffer media at all - Buffer fetches the MP4 from the
  public internet, so a tunnel or a forwarded domain is mandatory for real publishing.

## Windows: deinstallieren (`uninstall-windows.bat`)

`uninstall-windows.bat` doppelklicken, zum Bestaetigen `JA` eingeben. Es entfernt, was das Setup
angelegt hat, und laesst alles andere in Ruhe:

| Schritt | Wirkung |
|---|---|
| 1 | beendet `clippedai serve`, Caddy und den Cloudflare-Tunnel |
| 2 | entfernt `ClippedAI`-Eintraege aus dem Benutzer-PATH |
| 3 | sichert gerenderte Clips nach `%USERPROFILE%\ClippedAI-Ergebnisse-<Datum>` |
| 4 | loescht `%LOCALAPPDATA%\ClippedAI`, `ClippedAI-repo`, `ClippedAI-assets` |
| 5 | fragt, ob die Caddy-Zertifikate in `%APPDATA%\Caddy` geloescht werden (Standard: behalten) |
| 6 | fragt, ob Python, Git, FFmpeg, Caddy und cloudflared per `winget` deinstalliert werden (Standard: behalten) |

Schalter: `/S` (keine Rueckfragen), `/NoBackup` (Clips nicht sichern), `/Tools` (auch die per winget
installierten Programme entfernen), `/PurgeCerts` (Zertifikate loeschen), `/Debug`.
Das Fenster bleibt wie beim Setup immer offen, Protokoll: `%USERPROFILE%\clippedai-uninstall.log`.

Liegt das Skript in einem Git-Checkout (z. B. dein geklonter Projektordner), wird nur `venv`, `.env`
und `__pycache__` entfernt - die Quelldateien bleiben, damit `git status` sauber bleibt.

Nicht automatisch entfernbar: Router-Weiterleitungen der Ports 80/443, der DNS-Record deiner Domain
und die API-Schluessel bei Groq/Buffer - die waren in der `.env` und sollten neu erzeugt werden.

## Set your channel name (BRAND_NAME)

Open `config.yaml` and replace the placeholder:

```yaml
BRAND_NAME: "Mein Kanal"     # was: "[DEIN KANALNAME]"
```

While `BRAND_NAME` is still the placeholder the pipeline **stops** and tells you to set it - the
CLI exits with code 3, the web form returns a 400 and the page shows the hint. One-off override:

```bash
python -m clippedai run --url "…" --brand-name "Mein Kanal"
```

### Replace the logo

* `assets/logo.png` is used if it exists (square works best, it is scaled to `BRAND_LOGO_WIDTH` px).
* If it is missing, `assets/logo.svg` is rasterised to `assets/logo.png` (CairoSVG, else
  `rsvg-convert`, else Pillow draws the default badge).
* If neither exists, a neutral red **play badge** is drawn with Pillow - a self-made generic icon,
  *not* the YouTube logo.
* The channel name is rendered to a transparent PNG (white, bold, black outline) and placed
  `BRAND_MARGIN_X` / `BRAND_MARGIN_Y` from the top-left corner, for the whole clip.

> **Brand assets need rights.** The default play icon exists precisely so you do not depend on
> third-party logos. If you use official YouTube/brand assets you need the usage rights and must
> follow the YouTube brand guidelines
> (https://www.youtube.com/howyoutubeworks/resources/brand-resources/).
> ClippedAI ships no YouTube logo or wordmark.

## Install the emoji font

Colour emoji are rendered by **Pillow** from Noto Color Emoji, so the font must be reachable:

```bash
# Debian/Ubuntu (also done in the Dockerfile)
sudo apt install fonts-noto-color-emoji
# or simply keep the bundled font file
ls assets/NotoColorEmoji.ttf
```

The container installs `fonts-noto-color-emoji` *and* copies `assets/NotoColorEmoji.ttf` to
`/usr/share/fonts/truetype/noto/`. Emoji PNGs are cached in `assets/emoji/` (git-ignored).

## Commands: "video link in, scheduled posts out"

```bash
# 1. one link in ...
python -m clippedai run --url "https://www.youtube.com/watch?v=XXXXXXXXXXX"

# ... or a local file (use this when YouTube blocks the VPS IP)
python -m clippedai run --file input/talk.mp4

# plan only, no ffmpeg (fast check of transcript + copy + schedule)
python -m clippedai run --url "…" --no-render

# 2. inspect the result
find output/<run-id>           # one folder per clip
cat  output/<run-id>/posts.json

# 3. when you are happy: actually publish (requires DRY_RUN=false + secrets)
DRY_RUN=false python -m clippedai run --url "…" --no-dry-run
# or schedule already rendered clips again
python -m clippedai publish --out-dir output/<run-id> --no-dry-run

# web UI
python -m clippedai serve --port 8000      # then open http://<vps>:8000
```

Output layout:

```
output/<run-id>/
├── posts.json                     # every planned post (Buffer/YouTube), one row per platform
├── run.json                       # summary incl. per-step timings
├── <run-id>-01/
│   ├── <clip title>.mp4           # 1080x1920, captions + emoji + branding burned in
│   ├── captions.ass / captions.srt
│   ├── metadata.json              # German title, description, hashtags, post_text, ...
│   └── plan.json                  # emoji timings, font, phrase list (debug)
└── <run-id>-02/ …
```

Every step logs its duration (`=== transcription finished in 41.2s`) and the run ends with a timing
table.

## DRY_RUN explained

`DRY_RUN: true` (the default in `config.yaml`) means:

* all posts are **planned** - clip, platform, channel ID, text, scheduled time (`due_at`, UTC) -
  and written to `output/<run-id>/posts.json` with `"status": "dry_run"`;
* **no** network request is made to Buffer or YouTube (no token needed);
* the log says `publish DRY-RUN clip=… platform=…`.

Publishing only happens with `DRY_RUN: false` (or `--no-dry-run`). Before the first request the
publisher checks that a token exists, that every platform has a channel ID and that
`PUBLIC_BASE_URL` is set. Failures are recorded **per post** (`"status": "failed"`, `"error": "…"`),
never fatally, and tokens are never logged.

`SCHEDULE_TIMES` are local times of the VPS and are converted to UTC (`due_at`) for the API's
`customScheduled` mode.

### Buffer (default backend)

Buffer's current API is GraphQL at `https://api.buffer.com` (the old REST API is being retired).
A post is one `createPost` mutation per channel:

```graphql
mutation { createPost(input: {
  text: "…", channelId: "…", schedulingType: automatic,
  mode: customScheduled, dueAt: "2026-01-01T10:00:00.000Z",
  assets: [{ video: { url: "https://clips.example.com/media/<clip>.mp4" } }]
}) { ... on PostActionSuccess { post { id dueAt } } ... on MutationError { message } } }
```

There is **no upload endpoint**: Buffer fetches the video from a public, stable HTTPS URL when the
post goes out. Serve the output folder with the bundled app and set the base URL:

```bash
# .env
PUBLIC_BASE_URL=https://clips.example.com
```

`python -m clippedai serve` (or `docker compose up`) exposes `GET /media/<filename>.mp4`, which looks
up the clip in `output/*/` and streams it without authentication - exactly what Buffer needs. Put
TLS in front (Caddy/nginx) and check in a private browser window that
`https://clips.example.com/media/<clip>.mp4` loads directly. Any other static host (R2, S3 with a
public bucket, Cloudinary) works too - point `PUBLIC_BASE_URL` at it and sync `output/*/*.mp4`.

### YouTube direct upload (optional)

```yaml
PUBLISH_BACKEND: youtube
YOUTUBE_DIRECT_UPLOAD: true
```

```bash
# .env (refresh token stays outside the repository)
YOUTUBE_CLIENT_ID=…
YOUTUBE_CLIENT_SECRET=…
YOUTUBE_REFRESH_TOKEN=…          # or YOUTUBE_TOKEN_FILE=/etc/clippedai/youtube-token.json
```

Uploads use the YouTube Data API v3 (`videos.insert`, scope `youtube.upload`) and set `publishAt` so
the slot from `SCHEDULE_TIMES` applies. **Unverified Google projects can only upload private
videos** and are limited to 6 uploads/day; request verification for public uploads.

## How the Emoji-Drop captions are rendered

* Words are grouped into phrases of 2-4 words (`captions.py::group_phrases`), each at most 2 lines.
* Every phrase pops in: `\fscx`/`\fscy` 60 % -> 110 % -> 100 % in ~150 ms plus `\fad(60,0)`.
* The word currently spoken is recoloured with `\t(...)` animations to `CAPTION_HIGHLIGHT_COLOR`
  (`#FFD400`) and back - real karaoke highlighting at word level.
* Line breaks are computed from **real font metrics** (Pillow) and written as `\N`, so text never
  overflows `CAPTION_MARGIN_X`. Font size starts at 8.5 % of the frame width and shrinks if needed.
* The block is centred horizontally and its vertical centre sits at `CAPTION_Y_RATIO * height`
  (default 0.58 - slightly below the middle), with a black outline and a soft shadow.
* Emoji: `EMOJI_MODE=dictionary` uses `clippedai/emoji.json` (450+ German/English keywords, umlaut
  and compound tolerant), `EMOJI_MODE=llm` asks the chat model for exactly one emoji per phrase and
  validates it; invalid JSON falls back to the dictionary. At most one emoji per phrase and at least
  `EMOJI_MIN_INTERVAL_SEC` between two emoji.
* **Colour emoji are not burned into the ASS text.** ffmpeg's libass does not paint Noto Color
  Emoji's bitmap glyphs reliably (verified on ffmpeg 9.0: empty/duplicated glyphs). Instead each
  emoji is rasterised once with Pillow (`embedded_color=True`), cached in `assets/emoji/` and
  composited in the same ffmpeg pass with `overlay=…:enable='between(t,start,end)'`; the pop
  animation comes from a frame-evaluated `scale` expression. Trade-off: the emoji sits centred
  above the caption block at a fixed size instead of flowing inside the text line.
* Clip, crop, captions, emoji and branding all happen in **one ffmpeg invocation per clip**
  (`render.py`), which keeps a 30 s clip well under a minute on 2 vCPUs.

## yt-dlp and blocked server IPs

YouTube increasingly blocks datacentre IPs. When the download fails you get a clear message instead
of a stack trace:

```
YouTube download failed. YouTube regularly blocks requests from server/VPS IPs:
    403 Forbidden / "Sign in to confirm you're not a bot"
Uploading the file locally works around this: copy the video into ./input/ and run
    python -m clippedai run --file input/your-video.mp4
```

Workarounds: upload the file through the web form, or provide cookies
(`YTDLP_COOKIES_FILE=/etc/clippedai/cookies.txt` exported from a logged-in browser) or a residential
proxy (`YTDLP_PROXY=http://…`). Both are read from `.env`. Local files and uploads never touch yt-dlp.

## Configuration reference (`config.yaml`)

| Key | Default | Meaning |
|---|---|---|
| `BRAND_NAME` | `[DEIN KANALNAME]` | channel name next to the logo; placeholder blocks the run |
| `BRAND_LOGO_PATH` | `assets/logo.png` | logo (created from `assets/logo.svg` if missing) |
| `BRAND_ENABLED` | `true` | draw logo + name |
| `BRAND_LOGO_WIDTH` | `90` | logo edge in px |
| `BRAND_MARGIN_X` / `BRAND_MARGIN_Y` | `40` / `120` | distance from the top-left corner |
| `CAPTION_Y_RATIO` | `0.58` | 0.0 = top, 1.0 = bottom (block centre) |
| `CAPTION_MARGIN_X` | `40` | left/right safety margin |
| `CAPTION_MAX_LINES` | `2` | hard limit per phrase |
| `CAPTION_FONT` | `Montserrat Bold` | falls back to Montserrat Extra Bold, then DejaVu Sans Bold |
| `CAPTION_TEXT_COLOR` | `#FFFFFF` | caption colour |
| `CAPTION_OUTLINE_COLOR` | `#000000` | outline colour |
| `CAPTION_HIGHLIGHT_COLOR` | `#FFD400` | karaoke colour of the spoken word |
| `WHISPER_MODEL` | `whisper-large-v3-turbo` | Groq speech-to-text (25 MB free / 100 MB dev limit, auto-chunked) |
| `GROQ_CHAT_MODEL` | `llama-3.3-70b-versatile` | clip selection, copy, LLM emoji - check `GET /openai/v1/models`; Llama 3.3 on Groq is being retired in favour of `openai/gpt-oss-120b` |
| `EMOJI_MODE` | `dictionary` | `dictionary` or `llm` |
| `EMOJI_MIN_INTERVAL_SEC` | `2` | minimum gap between two emoji |
| `LANGUAGE` | `de` | transcript/copy language |
| `MAX_CLIPS_PER_VIDEO` | `5` | upper bound per video |
| `CLIP_MIN_SEC` / `CLIP_MAX_SEC` | `20` / `60` | allowed clip duration |
| `SCHEDULE_TIMES` | `["10:00", "18:00"]` | posting slots (local time -> UTC in `due_at`) |
| `DRY_RUN` | `true` | plan only, publish nothing |
| `PUBLISH_BACKEND` | `buffer` | `buffer` or `youtube` |
| `YOUTUBE_DIRECT_UPLOAD` | `false` | switch to the YouTube Data API |
| `RENDER_WIDTH` / `RENDER_HEIGHT` | `1080` / `1920` | output frame |
| `RENDER_CRF` / `RENDER_PRESET` | `23` / `veryfast` | x264 quality/speed |

Secrets (`.env`, never committed - `cp .env.example .env`): `GROQ_API_KEY`,
`BUFFER_ACCESS_TOKEN`, `BUFFER_CHANNEL_IDS`, `PUBLIC_BASE_URL` and the optional
`YOUTUBE_CLIENT_ID` / `YOUTUBE_CLIENT_SECRET` / `YOUTUBE_REFRESH_TOKEN` / `YOUTUBE_TOKEN_FILE`.
Downloaded videos (`input/`, `work/`) and all renders (`output/`) are git-ignored.

## Tests

```bash
pytest                        # 69 tests, ~35 s (ffmpeg must be installed)
pytest tests/test_render.py   # test 1: 10 s clip with every feature, ffprobe -> 1080x1920
pytest tests/test_pipeline.py # test 2: full pipeline, mocked Groq + mocked Buffer -> posts.json
pytest tests/test_emoji.py    # test 3: invalid emoji JSON -> dictionary fallback
pytest tests/test_chunking.py # long audio split into chunks, merged word timestamps
pytest tests/test_web_and_config.py  # config guard rails, FastAPI routes, YouTube backend
```

`tests/test_render.py` and `test_pipeline.py` need a real ffmpeg (no GPU) and generate their own test
video with `lavfi`.

## Why Choose ClippedAI Over OpusClip?

| Feature | ClippedAI | OpusClip |
| ------- | --------- | -------- |
| **Cost** | 100% Free | $39/month |
| **Privacy** | Local processing | Cloud-based |
| **Customization** | Fully customisable | Limited options |
| **API Keys** | Free (HuggingFace + Groq) | Paid subscriptions |
| **Offline Use** | Works offline (with no auto titles) | Requires internet |
| **Source Code** | Open source | Proprietary |
| **Model Control** | Choose your own models | Fixed models |
| **Transcription Caching** | Save time & money | No caching |

**Perfect for:** Content creators, developers, and anyone who wants professional video editing capabilities without the monthly subscription costs!

## Quick Start

> This section is the original `main.py` workflow (clipsai + local Whisper + pyannote, interactive
> prompts). For the new CPU-only pipeline with Groq, Emoji-Drop captions, branding and scheduled
> publishing, see **Two pipelines in one repository** above.

### Prerequisites

- **Python 3.8+** (Tested on 3.11)
- **FFmpeg** installed and available in PATH
- **8GB+ RAM** (16GB+ recommended for large models)
- **GPU** (optional but recommended for faster processing)

### Installation

1. **Clone the repository**

   ```bash
   git clone https://github.com/Shaarav4795/ClippedAI.git
   cd ClippedAI
   ```

2. **Create and activate virtual environment**

   ```bash
   # On macOS/Linux
   python3 -m venv env
   source env/bin/activate
   
   # On Windows
   python -m venv env
   env\Scripts\activate
   ```

3. **Install dependencies**

   ```bash
   pip install -r requirements.txt
   ```

4. **Install FFmpeg**

   ```bash
   # macOS (using Homebrew)
   brew install ffmpeg
   
   # Ubuntu/Debian
   sudo apt update && sudo apt install ffmpeg
   
   # Windows (using Chocolatey)
   choco install ffmpeg
   
   # Or download from https://ffmpeg.org/download.html
   ```

5. **Create environment file**

   ```bash
   # Copy the example environment file
   cp .env.example .env
   
   # Edit the .env file with your API keys:
   nano .env
   ```

### API Keys Setup

#### HuggingFace Token (Required) - **100% FREE**

1. **Sign up for HuggingFace**
   - Go to [HuggingFace](https://huggingface.co/join) and create a free account

2. **Request access to Pyannote models**
   - Visit [pyannote/speaker-diarization](https://huggingface.co/pyannote/speaker-diarization)
   - Click "Access repository" and accept the terms
   - Visit [pyannote/speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1)
   - Click "Access repository" and accept the terms
   - Visit [pyannote/segmentation](https://huggingface.co/pyannote/segmentation)
   - Click "Access repository" and accept the terms

3. **Create your API token**
   - Go to [HuggingFace Settings > Access Tokens](https://huggingface.co/settings/tokens)
   - Click "New token"
   - Give it a name (e.g., "ClippedAI")
   - Select "Read" role (minimum required)
   - Click "Generate token"
   - **Copy the token immediately** (you won't see it again)

4. **Add the token to your environment file**
   - Edit the `.env` file and replace `your_huggingface_token_here` with your actual token
   - Example: `HUGGINGFACE_TOKEN=hf_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx`

**Note**: The first time you run the script, it will download the Pyannote models (~2GB). This may take several minutes depending on your internet connection.

#### Groq API Key (Required for viral titles) - **100% FREE**

1. Sign up at [Groq](https://console.groq.com/) (free tier available)
2. Get your API key from the dashboard
3. Add your API key to the `.env` file where `GROQ_API_KEY=your_groq_api_key_here`

**Cost**: Both API keys are completely free to use!

## Choosing the Right Transcription Model

The script uses Whisper models via `clipsai`. Choose based on your hardware:

### Model Size Comparison

| Model | Size | Speed | Accuracy | RAM Usage | Best For |
|-------|------|-------|----------|-----------|----------|
| `tiny` | 39MB | Very Fast | Low | 1GB | Quick testing, basic accuracy |
| `base` | 74MB | Fast | Medium | 1GB | Good balance, most users |
| `small` | 244MB | Moderate | High | 2GB | Better accuracy, recommended |
| `medium` | 769MB | Slow | Very High | 4GB | High accuracy, good hardware |
| `large-v1` | 1550MB | Very Slow | Excellent | 8GB | Best accuracy, powerful hardware |
| `large-v2` | 1550MB | Very Slow | Excellent | 8GB | Latest model, best results |

### Hardware Recommendations

**For CPU-only systems:**

- 4GB RAM: Use `tiny` or `base`
- 8GB RAM: Use `small` or `medium`
- 16GB+ RAM: Use `large-v1` or `large-v2`

**For GPU systems:**

- Any GPU with 4GB+ VRAM: Use `large-v2` (best results)
- GPU with 2GB VRAM: Use `medium` or `large-v1`

### Changing the Model

The transcription model can be configured via the `TRANSCRIPTION_MODEL` environment variable in your `.env` file:

```
TRANSCRIPTION_MODEL=large-v1  # Options: tiny, base, small, medium, large-v1, large-v2
```

## Project Structure

```
ClippedAI/
├── main.py                 # original pipeline (unchanged)
├── clippedai/              # new CPU-only pipeline (CLI + web + render + publish)
├── config.yaml             # settings (BRAND_NAME, captions, schedule, DRY_RUN …)
├── assets/                 # logo.svg/png, NotoColorEmoji.ttf, emoji PNG cache
├── tests/                  # pytest suite (render, pipeline, emoji, web)
├── Dockerfile / docker-compose.yml
├── requirements.txt        # Python dependencies
├── README.md              # This file
├── input/                 # Place your videos here
│   ├── video1.mp4
│   ├── video2.mp4
│   └── *_transcription.pkl # Cached transcriptions (auto-generated)
├── output/                # Generated YouTube Shorts
│   ├── clip1.mp4
│   ├── clip2.mp4
│   └── ...
└── env/                   # Virtual environment (created during setup)
```

## Customization

All key settings can now be configured through the `.env` file or within `main.py` for subtitle styling.

## Usage

1. **Add your videos** to the `input/` folder

   ```bash
   cp /path/to/your/video.mp4 input/
   ```

2. **Run the script**

   ```bash
   python main.py
   ```

3. **Follow the prompts** to:
   - Match videos with existing transcriptions (if any)
   - Choose how many clips to generate per video
   - Let AI process and create your YouTube Shorts

4. **Find your results** in the `output/` folder

## Customization

### Font Configuration

The script uses Montserrat Extra Bold for subtitles (from Google Fonts). To change fonts:

1. **Place your preferred font file** in the `fonts/` directory
2. **Edit the font name** in `main.py` line 158:

   ```python
   SUBTITLE_FONT = "Your-Font-Name"
   ```

3. **Update the ASS style definitions** in the `create_animated_subtitles` function to reference the new font

### Environment Variables Configuration

All key settings can now be configured through the `.env` file:

| Variable | Default | Description |
|----------|---------|-------------|
| `HUGGINGFACE_TOKEN` | your_huggingface_token_here | HuggingFace API token for speaker diarization |
| `GROQ_API_KEY` | your_groq_api_key_here | Groq API key for viral title generation |
| `MIN_CLIP_DURATION` | 45 | Minimum duration in seconds for YouTube Shorts |
| `MAX_CLIP_DURATION` | 120 | Maximum duration in seconds for YouTube Shorts |
| `TRANSCRIPTION_MODEL` | medium | Whisper model to use (tiny, base, small, medium, large-v1, large-v2) |
| `ASPECT_RATIO_WIDTH` | 9 | Width for aspect ratio (used with height for video resizing) |
| `ASPECT_RATIO_HEIGHT` | 16 | Height for aspect ratio (used with width for video resizing) |

### Engagement Scoring

The AI uses multiple factors to select the best clips:

- Word density (45% weight)
- Engagement words ratio (30% weight)
- Duration balance (25% weight)

## Troubleshooting

### Common Issues

**"No module named 'clipsai'"**

```bash
pip install clipsai
```

**"FFmpeg not found"**

- Ensure FFmpeg is installed and in your system PATH
- Restart your terminal after installation

**"CUDA out of memory"**

- Use a smaller transcription model
- Close other GPU-intensive applications
- Reduce batch size if applicable

**"Font not found"**

- Install the required font system-wide
- Or change to a system font in the code

**"API key errors"**

- Verify your API keys are correct
- Check your internet connection
- Ensure you have sufficient API credits

**"HuggingFace access denied"**

- Make sure you've requested access to all three Pyannote repositories
- Wait a few minutes after requesting access before running the script
- Verify your HuggingFace token has "read" permissions

### Performance Tips

1. **Use SSD storage** for faster video processing
2. **Close unnecessary applications** to free up RAM
3. **Use GPU acceleration** if available
4. **Process videos in smaller batches** for large files
5. **Cache transcriptions** to avoid re-processing if testing

## Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

## License

This project is licensed under the Creative Commons Attribution-NonCommercial 4.0 International (CC BY-NC 4.0) license - see the LICENSE file for details.

## Acknowledgments

- [clipsai](https://github.com/ClipsAI/clipsai) - Core video processing library
- [Whisper](https://github.com/openai/whisper) - Speech recognition
- [FFmpeg](https://ffmpeg.org/) - Video processing
- [Groq](https://groq.com/) - AI title generation

## Support

- **Bug Reports**: [GitHub Issues](https://github.com/Shaarav4795/ClippedAI/issues)
- **Discord**: .shaarav4795.

---

**Star this repository** if you find it helpful!

## Star History

<a href="https://star-history.dera.page/#Shaarav4795/ClippedAI">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://star-history.dera.page/svg?repos=Shaarav4795/ClippedAI&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://star-history.dera.page/svg?repos=Shaarav4795/ClippedAI" />
   <img alt="Star History Chart" src="https://star-history.dera.page/svg?repos=Shaarav4795/ClippedAI" />
 </picture>
</a>
