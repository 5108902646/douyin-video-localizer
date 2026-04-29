from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


SourceType = Literal["upload", "url"]
ProjectStatus = Literal["created", "normalizing", "ready", "processing", "done", "error"]
JobType = Literal["subtitle", "dubbing", "full"]
JobStatus = Literal["pending", "running", "done", "error"]


class ProjectBase(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    source_type: SourceType
    source_url: str | None = None


class ProjectCreate(ProjectBase):
    pass


class UrlProjectRequest(BaseModel):
    url: HttpUrl
    name: str | None = None


class ProjectRead(BaseModel):
    id: int
    name: str
    source_type: str
    source_url: str | None
    status: str
    created_at: datetime
    updated_at: datetime
    original_video_path: str | None
    normalized_video_path: str | None
    duration: float | None
    artifacts: dict[str, Any] = Field(default_factory=dict)
    qc_report: dict[str, Any] | None = None

    model_config = ConfigDict(from_attributes=True)


class JobCreate(BaseModel):
    type: JobType


class JobRead(BaseModel):
    id: int
    project_id: int
    type: str
    status: str
    progress: int
    current_step: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class WordTimestamp(BaseModel):
    text: str
    start: float
    end: float
    confidence: float | None = None


class SourceSegment(BaseModel):
    id: int
    start: float
    end: float
    duration: float
    source_text: str
    words: list[WordTimestamp] = Field(default_factory=list)


class TranslatedSegment(BaseModel):
    id: int
    start: float
    end: float
    duration: float
    source_text: str
    translated_text: str
    max_chars: int
    speaker: str = "speaker_1"


class TTSTask(BaseModel):
    id: int
    start: float
    end: float
    duration: float
    text: str
    speaker: str
    target_duration: float
    output_path: str

