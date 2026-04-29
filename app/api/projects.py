import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app import schemas
from app.database import get_db
from app.models import Job, Project
from app.services.downloader_service import DownloadError, download_video
from app.services.media_service import normalize_project_video
from app.utils.files import (
    artifact_path,
    ensure_project_dirs,
    load_manifest,
    mark_artifact,
    public_artifact_paths,
)
from app.utils.json_io import read_json
from app.workers.queue import get_queue
from app.workers import tasks


router = APIRouter(prefix="/projects", tags=["projects"])


def _project_payload(project: Project) -> dict:
    qc_path = artifact_path(project.id, "qc_report")
    return {
        "id": project.id,
        "name": project.name,
        "source_type": project.source_type,
        "source_url": project.source_url,
        "status": project.status,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
        "original_video_path": project.original_video_path,
        "normalized_video_path": project.normalized_video_path,
        "duration": project.duration,
        "artifacts": {
            "manifest": load_manifest(project.id),
            "paths": public_artifact_paths(project.id),
        },
        "qc_report": read_json(qc_path, default=None),
    }


def _create_job(db: Session, project: Project, job_type: schemas.JobType) -> Job:
    job = Job(project_id=project.id, type=job_type, status="pending", progress=0, current_step="queued")
    db.add(job)
    db.commit()
    db.refresh(job)
    function = {
        "subtitle": tasks.run_subtitle_job,
        "dubbing": tasks.run_dubbing_job,
        "full": tasks.run_full_job,
    }[job_type]
    try:
        get_queue().enqueue(function, job.id)
    except Exception as exc:
        job.status = "error"
        job.error_message = f"Could not enqueue job. Is Redis running? {exc}"
        db.add(job)
        db.commit()
        raise HTTPException(status_code=503, detail=job.error_message) from exc
    return job


@router.post("/upload", response_model=schemas.ProjectRead, status_code=201)
async def upload_project(
    file: UploadFile = File(...),
    name: str | None = Form(default=None),
    db: Session = Depends(get_db),
) -> dict:
    project = Project(name=name or file.filename or "uploaded-video", source_type="upload", status="created")
    db.add(project)
    db.commit()
    db.refresh(project)

    ensure_project_dirs(project.id)
    original = artifact_path(project.id, "original_video")
    try:
        with original.open("wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        mark_artifact(project.id, "original_video", original)
        project.original_video_path = original.as_posix()
        db.add(project)
        db.commit()
        db.refresh(project)
        project = normalize_project_video(project, db)
    except Exception as exc:
        project.status = "error"
        db.add(project)
        db.commit()
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return _project_payload(project)


@router.post("/from-url", response_model=schemas.ProjectRead, status_code=201)
def create_project_from_url(payload: schemas.UrlProjectRequest, db: Session = Depends(get_db)) -> dict:
    project = Project(
        name=payload.name or "downloaded-video",
        source_type="url",
        source_url=str(payload.url),
        status="created",
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    ensure_project_dirs(project.id)
    original = artifact_path(project.id, "original_video")
    try:
        download_video(str(payload.url), original)
        mark_artifact(project.id, "original_video", original)
        project.original_video_path = original.as_posix()
        db.add(project)
        db.commit()
        db.refresh(project)
        project = normalize_project_video(project, db)
    except DownloadError as exc:
        project.status = "error"
        db.add(project)
        db.commit()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        project.status = "error"
        db.add(project)
        db.commit()
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return _project_payload(project)


@router.get("/{project_id}", response_model=schemas.ProjectRead)
def get_project(project_id: int, db: Session = Depends(get_db)) -> dict:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return _project_payload(project)


@router.post("/{project_id}/jobs/subtitle", response_model=schemas.JobRead, status_code=201)
def create_subtitle_job(project_id: int, db: Session = Depends(get_db)) -> Job:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return _create_job(db, project, "subtitle")


@router.post("/{project_id}/jobs/dubbing", response_model=schemas.JobRead, status_code=201)
def create_dubbing_job(project_id: int, db: Session = Depends(get_db)) -> Job:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return _create_job(db, project, "dubbing")


@router.post("/{project_id}/jobs/full", response_model=schemas.JobRead, status_code=201)
def create_full_job(project_id: int, db: Session = Depends(get_db)) -> Job:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return _create_job(db, project, "full")


@router.get("/{project_id}/download/final")
def download_final(project_id: int, db: Session = Depends(get_db)) -> FileResponse:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    final_path = artifact_path(project_id, "final_video")
    if not final_path.exists():
        raise HTTPException(status_code=404, detail="final_full.mp4 is not ready yet.")
    return FileResponse(final_path, media_type="video/mp4", filename="final_full.mp4")


@router.get("/{project_id}/download/subtitled")
def download_subtitled(project_id: int, db: Session = Depends(get_db)) -> FileResponse:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    subtitled_path = artifact_path(project_id, "subtitled_video")
    if not subtitled_path.exists():
        raise HTTPException(status_code=404, detail="subtitled.mp4 is not ready yet.")
    return FileResponse(subtitled_path, media_type="video/mp4", filename="subtitled.mp4")


@router.get("/{project_id}/download/artifact/{artifact_name}")
def download_artifact(project_id: int, artifact_name: str, db: Session = Depends(get_db)) -> FileResponse:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    allowed = {
        "subtitles.ass": artifact_path(project_id, "subtitles_ass"),
        "subtitles.srt": artifact_path(project_id, "subtitles_srt"),
        "qc_report.json": artifact_path(project_id, "qc_report"),
    }
    path = allowed.get(artifact_name)
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="Artifact not found.")
    return FileResponse(path, filename=artifact_name)
