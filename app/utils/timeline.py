import hashlib
import json
from typing import Any

from app.utils.timecode import duration


TIMELINE_TOLERANCE = 0.001


def rounded_time(value: Any) -> float:
    return round(float(value), 3)


def timeline_signature(segments: list[dict[str, Any]]) -> str:
    canonical = [
        {
            "id": int(segment["id"]),
            "start": rounded_time(segment["start"]),
            "end": rounded_time(segment["end"]),
            "duration": rounded_time(
                segment.get("duration", duration(float(segment["start"]), float(segment["end"])))
            ),
        }
        for segment in segments
    ]
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def task_signature(tasks: list[dict[str, Any]]) -> str:
    canonical = [
        {
            "id": int(task["id"]),
            "start": rounded_time(task["start"]),
            "end": rounded_time(task["end"]),
            "target_duration": rounded_time(task["target_duration"]),
            "text": str(task.get("text", "")),
            "speaker": str(task.get("speaker", "")),
        }
        for task in tasks
    ]
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def subtitle_content_signature(segments: list[dict[str, Any]]) -> str:
    canonical = [
        {
            "id": int(segment["id"]),
            "start": rounded_time(segment["start"]),
            "end": rounded_time(segment["end"]),
            "text": str(segment.get("translated_text") or segment.get("source_text") or ""),
        }
        for segment in segments
    ]
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def timeline_equal(left: dict[str, Any], right: dict[str, Any], tolerance: float = TIMELINE_TOLERANCE) -> bool:
    left_duration = float(left.get("duration", duration(float(left["start"]), float(left["end"]))))
    right_duration = float(right.get("duration", duration(float(right["start"]), float(right["end"]))))
    return (
        int(left["id"]) == int(right["id"])
        and abs(float(left["start"]) - float(right["start"])) <= tolerance
        and abs(float(left["end"]) - float(right["end"])) <= tolerance
        and abs(left_duration - right_duration) <= tolerance
    )


def canonicalize_translated_segments(
    source_segments: list[dict[str, Any]],
    translated_segments: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    by_id = {int(segment["id"]): segment for segment in translated_segments if "id" in segment}
    canonical: list[dict[str, Any]] = []
    changed = len(source_segments) != len(translated_segments)

    for source in source_segments:
        segment_id = int(source["id"])
        existing = by_id.get(segment_id, {})
        source_start = rounded_time(source["start"])
        source_end = rounded_time(source["end"])
        source_duration = duration(source_start, source_end)
        text = existing.get("translated_text") or source.get("translated_text") or source.get("source_text", "")
        canonical_segment = {
            "id": segment_id,
            "start": source_start,
            "end": source_end,
            "duration": source_duration,
            "source_text": source.get("source_text", existing.get("source_text", "")),
            "translated_text": text,
            "max_chars": int(existing.get("max_chars") or max(18, min(70, int(source_duration * 15)))),
            "speaker": existing.get("speaker", source.get("speaker", "speaker_1")),
        }
        if not existing or not timeline_equal(source, existing):
            changed = True
        for key in ("start", "end", "duration", "source_text"):
            if existing.get(key) != canonical_segment[key]:
                changed = True
        canonical.append(canonical_segment)

    return canonical, changed


def canonicalize_tts_tasks(
    translated_segments: list[dict[str, Any]],
    existing_tasks: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    by_id = {int(task["id"]): task for task in existing_tasks if "id" in task}
    canonical: list[dict[str, Any]] = []
    changed = len(translated_segments) != len(existing_tasks)

    for segment in translated_segments:
        segment_id = int(segment["id"])
        existing = by_id.get(segment_id, {})
        start = rounded_time(segment["start"])
        end = rounded_time(segment["end"])
        target_duration = duration(start, end)
        text = str(segment.get("translated_text", ""))
        speaker = str(segment.get("speaker", "speaker_1"))
        task = {
            "id": segment_id,
            "start": start,
            "end": end,
            "duration": target_duration,
            "text": text,
            "speaker": speaker,
            "target_duration": target_duration,
            "output_path": f"dub_chunks/{segment_id:04d}.wav",
        }
        if existing:
            for key in ("generated_duration", "rewrites", "overflow"):
                if key in existing:
                    task[key] = existing[key]
        if not existing or not timeline_equal(task, existing) or existing.get("text") != text:
            changed = True
        canonical.append(task)

    return canonical, changed
