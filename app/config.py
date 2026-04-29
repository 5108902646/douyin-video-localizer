from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "data"
PROJECTS_DIR = DATA_DIR / "projects"


class Settings(BaseSettings):
    app_name: str = "Douyin Video Localizer"
    database_url: str = f"sqlite:///{(DATA_DIR / 'app.db').as_posix()}"
    redis_url: str = "redis://localhost:6379/0"

    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    mock_asr: bool = True
    mock_tts: bool = True
    mock_translation: bool = True
    mock_demucs: bool = True

    blur_y_ratio: float = 0.70
    blur_h_ratio: float = 0.25
    bgm_volume: float = 0.65
    voice_volume: float = 1.25

    target_lang: str = "vi"
    subtitle_font: str = "Arial"
    subtitle_margin_v: int = 130

    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    demucs_bin: str = "demucs"
    yt_dlp_bin: str = "yt-dlp"

    data_dir: Path = DATA_DIR
    projects_dir: Path = PROJECTS_DIR

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.projects_dir.mkdir(parents=True, exist_ok=True)
    return settings

