from pathlib import Path

from app.config import Settings, get_settings
from app.services.ffmpeg_service import run_command


class DownloadError(RuntimeError):
    pass


def download_video(url: str, output_path: str | Path, settings: Settings | None = None) -> None:
    cfg = settings or get_settings()
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        run_command(
            [
                cfg.yt_dlp_bin,
                "--no-playlist",
                "-f",
                "bv*+ba/b",
                "--merge-output-format",
                "mp4",
                "-o",
                str(target),
                url,
            ]
        )
    except Exception as exc:
        raise DownloadError(
            "Could not download this URL with yt-dlp. Please upload the video file manually."
        ) from exc

