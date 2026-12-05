# ClippedAI - CPU-only VPS image (no GPU, no torch in the default target).
#
#   docker build -t clippedai .
#   docker run --rm -it -v "$PWD/output:/app/output" --env-file .env clippedai \
#       python -m clippedai run --url "https://www.youtube.com/watch?v=…"
#
# The legacy clipsai/torch pipeline is available in the `legacy` build stage:
#   docker build --target legacy -t clippedai:legacy .
FROM python:3.11-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DEBIAN_FRONTEND=noninteractive

# ffmpeg (with libass), fonts and colour emoji.
# fonts-noto-color-emoji is what assets/NotoColorEmoji.ttf is rendered from at runtime.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        fonts-dejavu-core \
        fonts-noto-color-emoji \
        fontconfig \
        libcairo2 \
        libgdk-pixbuf-2.0-0 \
        shared-mime-info \
        curl \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && fc-cache -f

WORKDIR /app

# Python dependencies (install the light set first so the layer caches well)
COPY requirements.txt ./
RUN pip install --upgrade pip && \
    grep -viE "^(clipsai|whisperx|python-magic|customtkinter|protobuf|scipy|numpy)" requirements.txt \
        > /tmp/requirements-core.txt && \
    pip install -r /tmp/requirements-core.txt

COPY . .

# make the bundled emoji font available to fontconfig as well (Pillow reads assets/ directly)
RUN if [ -f assets/NotoColorEmoji.ttf ]; then \
        mkdir -p /usr/share/fonts/truetype/noto && \
        cp assets/NotoColorEmoji.ttf /usr/share/fonts/truetype/noto/ && fc-cache -f; \
    fi

# non-root runtime user; output/ and input/ must stay writable
RUN useradd --create-home --uid 10001 clippedai && \
    mkdir -p output input work assets/emoji && \
    chown -R clippedai:clippedai /app
USER clippedai

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

# Default: the web UI (one form field) on 0.0.0.0:8000
CMD ["python", "-m", "uvicorn", "clippedai.web:app", "--host", "0.0.0.0", "--port", "8000"]


# ---------------------------------------------------------------------------
# optional: legacy GPU/librosa-free clipsai pipeline (main.py)
# ---------------------------------------------------------------------------
FROM base AS legacy

USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential git && \
    rm -rf /var/lib/apt/lists/* && \
    pip install torch --index-url https://download.pytorch.org/whl/cpu && \
    pip install clipsai python-magic customtkinter "protobuf>=4.25.3,<5" scipy numpy
USER clippedai
CMD ["python", "main.py"]
