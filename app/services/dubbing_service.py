import logging
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from app.services import ffmpeg_service, translation_service
from app.services.qc_service import generate_qc_report
from app.services.tts_service import get_tts_provider
from app.utils.audio import (
    create_silent_audio,
    fit_audio_duration,
    measure_audio_duration,
    overlay_chunks_on_timeline,
    trim_or_pad_audio,
)
from app.utils.files import (
    artifact_exists,
    artifact_metadata,
    artifact_path,
    mark_artifact,
    mark_step,
    project_dir,
)
from app.utils.json_io import read_json, write_json
from app.utils.timeline import (
    canonicalize_tts_tasks,
    subtitle_content_signature,
    task_signature,
    timeline_signature,
)


logger = logging.getLogger(__name__)
ProgressCallback = Callable[[int, str], None]


def _progress(callback: ProgressCallback | None, value: int, step: str) -> None:
    if callback:
        callback(value, step)


def _safe_audio_duration(path: str | Path) -> float | None:
    try:
        return measure_audio_duration(path)
    except Exception:
        return None


def _audio_duration_matches(path: str | Path, target_duration: float, tolerance: float = 0.1) -> bool:
    actual = _safe_audio_duration(path)
    return actual is not None and abs(actual - target_duration) <= tolerance


def separate_vocals(
    original_audio_path: str | Path,
    vocals_path: str | Path,
    no_vocals_path: str | Path,
    settings: Settings | None = None,
) -> None:
    cfg = settings or get_settings()
    original_audio_path = Path(original_audio_path)
    vocals_path = Path(vocals_path)
    no_vocals_path = Path(no_vocals_path)
    vocals_path.parent.mkdir(parents=True, exist_ok=True)
    no_vocals_path.parent.mkdir(parents=True, exist_ok=True)

    if cfg.mock_demucs:
        duration = measure_audio_duration(original_audio_path)
        create_silent_audio(duration, vocals_path)
        shutil.copyfile(original_audio_path, no_vocals_path)
        return

    output_root = original_audio_path.parent / "demucs_output"
    ffmpeg_service.run_command(
        [
            cfg.demucs_bin,
            "--two-stems=vocals",
            "-o",
            str(output_root),
            str(original_audio_path),
        ]
    )
    vocals_candidates = list(output_root.rglob("vocals.wav"))
    no_vocals_candidates = list(output_root.rglob("no_vocals.wav"))
    if not vocals_candidates or not no_vocals_candidates:
        raise RuntimeError("Demucs did not produce vocals.wav and no_vocals.wav.")
    shutil.copyfile(vocals_candidates[0], vocals_path)
    shutil.copyfile(no_vocals_candidates[0], no_vocals_path)


def extract_reference_audio(
    vocals_path: str | Path,
    segments: list[dict[str, Any]],
    output_path: str | Path,
    settings: Settings | None = None,
) -> None:
    cfg = settings or get_settings()
    candidate = next(
        (
            segment
            for segment in segments
            if 5.0 <= float(segment.get("duration", 0.0)) <= 15.0
        ),
        None,
    )
    if candidate is None and segments:
        candidate = segments[0]
    if candidate is None:
        create_silent_audio(5.0, output_path)
        return
    start = float(candidate["start"])
    clip_duration = max(1.0, min(15.0, float(candidate["duration"])))
    ffmpeg_service.run_command(
        [
            cfg.ffmpeg_bin,
            "-y",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{clip_duration:.3f}",
            "-i",
            str(vocals_path),
            "-ac",
            "1",
            "-ar",
            "48000",
            "-sample_fmt",
            "s16",
            str(output_path),
        ]
    )


def generate_tts_tasks(project_id: int, translated_segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tasks, _ = canonicalize_tts_tasks(translated_segments, [])
    return tasks


def _synthesize_task_with_fit(
    task: dict[str, Any],
    settings: Settings,
    output_path: Path,
    max_rewrites: int = 2,
) -> dict[str, Any]:
    provider = get_tts_provider(settings)
    text = str(task["text"])
    target_duration = float(task["target_duration"])
    speaker = str(task.get("speaker", "speaker_1"))
    rewrites = 0

    while True:
        provider.synthesize(text, output_path, target_duration, speaker)
        generated_duration = measure_audio_duration(output_path)
        if generated_duration <= target_duration * 1.25 or rewrites >= max_rewrites:
            break
        text = translation_service.rewrite_shorter_for_tts(
            text,
            target_duration,
            target_lang=settings.target_lang,
            settings=settings,
        )
        rewrites += 1

    generated_duration = measure_audio_duration(output_path)
    fit_audio_duration(output_path, target_duration, output_path)
    generated_duration = measure_audio_duration(output_path)

    task["text"] = text
    task["generated_duration"] = generated_duration
    task["rewrites"] = rewrites
    task["overflow"] = generated_duration > target_duration + 0.15
    return task


def run_dubbing_pipeline(
    project_id: int,
    normalized_video_path: str | Path,
    settings: Settings | None = None,
    progress_cb: ProgressCallback | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    normalized_video_path = Path(normalized_video_path)

    translated_segments_path = artifact_path(project_id, "translated_segments")
    if not translated_segments_path.exists():
        raise RuntimeError("translated_segments.json is missing. Run subtitle or full pipeline first.")

    original_audio = artifact_path(project_id, "original_audio")
    vocals = artifact_path(project_id, "vocals")
    no_vocals = artifact_path(project_id, "no_vocals")
    ref_audio = artifact_path(project_id, "vocals").parent / "ref_speaker_1.wav"
    tts_tasks_path = artifact_path(project_id, "tts_tasks")
    dub_track = artifact_path(project_id, "dub_track")
    final_audio = artifact_path(project_id, "final_audio")
    final_video = artifact_path(project_id, "final_video")
    subtitled_video = artifact_path(project_id, "subtitled_video")
    video_duration = ffmpeg_service.get_duration(normalized_video_path, cfg)

    _progress(progress_cb, 5, "extract_original_audio")
    if not artifact_exists(project_id, "original_audio"):
        mark_step(project_id, "extract_original_audio", "running")
        ffmpeg_service.extract_original_audio(normalized_video_path, original_audio, cfg)
        mark_artifact(project_id, "original_audio", original_audio)
        mark_step(project_id, "extract_original_audio", "done")

    _progress(progress_cb, 20, "separate_vocals")
    separation_metadata = artifact_metadata(project_id, "no_vocals")
    if (
        not artifact_exists(project_id, "vocals")
        or not artifact_exists(project_id, "no_vocals")
        or separation_metadata.get("mock_demucs") != cfg.mock_demucs
    ):
        mark_step(project_id, "separate_vocals", "running")
        separate_vocals(original_audio, vocals, no_vocals, cfg)
        mark_artifact(project_id, "vocals", vocals, metadata={"mock_demucs": cfg.mock_demucs})
        mark_artifact(project_id, "no_vocals", no_vocals, metadata={"mock_demucs": cfg.mock_demucs})
        mark_step(project_id, "separate_vocals", "done", {"mock": cfg.mock_demucs})

    translated_segments = read_json(translated_segments_path, default=[]) or []
    translated_timeline_signature = timeline_signature(translated_segments)
    translated_content_signature = subtitle_content_signature(translated_segments)
    _progress(progress_cb, 30, "extract_reference_audio")
    if not ref_audio.exists():
        mark_step(project_id, "extract_reference_audio", "running")
        extract_reference_audio(vocals, translated_segments, ref_audio, cfg)
        mark_step(project_id, "extract_reference_audio", "done")

    _progress(progress_cb, 40, "generate_tts_tasks")
    tts_metadata = artifact_metadata(project_id, "tts_tasks")
    force_regenerate_chunks = False
    if not artifact_exists(project_id, "tts_tasks"):
        mark_step(project_id, "generate_tts_tasks", "running")
        tts_tasks = generate_tts_tasks(project_id, translated_segments)
        force_regenerate_chunks = True
    else:
        existing_tasks = read_json(tts_tasks_path, default=[]) or []
        tts_tasks, tasks_changed = canonicalize_tts_tasks(translated_segments, existing_tasks)
        force_regenerate_chunks = (
            tasks_changed
            or tts_metadata.get("translated_timeline_signature") != translated_timeline_signature
            or tts_metadata.get("translated_content_signature") != translated_content_signature
        )

    if force_regenerate_chunks or not artifact_exists(project_id, "tts_tasks"):
        write_json(tts_tasks_path, tts_tasks)
        mark_artifact(
            project_id,
            "tts_tasks",
            tts_tasks_path,
            metadata={
                "translated_timeline_signature": translated_timeline_signature,
                "translated_content_signature": translated_content_signature,
            },
        )
        mark_step(project_id, "generate_tts_tasks", "done", {"count": len(tts_tasks)})

    _progress(progress_cb, 55, "generate_tts_chunks")
    updated_tasks = []
    mark_step(project_id, "generate_tts_chunks", "running")
    for task in tts_tasks:
        chunk_path = project_dir(project_id) / task["output_path"]
        chunk_is_reusable = False
        if not force_regenerate_chunks and chunk_path.exists() and chunk_path.stat().st_size > 0:
            actual_duration = _safe_audio_duration(chunk_path)
            chunk_is_reusable = (
                actual_duration is not None
                and actual_duration <= float(task["target_duration"]) + 0.15
            )
            if chunk_is_reusable:
                task["generated_duration"] = actual_duration
                task["overflow"] = actual_duration > float(task["target_duration"]) + 0.15
        if chunk_is_reusable:
            updated_tasks.append(task)
            continue
        updated_tasks.append(_synthesize_task_with_fit(task, cfg, chunk_path))
    write_json(tts_tasks_path, updated_tasks)
    updated_task_signature = task_signature(updated_tasks)
    mark_artifact(
        project_id,
        "tts_tasks",
        tts_tasks_path,
        metadata={
            "translated_timeline_signature": translated_timeline_signature,
            "translated_content_signature": translated_content_signature,
            "task_signature": updated_task_signature,
        },
    )
    mark_step(project_id, "generate_tts_chunks", "done", {"mock": cfg.mock_tts})

    _progress(progress_cb, 70, "build_dub_track")
    dub_metadata = artifact_metadata(project_id, "dub_track")
    dub_duration_ok = artifact_exists(project_id, "dub_track") and _audio_duration_matches(
        dub_track,
        video_duration,
        tolerance=0.001,
    )
    if (
        not artifact_exists(project_id, "dub_track")
        or not dub_duration_ok
        or dub_metadata.get("task_signature") != updated_task_signature
    ):
        mark_step(project_id, "build_dub_track", "running")
        overlay_inputs = [
            {**task, "path": (project_dir(project_id) / task["output_path"]).as_posix()}
            for task in updated_tasks
        ]
        overlay_chunks_on_timeline(overlay_inputs, video_duration, dub_track)
        mark_artifact(
            project_id,
            "dub_track",
            dub_track,
            metadata={"task_signature": updated_task_signature, "video_duration": video_duration},
        )
        mark_step(project_id, "build_dub_track", "done")

    _progress(progress_cb, 82, "mix_final_audio")
    final_audio_metadata = artifact_metadata(project_id, "final_audio")
    final_audio_duration_ok = artifact_exists(project_id, "final_audio") and _audio_duration_matches(
        final_audio,
        video_duration,
    )
    mix_metadata = {
        "task_signature": updated_task_signature,
        "video_duration": video_duration,
        "bgm_volume": cfg.bgm_volume,
        "voice_volume": cfg.voice_volume,
    }
    if (
        not artifact_exists(project_id, "final_audio")
        or not final_audio_duration_ok
        or any(final_audio_metadata.get(key) != value for key, value in mix_metadata.items())
    ):
        mark_step(project_id, "mix_final_audio", "running")
        ffmpeg_service.mix_audio(
            no_vocals,
            dub_track,
            final_audio,
            cfg.bgm_volume,
            cfg.voice_volume,
            settings=cfg,
            target_duration=video_duration,
        )
        if abs(measure_audio_duration(final_audio) - video_duration) > 0.1:
            trim_or_pad_audio(final_audio, video_duration, final_audio)
        mark_artifact(project_id, "final_audio", final_audio, metadata=mix_metadata)
        mark_step(project_id, "mix_final_audio", "done")

    _progress(progress_cb, 92, "merge_audio_video")
    final_video_metadata = artifact_metadata(project_id, "final_video")
    video_input = subtitled_video if subtitled_video.exists() else normalized_video_path
    video_input_kind = "subtitled" if subtitled_video.exists() else "normalized"
    video_input_metadata = artifact_metadata(project_id, "subtitled_video") if subtitled_video.exists() else {}
    final_video_expected_metadata = {
        **mix_metadata,
        "video_input": video_input_kind,
        "subtitle_signature": video_input_metadata.get("subtitle_signature"),
        "subtitle_render_signature": video_input_metadata.get("render_signature"),
    }
    if (
        not artifact_exists(project_id, "final_video")
        or any(final_video_metadata.get(key) != value for key, value in final_video_expected_metadata.items())
    ):
        mark_step(project_id, "merge_audio_video", "running")
        ffmpeg_service.merge_audio_video(
            video_input,
            final_audio,
            final_video,
            settings=cfg,
            target_duration=video_duration,
        )
        mark_artifact(project_id, "final_video", final_video, metadata=final_video_expected_metadata)
        mark_step(project_id, "merge_audio_video", "done")

    _progress(progress_cb, 98, "qc_dubbing")
    report = generate_qc_report(project_id)
    _progress(progress_cb, 100, "dubbing_done")
    return report
