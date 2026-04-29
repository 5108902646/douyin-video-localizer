import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from app.services import ffmpeg_service, translation_service
from app.services.qc_service import generate_qc_report
from app.utils.ass import generate_ass_file, safe_margin_above_blur
from app.utils.audio import measure_audio_duration
from app.utils.files import artifact_exists, artifact_metadata, artifact_path, mark_artifact, mark_step
from app.utils.json_io import read_json, write_json
from app.utils.timeline import (
    canonicalize_translated_segments,
    subtitle_content_signature,
    timeline_signature,
)
from app.utils.timecode import duration, seconds_to_srt_time


logger = logging.getLogger(__name__)
ProgressCallback = Callable[[int, str], None]


def _progress(callback: ProgressCallback | None, value: int, step: str) -> None:
    if callback:
        callback(value, step)


def transcribe_with_whisperx(audio_path: str | Path, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    audio_path = Path(audio_path)
    if cfg.mock_asr:
        return _mock_transcript(audio_path)

    try:
        import torch
        import whisperx

        device = "cuda" if torch.cuda.is_available() else "cpu"
        compute_type = "float16" if device == "cuda" else "int8"
        model = whisperx.load_model("large-v2", device, compute_type=compute_type)
        result = model.transcribe(str(audio_path))
        language = result.get("language", "zh")
        align_model, metadata = whisperx.load_align_model(language_code=language, device=device)
        aligned = whisperx.align(
            result["segments"],
            align_model,
            metadata,
            str(audio_path),
            device,
            return_char_alignments=False,
        )
        words = []
        for word in aligned.get("word_segments", []):
            if word.get("start") is None or word.get("end") is None:
                continue
            words.append(
                {
                    "text": str(word.get("word", "")).strip(),
                    "start": round(float(word["start"]), 3),
                    "end": round(float(word["end"]), 3),
                    "confidence": word.get("score"),
                }
            )
        return {
            "language": language,
            "duration": measure_audio_duration(audio_path),
            "words": words,
        }
    except Exception as exc:
        logger.warning("WhisperX unavailable or failed, using mock ASR. Error: %s", exc)
        return _mock_transcript(audio_path)


def _mock_transcript(audio_path: Path) -> dict[str, Any]:
    try:
        audio_duration = measure_audio_duration(audio_path)
    except Exception:
        audio_duration = 12.0
    audio_duration = max(2.0, audio_duration)
    tokens = [
        "ni",
        "hao",
        "jin",
        "tian",
        "wo",
        "men",
        "lai",
        "kan",
        "zhe",
        "ge",
        "shi",
        "pin",
        "nei",
        "rong",
    ]
    words: list[dict[str, Any]] = []
    cursor = 0.25
    index = 0
    while cursor < audio_duration - 0.2:
        word_duration = 0.28
        words.append(
            {
                "text": tokens[index % len(tokens)],
                "start": round(cursor, 3),
                "end": round(min(cursor + word_duration, audio_duration), 3),
                "confidence": 0.99,
            }
        )
        cursor += word_duration + (0.18 if index % 7 else 0.62)
        index += 1
    return {"language": "zh", "duration": round(audio_duration, 3), "words": words}


def segment_words(
    words: list[dict[str, Any]],
    pause_threshold: float = 0.45,
    max_duration: float = 5.5,
    max_chars: int = 58,
) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []

    def flush() -> None:
        if not current:
            return
        start = float(current[0]["start"])
        end = float(current[-1]["end"])
        source_text = " ".join(str(word["text"]).strip() for word in current).strip()
        segments.append(
            {
                "id": len(segments) + 1,
                "start": round(start, 3),
                "end": round(end, 3),
                "duration": duration(start, end),
                "source_text": source_text,
                "words": list(current),
            }
        )
        current.clear()

    previous_end: float | None = None
    for word in words:
        if word.get("start") is None or word.get("end") is None:
            continue
        start = float(word["start"])
        end = float(word["end"])
        pause = start - previous_end if previous_end is not None else 0.0
        current_text = " ".join(str(item["text"]) for item in current + [word])
        current_duration = end - float(current[0]["start"]) if current else 0.0
        if current and (pause > pause_threshold or current_duration > max_duration or len(current_text) > max_chars):
            flush()
        current.append(
            {
                "text": str(word.get("text", "")).strip(),
                "start": round(start, 3),
                "end": round(end, 3),
                "confidence": word.get("confidence"),
            }
        )
        previous_end = end
    flush()
    return segments


def generate_srt_file(segments: list[dict[str, Any]], output_path: str | Path) -> None:
    blocks: list[str] = []
    for index, segment in enumerate(segments, start=1):
        text = segment.get("translated_text") or segment.get("source_text") or ""
        blocks.append(
            "\n".join(
                [
                    str(index),
                    f"{seconds_to_srt_time(float(segment['start']))} --> "
                    f"{seconds_to_srt_time(float(segment['end']))}",
                    str(text),
                ]
            )
        )
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")


def run_subtitle_pipeline(
    project_id: int,
    normalized_video_path: str | Path,
    settings: Settings | None = None,
    progress_cb: ProgressCallback | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    normalized_video_path = Path(normalized_video_path)

    audio_16k = artifact_path(project_id, "audio_16k")
    transcript_path = artifact_path(project_id, "transcript_words")
    source_segments_path = artifact_path(project_id, "source_segments")
    translated_segments_path = artifact_path(project_id, "translated_segments")
    ass_path = artifact_path(project_id, "subtitles_ass")
    srt_path = artifact_path(project_id, "subtitles_srt")
    subtitled_path = artifact_path(project_id, "subtitled_video")

    _progress(progress_cb, 5, "extract_audio_16k")
    if not artifact_exists(project_id, "audio_16k"):
        mark_step(project_id, "extract_audio_16k", "running")
        ffmpeg_service.extract_audio_16k(normalized_video_path, audio_16k, cfg)
        mark_artifact(project_id, "audio_16k", audio_16k)
        mark_step(project_id, "extract_audio_16k", "done")

    _progress(progress_cb, 20, "transcribe_with_whisperx")
    if not artifact_exists(project_id, "transcript_words"):
        mark_step(project_id, "transcribe_with_whisperx", "running")
        transcript = transcribe_with_whisperx(audio_16k, cfg)
        write_json(transcript_path, transcript)
        mark_artifact(project_id, "transcript_words", transcript_path)
        mark_step(project_id, "transcribe_with_whisperx", "done", {"mock": cfg.mock_asr})
    else:
        transcript = read_json(transcript_path, default={})

    _progress(progress_cb, 35, "segment_words")
    if not artifact_exists(project_id, "source_segments"):
        mark_step(project_id, "segment_words", "running")
        source_segments = segment_words(transcript.get("words", []))
        write_json(source_segments_path, source_segments)
        mark_artifact(
            project_id,
            "source_segments",
            source_segments_path,
            metadata={"timeline_signature": timeline_signature(source_segments)},
        )
        mark_step(project_id, "segment_words", "done", {"count": len(source_segments)})
    else:
        source_segments = read_json(source_segments_path, default=[])

    source_timeline_signature = timeline_signature(source_segments)

    _progress(progress_cb, 50, "translate_segments")
    translated_metadata = artifact_metadata(project_id, "translated_segments")
    translated_needs_write = False
    if not artifact_exists(project_id, "translated_segments"):
        mark_step(project_id, "translate_segments", "running")
        translated_segments = translation_service.translate_segments(
            source_segments,
            source_lang=transcript.get("language", "zh"),
            target_lang=cfg.target_lang,
            settings=cfg,
        )
        translated_segments, _ = canonicalize_translated_segments(source_segments, translated_segments)
        translated_needs_write = True
    else:
        translated_segments = read_json(translated_segments_path, default=[])
        translated_segments, canonical_changed = canonicalize_translated_segments(
            source_segments,
            translated_segments,
        )
        translated_needs_write = (
            canonical_changed
            or translated_metadata.get("timeline_signature") != source_timeline_signature
        )

    if translated_needs_write:
        write_json(translated_segments_path, translated_segments)
        mark_artifact(
            project_id,
            "translated_segments",
            translated_segments_path,
            metadata={"timeline_signature": source_timeline_signature},
        )
        mark_step(project_id, "translate_segments", "done", {"mock": cfg.mock_translation})

    subtitle_signature = subtitle_content_signature(translated_segments)
    render_signature = (
        f"{subtitle_signature}:{cfg.subtitle_font}:{cfg.subtitle_margin_v}:"
        f"{cfg.blur_y_ratio}:{cfg.blur_h_ratio}"
    )

    _progress(progress_cb, 65, "generate_subtitles")
    subtitles_metadata = artifact_metadata(project_id, "subtitles_ass")
    if (
        not artifact_exists(project_id, "subtitles_ass")
        or not artifact_exists(project_id, "subtitles_srt")
        or subtitles_metadata.get("render_signature") != render_signature
        or subtitles_metadata.get("subtitle_signature") != subtitle_signature
        or subtitles_metadata.get("font") != cfg.subtitle_font
        or subtitles_metadata.get("configured_margin_v") != cfg.subtitle_margin_v
        or subtitles_metadata.get("blur_y_ratio") != cfg.blur_y_ratio
    ):
        mark_step(project_id, "generate_subtitles", "running")
        info = ffmpeg_service.get_video_info(normalized_video_path, cfg)
        width = int(info.get("width") or 1080)
        height = int(info.get("height") or 1920)
        margin_v = safe_margin_above_blur(
            height,
            cfg.subtitle_margin_v,
            cfg.blur_y_ratio,
        )
        generate_ass_file(
            translated_segments,
            width,
            height,
            {"font": cfg.subtitle_font, "margin_v": margin_v},
            ass_path,
        )
        generate_srt_file(translated_segments, srt_path)
        subtitle_metadata = {
            "timeline_signature": source_timeline_signature,
            "subtitle_signature": subtitle_signature,
            "render_signature": render_signature,
            "font": cfg.subtitle_font,
            "configured_margin_v": cfg.subtitle_margin_v,
            "margin_v": margin_v,
            "blur_y_ratio": cfg.blur_y_ratio,
            "blur_h_ratio": cfg.blur_h_ratio,
        }
        mark_artifact(project_id, "subtitles_ass", ass_path, metadata=subtitle_metadata)
        mark_artifact(project_id, "subtitles_srt", srt_path, metadata=subtitle_metadata)
        mark_step(project_id, "generate_subtitles", "done", {"margin_v": margin_v})

    _progress(progress_cb, 80, "blur_and_burn_subtitles")
    subtitled_metadata = artifact_metadata(project_id, "subtitled_video")
    if (
        not artifact_exists(project_id, "subtitled_video")
        or subtitled_metadata.get("render_signature") != render_signature
        or subtitled_metadata.get("subtitle_signature") != subtitle_signature
        or subtitled_metadata.get("blur_y_ratio") != cfg.blur_y_ratio
        or subtitled_metadata.get("blur_h_ratio") != cfg.blur_h_ratio
    ):
        mark_step(project_id, "blur_and_burn_subtitles", "running")
        ffmpeg_service.blur_and_burn_subtitles(
            normalized_video_path,
            ass_path,
            subtitled_path,
            cfg.blur_y_ratio,
            cfg.blur_h_ratio,
            cfg,
        )
        mark_artifact(
            project_id,
            "subtitled_video",
            subtitled_path,
            metadata={
                "timeline_signature": source_timeline_signature,
                "subtitle_signature": subtitle_signature,
                "render_signature": render_signature,
                "blur_y_ratio": cfg.blur_y_ratio,
                "blur_h_ratio": cfg.blur_h_ratio,
            },
        )
        mark_step(project_id, "blur_and_burn_subtitles", "done")

    _progress(progress_cb, 95, "qc_subtitle")
    report = generate_qc_report(project_id)
    _progress(progress_cb, 100, "subtitle_done")
    return report
