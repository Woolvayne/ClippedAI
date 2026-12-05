# Existing structure of ClippedAI (read before any change)

This document was written *before* modifying any code. It describes the repository as checked out at
commit `5b5d6db` ("Update Star History").

## Repository layout (as found)

```
ClippedAI/
├── main.py                    # the whole application (603 lines, top-level script code)
├── requirements.txt           # clipsai, whisperx, torch stack, python-dotenv, ...
├── .env.example               # HUGGINGFACE_TOKEN, GROQ_API_KEY, MIN/MAX_CLIP_DURATION, TRANSCRIPTION_MODEL, ASPECT_RATIO_*
├── .gitignore                 # ignores .env, input/*, output/*, ffmpeg.log, venv, __pycache__
├── fonts/Montserrat Extra Bold.otf
├── input/.gitkeep             # source videos are dropped here
├── output/.gitkeep            # rendered shorts land here
├── website/                   # static GitHub Pages marketing site (not part of the pipeline)
└── .github/workflows/deploy-pages.yml  # publishes ./website to gh-pages
```

Dependencies are pinned only loosely (`clipsai`, `whisperx@git+…`), so the legacy path needs a GPU-ish
machine and a HuggingFace token for pyannote diarisation.

## Entry point

`python main.py`. There is **no** `if __name__ == "__main__"` guard: everything runs at import time, so
importing `main` executes the pipeline. The script:

1. Loads `.env`, downloads NLTK `punkt`, configures warnings and `FFREPORT`.
2. Reads module-level constants from the environment (`MIN_CLIP_DURATION`=45, `MAX_CLIP_DURATION`=120,
   `TRANSCRIPTION_MODEL`=large-v1, `ASPECT_RATIO_WIDTH/HEIGHT`=9/16, `GROQ_API_KEY`, `HUGGINGFACE_TOKEN`).
3. Scans `input/` for `*.mp4` and `*_transcription.pkl`, raises `FileNotFoundError` if there is no video.
4. Interactively asks the operator to pair videos with cached transcriptions and to choose how many
   clips (1-2 … 11-12 → `max_clips` is the upper bound of the chosen range).
5. Loops over the videos and produces clips (details below).

## Download step

**There is none.** Videos must be copied into `input/` by hand; there is no yt-dlp, no URL handling and
no local-file argument. This is one of the things the new pipeline adds.

## Transcription step

`transcribe_with_progress()` builds `clipsai.Transcriber(model_size=$TRANSCRIPTION_MODEL)` and calls
`transcriber.transcribe(audio_file_path, iso6391_lang_code='en')`, i.e. **local Whisper via clipsai**, no
Groq, no chunking, language hard-coded to English. Results are pickled to
`input/<basename>_transcription.pkl` and reused on the next run (`load_existing_transcription`).
The progress callback is defined but never wired up ("progress updates may be limited").

## Clip selection

`clipsai.ClipFinder().find_clips(transcription)` returns speaker-aware `Clip` objects. Then:

* keep clips with `MIN_CLIP_DURATION <= duration <= MAX_CLIP_DURATION`;
* `calculate_engagement_score()` ranks them: word density 45 %, "engagement words" (digits, `$`, `!`)
  30 %, duration closeness to 75 s 25 %;
* take the best `max_clips` (beyond the first two a score ≥ 0.6 is required);
* if nothing fits, short clips get extended up to the minimum duration and long clips are trimmed to
  `MAX_CLIP_DURATION` (top two only).

There is no LLM in the selection step and no word-boundary snapping.

## Caption generation

`create_animated_subtitles(video_path, transcription, clip, output_path)`:

* takes `transcription.get_word_info()` inside the clip window; if there are no words it silently skips;
* groups words into cues of **≤ 25 characters**, starting a new cue after a gap of > 0.5 s;
* writes a hand-rolled ASS file `output/temp_subtitles.ass` with PlayRes 1080x1920,
  `Montserrat Extra Bold` 80 px, Alignment 8 (top centre), MarginV 120, outline 15, shadow 0;
* words containing digits, `$` or thousands separators are wrapped in `{\style Yellow}`;
* burns the subtitles in a **second FFmpeg pass** (`-vf ass=…`, `-c:a copy`) to
  `<clip>_with_subtitles.mp4` and deletes the temporary ASS file;
* on FFmpeg failure it returns the un-subtitled input and prints the stderr.

Styles `Fallback*` (Arial Rounded MT Bold, Arial Black) are declared but never referenced. No karaoke
highlight, no animations, no emoji, and fonts are only found if the system fontconfig knows them —
`fonts/` is never passed to libass.

## FFmpeg rendering

Two passes per clip, both through `clipsai.MediaEditor` and one direct call:

1. `MediaEditor.trim(AudioVideoFile(input), start, end, output/trimmed_clip_N.mp4)`;
2. `clipsai.resize(...)` (pyannote diarisation → speaker crop boxes) + `MediaEditor.resize_video(...)` to
   9:16 `output/yt_short_N.mp4`; on any exception the trimmed file is used unchanged;
3. `ffmpeg -i … -vf ass=…` for subtitles.

There is no fixed output resolution (the crop of the resize step decides), no CRF/preset control, no
logo/branding overlay, no single-pass composition, and the temp ASS file is shared between clips (so
concurrent runs would clobber each other).

## Layout / crop

`clipsai.resize(video_file_path, pyannote_auth_token=HUGGINGFACE_TOKEN, aspect_ratio=(9,16))` uses
pyannote speaker diarisation to find the active speaker and returns crop segments
(`crops.crop_width/height`, `crops.to_dict()["segments"]`) that follow whoever talks. Everything is
dynamic; nothing is pinned to 1080x1920.

## Config handling

Settings are read ad hoc from `os.environ` **at import time** (module constants) plus a couple of
hard-coded literals (font name, subtitle geometry, style table). Secrets come from `.env` through
`load_dotenv()`. There is no YAML config, no validation, no placeholder detection and no way to change
the output size/quality without editing `main.py`.

## Output naming

`get_viral_title(clip_text, GROQ_API_KEY)` asks Groq (`llama-3.1-8b-instant`, non-JSON prompt) for a
"viral" title of max 7 words, takes the first line and copies the video to
`output/<sanitised-title>.mp4`. `safe_filename()` keeps a fixed allow-list of characters and a set of
emoji ranges. No description, hashtags or per-platform post texts are produced, and nothing is
published.

## What the new requirements add

Everything above stays available (`main.py` is untouched). The new pipeline lives in the `clippedai/`
package and adds: URL/local-file input, Groq Whisper transcription with chunking, LLM clip selection
with JSON validation and word-boundary snapping, Emoji-Drop captions (phrase pops + karaoke highlight +
emoji overlays), top-left branding, per-clip German copy via Groq, a single FFmpeg pass per clip at
1080x1920, Buffer/YouTube publishing behind `DRY_RUN`, a minimal FastAPI front end, a YAML config and
tests. See `docs/CHANGES.md` for the file list and `README.md` for operation.
