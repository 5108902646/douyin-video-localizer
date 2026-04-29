import json
import logging
import subprocess
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings


logger = logging.getLogger(__name__)


class FFmpegError(RuntimeError):
    pass


def run_command(command: list[str], cwd: str | Path | None = None) -> subprocess.CompletedProcess[str]:
    logger.info("Running command: %s", " ".join(command))
    result = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )
    if result.returncode != 0:
        message = (
            f"Command failed with exit code {result.returncode}: {' '.join(command)}\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}"
        )
        logger.error(message)
        raise FFmpegError(message)
    if result.stderr:
        logger.debug("Command stderr: %s", result.stderr)
    return result


def _settings(settings: Settings | None = None) -> Settings:
    return settings or get_settings()


def _escape_filter_path(path: str | Path) -> str:
    # FFmpeg filter args treat ':' and '\' specially on Windows.
    normalized = Path(path).resolve().as_posix()
    return normalized.replace(":", r"\:").replace("'", r"\'")


def get_video_info(video_path: str | Path, settings: Settings | None = None) -> dict[str, Any]:
    cfg = _settings(settings)
    result = run_command(
        [
            cfg.ffprobe_bin,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(video_path),
        ]
    )
    data = json.loads(result.stdout)
    video_stream = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"), {})
    duration = float(data.get("format", {}).get("duration") or video_stream.get("duration") or 0.0)
    return {
        "width": int(video_stream.get("width") or 0),
        "height": int(video_stream.get("height") or 0),
        "duration": round(duration, 3),
        "streams": data.get("streams", []),
        "format": data.get("format", {}),
    }


def get_duration(path: str | Path, settings: Settings | None = None) -> float:
    cfg = _settings(settings)
    result = run_command(
        [
            cfg.ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ]
    )
    return round(float(result.stdout.strip() or 0.0), 3)


def normalize_video(input_path: str | Path, output_path: str | Path, settings: Settings | None = None) -> None:
    cfg = _settings(settings)
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    run_command(
        [
            cfg.ffmpeg_bin,
            "-y",
            "-i",
            str(input_path),
            "-map",
            "0:v:0",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    )


def extract_audio_16k(video_path: str | Path, output_path: str | Path, settings: Settings | None = None) -> None:
    cfg = _settings(settings)
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    run_command(
        [
            cfg.ffmpeg_bin,
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(output_path),
        ]
    )


def extract_original_audio(video_path: str | Path, output_path: str | Path, settings: Settings | None = None) -> None:
    cfg = _settings(settings)
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    run_command(
        [
            cfg.ffmpeg_bin,
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "2",
            "-ar",
            "48000",
            "-sample_fmt",
            "s16",
            str(output_path),
        ]
    )


def blur_and_burn_subtitles(
    input_video: str | Path,
    subtitles_ass: str | Path,
    output_video: str | Path,
    blur_y_ratio: float,
    blur_h_ratio: float,
    settings: Settings | None = None,
) -> None:
    cfg = _settings(settings)
    Path(output_video).parent.mkdir(parents=True, exist_ok=True)
    ass_path = _escape_filter_path(subtitles_ass)
    filter_complex = (
        f"[0:v]split[main][tmp];"
        f"[tmp]crop=w=iw:h=ih*{blur_h_ratio}:x=0:y=ih*{blur_y_ratio},boxblur=12:1[blurred];"
        f"[main][blurred]overlay=x=0:y=H*{blur_y_ratio},subtitles='{ass_path}'[v]"
    )
    run_command(
        [
            cfg.ffmpeg_bin,
            "-y",
            "-i",
            str(input_video),
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(output_video),
        ]
    )


def mix_audio(
    no_vocals_path: str | Path,
    dub_track_path: str | Path,
    output_audio_path: str | Path,
    bgm_volume: float,
    voice_volume: float,
    settings: Settings | None = None,
    target_duration: float | None = None,
) -> None:
    cfg = _settings(settings)
    Path(output_audio_path).parent.mkdir(parents=True, exist_ok=True)
    tail_filter = ""
    if target_duration is not None:
        tail_filter = f",apad,atrim=0:{target_duration:.3f}"
    filter_complex = (
        f"[0:a]volume={bgm_volume}[bgm];"
        f"[1:a]volume={voice_volume},acompressor=threshold=-18dB:ratio=3:attack=5:release=80[voice];"
        "[bgm][voice]amix=inputs=2:duration=longest:normalize=0,"
        f"loudnorm=I=-16:TP=-1.5:LRA=11{tail_filter}[a]"
    )
    run_command(
        [
            cfg.ffmpeg_bin,
            "-y",
            "-i",
            str(no_vocals_path),
            "-i",
            str(dub_track_path),
            "-filter_complex",
            filter_complex,
            "-map",
            "[a]",
            "-ar",
            "48000",
            "-sample_fmt",
            "s16",
            str(output_audio_path),
        ]
    )


def merge_audio_video(
    video_path: str | Path,
    audio_path: str | Path,
    output_video_path: str | Path,
    settings: Settings | None = None,
    target_duration: float | None = None,
) -> None:
    cfg = _settings(settings)
    Path(output_video_path).parent.mkdir(parents=True, exist_ok=True)
    command = [
        cfg.ffmpeg_bin,
        "-y",
        "-i",
        str(video_path),
        "-i",
        str(audio_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
    ]
    if target_duration is not None:
        command.extend(["-t", f"{target_duration:.3f}"])
    command.extend(["-movflags", "+faststart", str(output_video_path)])
    run_command(command)
