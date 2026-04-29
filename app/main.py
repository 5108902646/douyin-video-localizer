import logging
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.api import jobs, projects
from app.config import BASE_DIR, get_settings
from app.database import get_db, init_db
from app.models import Project


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s")

settings = get_settings()
templates = Jinja2Templates(directory=str(Path(BASE_DIR) / "app" / "templates"))

app = FastAPI(title=settings.app_name)
app.include_router(projects.router)
app.include_router(jobs.router)


@app.on_event("startup")
def startup() -> None:
    init_db()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/projects/{project_id}/view", response_class=HTMLResponse, include_in_schema=False)
def project_detail(project_id: int, request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return templates.TemplateResponse(
        "project_detail.html",
        {"request": request, "project": project},
    )

