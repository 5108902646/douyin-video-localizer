import logging
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import Job, Project
from app.services.dubbing_service import run_dubbing_pipeline
from app.services.subtitle_service import run_subtitle_pipeline


logger = logging.getLogger(__name__)


def _set_job(db: Session, job: Job, status: str, progress: int, step: str | None = None, error: str | None = None) -> None:
    job.status = status
    job.progress = progress
    job.current_step = step
    job.error_message = error
    db.add(job)
    db.commit()
    db.refresh(job)


def _make_progress_cb(db: Session, job: Job, offset: int = 0, scale: float = 1.0) -> Callable[[int, str], None]:
    def _callback(progress: int, step: str) -> None:
        mapped = min(99, offset + int(progress * scale))
        _set_job(db, job, "running", mapped, step)

    return _callback


def _load(db: Session, job_id: int) -> tuple[Job, Project]:
    job = db.get(Job, job_id)
    if job is None:
        raise RuntimeError(f"Job not found: {job_id}")
    project = db.get(Project, job.project_id)
    if project is None:
        raise RuntimeError(f"Project not found: {job.project_id}")
    if not project.normalized_video_path:
        raise RuntimeError("Project has no normalized video. Upload/normalize first.")
    return job, project


def run_subtitle_job(job_id: int) -> None:
    settings = get_settings()
    with SessionLocal() as db:
        job, project = _load(db, job_id)
        try:
            project.status = "processing"
            db.add(project)
            db.commit()
            _set_job(db, job, "running", 0, "starting_subtitle")
            run_subtitle_pipeline(
                project.id,
                project.normalized_video_path,
                settings,
                _make_progress_cb(db, job),
            )
            project.status = "done"
            db.add(project)
            _set_job(db, job, "done", 100, "subtitle_done")
        except Exception as exc:
            logger.exception("Subtitle job failed")
            project.status = "error"
            db.add(project)
            _set_job(db, job, "error", job.progress, job.current_step, str(exc))


def run_dubbing_job(job_id: int) -> None:
    settings = get_settings()
    with SessionLocal() as db:
        job, project = _load(db, job_id)
        try:
            project.status = "processing"
            db.add(project)
            db.commit()
            _set_job(db, job, "running", 0, "starting_dubbing")
            run_dubbing_pipeline(
                project.id,
                project.normalized_video_path,
                settings,
                _make_progress_cb(db, job),
            )
            project.status = "done"
            db.add(project)
            _set_job(db, job, "done", 100, "dubbing_done")
        except Exception as exc:
            logger.exception("Dubbing job failed")
            project.status = "error"
            db.add(project)
            _set_job(db, job, "error", job.progress, job.current_step, str(exc))


def run_full_job(job_id: int) -> None:
    settings = get_settings()
    with SessionLocal() as db:
        job, project = _load(db, job_id)
        try:
            project.status = "processing"
            db.add(project)
            db.commit()
            _set_job(db, job, "running", 0, "starting_full")
            run_subtitle_pipeline(
                project.id,
                project.normalized_video_path,
                settings,
                _make_progress_cb(db, job, offset=0, scale=0.48),
            )
            run_dubbing_pipeline(
                project.id,
                project.normalized_video_path,
                settings,
                _make_progress_cb(db, job, offset=50, scale=0.49),
            )
            project.status = "done"
            db.add(project)
            _set_job(db, job, "done", 100, "full_done")
        except Exception as exc:
            logger.exception("Full job failed")
            project.status = "error"
            db.add(project)
            _set_job(db, job, "error", job.progress, job.current_step, str(exc))

