import math
import os
import tempfile
import wave
from array import array
from pathlib import Path
from typing import Any


MAX_I16 = 32767
MIN_I16 = -32768


def _clamp_i16(value: int) -> int:
    return max(MIN_I16, min(MAX_I16, value))


def _read_wav_i16(path: str | Path) -> tuple[int, int, array]:
    with wave.open(str(path), "rb") as wav:
        sample_rate = wav.getframerate()
        channels = wav.getnchannels()
        sample_width = wav.getsampwidth()
        if sample_width != 2:
            raise ValueError(f"Only 16-bit PCM WAV is supported for timeline overlay: {path}")
        data = array("h")
        data.frombytes(wav.readframes(wav.getnframes()))
    return sample_rate, channels, data


def _write_wav_i16(path: str | Path, sample_rate: int, channels: int, samples: array) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(samples.tobytes())


def _convert_channels(samples: array, source_channels: int, target_channels: int) -> array:
    if source_channels == target_channels:
        return samples
    converted = array("h")
    if source_channels == 1 and target_channels == 2:
        for sample in samples:
            converted.extend([sample, sample])
        return converted
    if source_channels == 2 and target_channels == 1:
        for index in range(0, len(samples), 2):
            converted.append(int((samples[index] + samples[index + 1]) / 2))
        return converted
    raise ValueError(f"Unsupported channel conversion: {source_channels} -> {target_channels}")


def measure_audio_duration(path: str | Path) -> float:
    with wave.open(str(path), "rb") as wav:
        if wav.getframerate() == 0:
            return 0.0
        return round(wav.getnframes() / wav.getframerate(), 3)


def create_silent_audio(
    duration: float,
    output_path: str | Path,
    sample_rate: int = 48_000,
    channels: int = 2,
) -> None:
    frame_count = max(1, int(round(duration * sample_rate)))
    samples = array("h", [0]) * frame_count * channels
    _write_wav_i16(output_path, sample_rate, channels, samples)


def create_tone_audio(
    duration: float,
    output_path: str | Path,
    sample_rate: int = 48_000,
    channels: int = 2,
    frequency: float = 440.0,
    amplitude: float = 0.12,
) -> None:
    frame_count = max(1, int(round(duration * sample_rate)))
    samples = array("h")
    peak = int(MAX_I16 * amplitude)
    fade_frames = min(frame_count // 10, int(sample_rate * 0.03))
    for frame in range(frame_count):
        envelope = 1.0
        if fade_frames > 0:
            if frame < fade_frames:
                envelope = frame / fade_frames
            elif frame > frame_count - fade_frames:
                envelope = max(0.0, (frame_count - frame) / fade_frames)
        value = int(math.sin(2 * math.pi * frequency * frame / sample_rate) * peak * envelope)
        for _ in range(channels):
            samples.append(value)
    _write_wav_i16(output_path, sample_rate, channels, samples)


def overlay_chunks_on_timeline(
    chunks: list[dict[str, Any]],
    total_duration: float,
    output_path: str | Path,
    sample_rate: int = 48_000,
    channels: int = 2,
) -> None:
    frame_count = max(1, int(round(total_duration * sample_rate)))
    timeline = array("h", [0]) * frame_count * channels

    for chunk in chunks:
        path = Path(chunk.get("path") or chunk.get("output_path"))
        start = float(chunk["start"])
        if not path.exists():
            raise FileNotFoundError(f"Missing dub chunk: {path}")
        chunk_rate, chunk_channels, chunk_samples = _read_wav_i16(path)
        if chunk_rate != sample_rate:
            raise ValueError(f"Unexpected sample rate for {path}: {chunk_rate}, expected {sample_rate}")
        chunk_samples = _convert_channels(chunk_samples, chunk_channels, channels)
        start_index = max(0, int(round(start * sample_rate)) * channels)
        for offset, sample in enumerate(chunk_samples):
            timeline_index = start_index + offset
            if timeline_index >= len(timeline):
                break
            timeline[timeline_index] = _clamp_i16(timeline[timeline_index] + sample)

    _write_wav_i16(output_path, sample_rate, channels, timeline)


def _resample_nearest(samples: array, source_frames: int, target_frames: int, channels: int) -> array:
    if target_frames <= 0:
        target_frames = 1
    output = array("h")
    for target_frame in range(target_frames):
        source_frame = min(source_frames - 1, int(target_frame * source_frames / target_frames))
        start = source_frame * channels
        output.extend(samples[start : start + channels])
    return output


def fit_audio_duration(input_path: str | Path, target_duration: float, output_path: str | Path) -> None:
    sample_rate, channels, samples = _read_wav_i16(input_path)
    source_frames = max(1, len(samples) // channels)
    target_frames = max(1, int(round(target_duration * sample_rate)))

    if source_frames > target_frames:
        fitted = _resample_nearest(samples, source_frames, target_frames, channels)
    else:
        fitted = array("h", samples)
        missing = target_frames - source_frames
        if missing > 0:
            fitted.extend(array("h", [0]) * missing * channels)

    output = Path(output_path)
    if Path(input_path).resolve() == output.resolve():
        fd, tmp_name = tempfile.mkstemp(prefix=output.name, suffix=".wav", dir=output.parent)
        os.close(fd)
        try:
            _write_wav_i16(tmp_name, sample_rate, channels, fitted)
            os.replace(tmp_name, output)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
    else:
        _write_wav_i16(output, sample_rate, channels, fitted)


def trim_or_pad_audio(input_path: str | Path, target_duration: float, output_path: str | Path) -> None:
    sample_rate, channels, samples = _read_wav_i16(input_path)
    target_frames = max(1, int(round(target_duration * sample_rate)))
    target_samples = target_frames * channels
    adjusted = array("h", samples[:target_samples])
    if len(adjusted) < target_samples:
        adjusted.extend(array("h", [0]) * (target_samples - len(adjusted)))

    output = Path(output_path)
    if Path(input_path).resolve() == output.resolve():
        fd, tmp_name = tempfile.mkstemp(prefix=output.name, suffix=".wav", dir=output.parent)
        os.close(fd)
        try:
            _write_wav_i16(tmp_name, sample_rate, channels, adjusted)
            os.replace(tmp_name, output)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
    else:
        _write_wav_i16(output, sample_rate, channels, adjusted)
