from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.utils.json_io import read_json, write_json


ARTIFACTS = {
    "original_video": "original.mp4",
    "normalized_video": "normalized.mp4",
    "audio_16k": "audio_16k.wav",
    "original_audio": "original_audio.wav",
    "transcript_words": "transcript_words.json",
    "source_segments": "source_segments.json",
    "translated_segments": "translated_segments.json",
    "subtitles_ass": "subtitles.ass",
    "subtitles_srt": "subtitles.srt",
    "subtitled_video": "subtitled.mp4",
    "vocals": "vocals.wav",
    "no_vocals": "no_vocals.wav",
    "tts_tasks": "tts_tasks.json",
    "dub_track": "dub_track.wav",
    "final_audio": "final_audio.wav",
    "final_video": "final_full.mp4",
    "qc_report": "qc_report.json",
    "manifest": "manifest.json",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def project_dir(project_id: int) -> Path:
    return get_settings().projects_dir / str(project_id)


def ensure_project_dirs(project_id: int) -> Path:
    root = project_dir(project_id)
    (root / "dub_chunks").mkdir(parents=True, exist_ok=True)
    return root


def artifact_path(project_id: int, key: str) -> Path:
    if key not in ARTIFACTS:
        raise KeyError(f"Unknown artifact key: {key}")
    return ensure_project_dirs(project_id) / ARTIFACTS[key]


def dub_chunk_path(project_id: int, segment_id: int) -> Path:
    return ensure_project_dirs(project_id) / "dub_chunks" / f"{segment_id:04d}.wav"


def manifest_path(project_id: int) -> Path:
    return artifact_path(project_id, "manifest")


def relative_to_project(project_id: int, path: str | Path) -> str:
    root = project_dir(project_id)
    return Path(path).resolve().relative_to(root.resolve()).as_posix()


def load_manifest(project_id: int) -> dict[str, Any]:
    path = manifest_path(project_id)
    default = {"project_id": project_id, "artifacts": {}, "steps": {}, "updated_at": utc_now_iso()}
    return read_json(path, default=default)


def save_manifest(project_id: int, manifest: dict[str, Any]) -> None:
    manifest["updated_at"] = utc_now_iso()
    write_json(manifest_path(project_id), manifest)


def mark_artifact(
    project_id: int,
    key: str,
    path: str | Path,
    status: str = "done",
    metadata: dict[str, Any] | None = None,
) -> None:
    manifest = load_manifest(project_id)
    entry = {
        "path": relative_to_project(project_id, path),
        "status": status,
        "updated_at": utc_now_iso(),
    }
    if metadata:
        entry["metadata"] = metadata
    manifest.setdefault("artifacts", {})[key] = entry
    save_manifest(project_id, manifest)


def artifact_metadata(project_id: int, key: str) -> dict[str, Any]:
    manifest = load_manifest(project_id)
    artifact = manifest.get("artifacts", {}).get(key, {})
    metadata = artifact.get("metadata", {})
    return metadata if isinstance(metadata, dict) else {}


def mark_step(project_id: int, step: str, status: str, extra: dict[str, Any] | None = None) -> None:
    manifest = load_manifest(project_id)
    payload = {"status": status, "updated_at": utc_now_iso()}
    if extra:
        payload.update(extra)
    manifest.setdefault("steps", {})[step] = payload
    save_manifest(project_id, manifest)


def artifact_exists(project_id: int, key: str) -> bool:
    path = artifact_path(project_id, key)
    return path.exists() and path.stat().st_size > 0


def public_artifact_paths(project_id: int) -> dict[str, Any]:
    root = project_dir(project_id)
    paths: dict[str, Any] = {}
    for key, name in ARTIFACTS.items():
        path = root / name
        if path.exists() and key != "manifest":
            paths[key] = path.as_posix()
    dub_dir = root / "dub_chunks"
    if dub_dir.exists():
        chunks = sorted(p.as_posix() for p in dub_dir.glob("*.wav"))
        if chunks:
            paths["dub_chunks"] = chunks
    return paths
