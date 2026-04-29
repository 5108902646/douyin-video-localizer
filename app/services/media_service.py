import shutil
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import Project
from app.services import ffmpeg_service
from app.utils.files import artifact_path, ensure_project_dirs, mark_artifact, mark_step


def normalize_project_video(project: Project, db: Session, settings: Settings | None = None) -> Project:
    cfg = settings or get_settings()
    if not project.original_video_path:
        raise RuntimeError("Project has no original video path.")
    ensure_project_dirs(project.id)
    normalized = artifact_path(project.id, "normalized_video")
    project.status = "normalizing"
    db.add(project)
    db.commit()

    mark_step(project.id, "normalize_video", "running")
    ffmpeg_service.normalize_video(project.original_video_path, normalized, cfg)
    info = ffmpeg_service.get_video_info(normalized, cfg)
    project.normalized_video_path = normalized.as_posix()
    project.duration = float(info.get("duration") or 0.0)
    project.status = "ready"
    db.add(project)
    db.commit()
    db.refresh(project)
    mark_artifact(project.id, "normalized_video", normalized)
    mark_step(project.id, "normalize_video", "done", {"duration": project.duration})
    return project


def save_original_upload(project_id: int, source_path: str | Path) -> Path:
    ensure_project_dirs(project_id)
    original = artifact_path(project_id, "original_video")
    shutil.copyfile(source_path, original)
    mark_artifact(project_id, "original_video", original)
    return original

