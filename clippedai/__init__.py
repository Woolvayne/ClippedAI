"""ClippedAI clipping pipeline: YouTube/local video in, scheduled vertical Shorts out.

The original ``main.py`` (clipsai + local Whisper + pyannote) is untouched and still runs as
before.  This package is the CPU-only pipeline that adds URL input, Groq Whisper, LLM clip
selection, Emoji-Drop captions, branding, 1080x1920 rendering and Buffer/YouTube publishing.
"""

from __future__ import annotations

__version__ = "2.0.0"

__all__ = ["__version__"]
