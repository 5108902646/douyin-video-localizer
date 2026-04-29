import asyncio
import logging
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path

from app.config import Settings, get_settings
from app.services.ffmpeg_service import run_command
from app.utils.audio import create_tone_audio


logger = logging.getLogger(__name__)


class TTSError(RuntimeError):
    pass


class BaseTTSProvider(ABC):
    @abstractmethod
    def synthesize(self, text: str, output_path: str | Path, target_duration: float, speaker: str) -> None:
        raise NotImplementedError


class MockTTSProvider(BaseTTSProvider):
    def synthesize(self, text: str, output_path: str | Path, target_duration: float, speaker: str) -> None:
        estimated = max(0.35, len(text) / 18.0)
        duration = min(max(estimated, target_duration * 0.55), max(0.45, target_duration * 1.10))
        frequency = 430.0 + (abs(hash(speaker)) % 120)
        create_tone_audio(duration, output_path, frequency=frequency)


class EdgeTTSProvider(BaseTTSProvider):
    def __init__(self, settings: Settings | None = None, voice: str = "vi-VN-HoaiMyNeural") -> None:
        self.settings = settings or get_settings()
        self.voice = voice

    def synthesize(self, text: str, output_path: str | Path, target_duration: float, speaker: str) -> None:
        try:
            import edge_tts
        except ImportError as exc:
            raise TTSError("edge-tts is not installed. Install it or set MOCK_TTS=true.") from exc

        async def _run() -> Path:
            mp3_path = Path(tempfile.mkstemp(suffix=".mp3")[1])
            communicate = edge_tts.Communicate(text, self.voice)
            await communicate.save(str(mp3_path))
            return mp3_path

        mp3 = asyncio.run(_run())
        try:
            run_command(
                [
                    self.settings.ffmpeg_bin,
                    "-y",
                    "-i",
                    str(mp3),
                    "-ac",
                    "2",
                    "-ar",
                    "48000",
                    "-sample_fmt",
                    "s16",
                    str(output_path),
                ]
            )
        finally:
            mp3.unlink(missing_ok=True)


class FutureVoiceCloneProvider(BaseTTSProvider):
    def synthesize(self, text: str, output_path: str | Path, target_duration: float, speaker: str) -> None:
        raise TTSError("Voice clone provider is a placeholder for CosyVoice/GPT-SoVITS/F5-TTS.")


def get_tts_provider(settings: Settings | None = None) -> BaseTTSProvider:
    cfg = settings or get_settings()
    if cfg.mock_tts:
        return MockTTSProvider()
    return EdgeTTSProvider(cfg)

