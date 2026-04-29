import wave
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.services import ffmpeg_service
from app.utils.audio import measure_audio_duration
from app.utils.files import ARTIFACTS, artifact_path, mark_artifact, project_dir
from app.utils.json_io import read_json, write_json
from app.utils.timeline import TIMELINE_TOLERANCE, timeline_equal


def _warning(code: str, message: str, segment_id: int | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "message": message}
    if segment_id is not None:
        payload["segment_id"] = segment_id
    return payload


def _has_clipping(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        with wave.open(str(path), "rb") as wav:
            if wav.getsampwidth() != 2:
                return False
            frames = wav.readframes(wav.getnframes())
    except wave.Error:
        return False
    return b"\xff\x7f" in frames or b"\x00\x80" in frames


def _safe_wav_duration(path: Path) -> float | None:
    try:
        return measure_audio_duration(path)
    except Exception:
        return None


def _safe_media_duration(path: Path) -> float | None:
    if not path.exists():
        return None
    try:
        return ffmpeg_service.get_duration(path)
    except Exception:
        return None


def _check_segment_timelines(
    source_segments: list[dict[str, Any]],
    translated: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> None:
    source_by_id = {int(item["id"]): item for item in source_segments if "id" in item}
    translated_by_id = {int(item["id"]): item for item in translated if "id" in item}

    for source in source_segments:
        segment_id = int(source["id"])
        translated_segment = translated_by_id.get(segment_id)
        if translated_segment is None:
            warnings.append(_warning("missing_translation", "Translated segment is missing.", segment_id))
            continue
        if not timeline_equal(source, translated_segment, TIMELINE_TOLERANCE):
            warnings.append(
                _warning(
                    "translated_timeline_changed",
                    "Translated segment start/end/duration differs from source_segments.json.",
                    segment_id,
                )
            )

    for segment in translated:
        segment_id = int(segment["id"])
        if segment_id not in source_by_id:
            warnings.append(_warning("orphan_translation", "Translated segment has no matching source segment.", segment_id))


def _check_subtitle_readability(translated: list[dict[str, Any]], warnings: list[dict[str, Any]]) -> None:
    for segment in translated:
        duration = float(segment.get("duration") or 0)
        text = str(segment.get("translated_text") or "")
        max_chars = int(segment.get("max_chars") or 0)
        if duration < 0.7:
            warnings.append(_warning("subtitle_too_short", "Subtitle duration is shorter than 0.7s.", segment["id"]))
        if duration > 6.0:
            warnings.append(_warning("subtitle_too_long", "Subtitle duration is longer than 6s.", segment["id"]))
        if max_chars and len(text) > max_chars:
            warnings.append(_warning("translation_too_long", "Translated text is long for its duration.", segment["id"]))


def _check_tts_tasks(
    translated: list[dict[str, Any]],
    tts_tasks: list[dict[str, Any]],
    project_id: int,
    warnings: list[dict[str, Any]],
) -> None:
    translated_by_id = {int(item["id"]): item for item in translated if "id" in item}
    for task in tts_tasks:
        task_id = int(task["id"])
        segment = translated_by_id.get(task_id)
        if segment is None:
            warnings.append(_warning("orphan_tts_task", "TTS task has no matching translated segment.", task_id))
            continue
        if not timeline_equal(task, segment, 0.25):
            warnings.append(
                _warning(
                    "tts_task_timeline_mismatch",
                    "TTS task start/end/duration differs from translated segment by more than 250ms.",
                    task_id,
                )
            )
        if not timeline_equal(task, segment, TIMELINE_TOLERANCE):
            warnings.append(
                _warning(
                    "tts_task_not_canonical",
                    "TTS task is not using the exact canonical translated segment timeline.",
                    task_id,
                )
            )

        output_path = Path(task["output_path"])
        if not output_path.is_absolute():
            output_path = project_dir(project_id) / output_path
        if not output_path.exists():
            warnings.append(_warning("missing_tts_chunk", "TTS chunk file is missing.", task_id))
            continue
        generated_duration = _safe_wav_duration(output_path)
        if generated_duration is None:
            warnings.append(_warning("tts_invalid_wav", "TTS chunk is not a readable WAV file.", task_id))
            continue
        target_duration = float(task.get("target_duration") or task.get("duration") or 0)
        if target_duration <= 0:
            warnings.append(_warning("tts_invalid_target_duration", "TTS task target duration is missing.", task_id))
        elif generated_duration > target_duration + 0.15:
            warnings.append(_warning("tts_overflow", "TTS chunk exceeds target end by more than 150ms.", task_id))


def _check_media_durations(project_id: int, video_duration: float | None, warnings: list[dict[str, Any]]) -> None:
    if video_duration is None:
        return

    for key, code, name, tolerance in [
        ("dub_track", "dub_track_duration_mismatch", "dub_track.wav", 0.001),
        ("final_audio", "final_audio_duration_mismatch", "final_audio.wav", 0.1),
    ]:
        path = artifact_path(project_id, key)
        if not path.exists():
            continue
        audio_duration = _safe_wav_duration(path)
        if audio_duration is None:
            warnings.append(_warning(f"{key}_invalid", f"{name} is not a readable WAV file."))
        elif abs(audio_duration - video_duration) > tolerance:
            warnings.append(
                _warning(
                    code,
                    f"{name} duration differs from normalized video beyond tolerance.",
                )
            )

    final_video = artifact_path(project_id, "final_video")
    final_video_duration = _safe_media_duration(final_video)
    if final_video_duration is not None and abs(final_video_duration - video_duration) > 0.1:
        warnings.append(
            _warning(
                "final_video_duration_mismatch",
                "final_full.mp4 duration differs from normalized video by more than 100ms.",
            )
        )


def _check_subtitle_blur_overlap(project_id: int, warnings: list[dict[str, Any]]) -> None:
    settings = get_settings()
    ass_path = artifact_path(project_id, "subtitles_ass")
    normalized = artifact_path(project_id, "normalized_video")
    if not ass_path.exists() or not normalized.exists():
        return
    try:
        info = ffmpeg_service.get_video_info(normalized)
    except Exception:
        return
    height = int(info.get("height") or 0)
    if not height:
        return

    manifest = read_json(artifact_path(project_id, "manifest"), default={}) or {}
    ass_metadata = manifest.get("artifacts", {}).get("subtitles_ass", {}).get("metadata", {})
    margin_v = int(ass_metadata.get("margin_v") or settings.subtitle_margin_v)
    blur_y_ratio = float(ass_metadata.get("blur_y_ratio") or settings.blur_y_ratio)
    expected_min_margin = int(height * (1.0 - blur_y_ratio)) + 24
    if margin_v < expected_min_margin:
        warnings.append(
            _warning(
                "subtitle_overlaps_blur_region",
                "ASS subtitle vertical margin places new text inside the old subtitle blur region.",
            )
        )


def generate_qc_report(project_id: int) -> dict[str, Any]:
    warnings: list[dict[str, Any]] = []
    source_segments = read_json(artifact_path(project_id, "source_segments"), default=[]) or []
    translated = read_json(artifact_path(project_id, "translated_segments"), default=[]) or []
    tts_tasks = read_json(artifact_path(project_id, "tts_tasks"), default=[]) or []
    video_duration = _safe_media_duration(artifact_path(project_id, "normalized_video"))

    _check_segment_timelines(source_segments, translated, warnings)
    _check_subtitle_readability(translated, warnings)
    _check_tts_tasks(translated, tts_tasks, project_id, warnings)
    _check_media_durations(project_id, video_duration, warnings)
    _check_subtitle_blur_overlap(project_id, warnings)

    required_keys = ["normalized_video"]
    subtitle_started = translated or artifact_path(project_id, "subtitles_ass").exists()
    dubbing_started = tts_tasks or artifact_path(project_id, "dub_track").exists()
    if subtitle_started:
        required_keys.extend(["subtitles_ass", "subtitles_srt", "subtitled_video"])
    if dubbing_started:
        required_keys.extend(["no_vocals", "dub_track", "final_audio", "final_video"])

    for key in required_keys:
        path = artifact_path(project_id, key)
        if not path.exists():
            warnings.append(_warning("missing_artifact", f"Missing artifact: {ARTIFACTS[key]}"))

    final_audio = artifact_path(project_id, "final_audio")
    if _has_clipping(final_audio):
        warnings.append(_warning("audio_clipping", "Final audio appears to contain clipped samples."))

    report = {"warnings": warnings, "warning_count": len(warnings)}
    write_json(artifact_path(project_id, "qc_report"), report)
    mark_artifact(project_id, "qc_report", artifact_path(project_id, "qc_report"))
    return report
