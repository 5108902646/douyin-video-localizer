# Douyin/TikTok Video Localizer MVP

FastAPI MVP for localizing short-form videos. It uploads or downloads a source video, creates translated ASS subtitles, blurs the old subtitle region, creates timestamp-aligned dub chunks, separates background audio, mixes the new voice over the background, and renders a final MP4.

The default configuration uses mock ASR, mock translation, mock TTS, and mock Demucs so the architecture can run on a normal dev machine. FFmpeg is still required.

## Local Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
docker compose up -d redis
uvicorn app.main:app --reload
```

On Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
docker compose up -d redis
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`.

## Install FFmpeg

FFmpeg and FFprobe must be on `PATH`.

- macOS: `brew install ffmpeg`
- Ubuntu/Debian: `sudo apt-get update && sudo apt-get install -y ffmpeg`
- Windows: install a build from `https://www.gyan.dev/ffmpeg/builds/`, then add the `bin` folder to `PATH`.

Override binary names or paths in `.env`:

```env
FFMPEG_BIN=ffmpeg
FFPROBE_BIN=ffprobe
```

## Run Worker

RQ runs the media pipelines outside the API process.

```bash
rq worker video-localizer --url redis://localhost:6379/0
```

Run this from the `douyin_video_localizer` directory with the virtual environment active.

## Smoke Test With Upload

1. Start Redis, API, and worker.
2. Visit `http://127.0.0.1:8000`.
3. Upload a short MP4.
4. Open the project page.
5. Click `Generate full video`.
6. Wait for the job status to become `done`.
7. Download `subtitled.mp4` or `final_full.mp4`.

Expected artifacts are written under:

```text
data/projects/{project_id}/
  original.mp4
  normalized.mp4
  audio_16k.wav
  original_audio.wav
  transcript_words.json
  source_segments.json
  translated_segments.json
  subtitles.ass
  subtitles.srt
  subtitled.mp4
  vocals.wav
  no_vocals.wav
  tts_tasks.json
  dub_chunks/
  dub_track.wav
  final_audio.wav
  final_full.mp4
  qc_report.json
  manifest.json
```

## API Endpoints

- `POST /projects/upload`
- `POST /projects/from-url`
- `POST /projects/{project_id}/jobs/subtitle`
- `POST /projects/{project_id}/jobs/dubbing`
- `POST /projects/{project_id}/jobs/full`
- `GET /projects/{project_id}`
- `GET /jobs/{job_id}`
- `GET /projects/{project_id}/download/final`

API docs are available at `http://127.0.0.1:8000/docs`.

## Optional Real Engines

### WhisperX

Install WhisperX in an environment with a compatible PyTorch setup, then set:

```env
MOCK_ASR=false
```

If WhisperX is missing or fails, the service logs a warning and falls back to mock ASR.

### Demucs

Install Demucs:

```bash
pip install demucs
```

Then set:

```env
MOCK_DEMUCS=false
DEMUCS_BIN=demucs
```

Demucs is called as:

```bash
demucs --two-stems=vocals original_audio.wav
```

### Translation

Mock translation prefixes source text with the target language. To use an OpenAI-compatible API:

```env
MOCK_TRANSLATION=false
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_API_KEY=your_key
OPENAI_MODEL=gpt-4o-mini
```

### TTS

Mock TTS creates WAV tone chunks at the segment timestamps. To use Edge TTS:

```env
MOCK_TTS=false
```

The abstraction is ready for later CosyVoice, GPT-SoVITS, or F5-TTS providers.

## Environment Variables

```env
DATABASE_URL=sqlite:///./data/app.db
REDIS_URL=redis://localhost:6379/0
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini
MOCK_ASR=true
MOCK_TTS=true
MOCK_TRANSLATION=true
MOCK_DEMUCS=true
BLUR_Y_RATIO=0.70
BLUR_H_RATIO=0.25
BGM_VOLUME=0.65
VOICE_VOLUME=1.25
TARGET_LANG=vi
```

## Run Tests

```bash
pytest
```

The included tests cover timecode formatting, ASS generation, and timestamp-based audio overlay.

## Resume Behavior

Each project writes `manifest.json` as steps complete. If an artifact already exists and has non-zero size, the pipeline skips that step and continues from the next missing artifact. Intermediate files are not deleted.

## What Is Mocked By Default

- Mock ASR creates `transcript_words.json` with word-level timestamps.
- Mock translation creates `translated_segments.json` without calling an LLM.
- Mock Demucs writes silent `vocals.wav` and copies original audio to `no_vocals.wav`.
- Mock TTS creates WAV tone chunks in `dub_chunks/`.

## What Runs For Real

- FFmpeg normalization, audio extraction, blur region, ASS burn-in, audio mix, and final mux.
- Subtitle and audio timeline data model.
- Overlay of each dub chunk at its original segment `start`, not sequential concatenation.
- SQLite persistence, Redis/RQ jobs, manifest resume, and QC report generation.

