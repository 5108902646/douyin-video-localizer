import wave

from app.utils.audio import (
    create_tone_audio,
    measure_audio_duration,
    overlay_chunks_on_timeline,
    trim_or_pad_audio,
)


def _sample_at(path, seconds: float, channel_count: int = 2) -> int:
    with wave.open(str(path), "rb") as wav:
        frame = int(seconds * wav.getframerate())
        wav.setpos(frame)
        data = wav.readframes(1)
    left = int.from_bytes(data[:2], byteorder="little", signed=True)
    if channel_count == 1:
        return left
    return left


def _max_abs_between(path, start_seconds: float, end_seconds: float) -> int:
    with wave.open(str(path), "rb") as wav:
        start = int(start_seconds * wav.getframerate())
        end = int(end_seconds * wav.getframerate())
        wav.setpos(start)
        data = wav.readframes(end - start)
    values = [
        abs(int.from_bytes(data[index : index + 2], byteorder="little", signed=True))
        for index in range(0, len(data), 2)
    ]
    return max(values)


def test_overlay_chunks_preserves_timeline_length(tmp_path) -> None:
    chunk = tmp_path / "chunk.wav"
    output = tmp_path / "dub_track.wav"
    create_tone_audio(0.5, chunk, frequency=500)

    overlay_chunks_on_timeline(
        [{"path": chunk.as_posix(), "start": 1.0}],
        total_duration=3.0,
        output_path=output,
    )

    assert measure_audio_duration(output) == 3.0
    assert _sample_at(output, 0.2) == 0
    assert _max_abs_between(output, 1.05, 1.2) > 0
    assert _sample_at(output, 2.0) == 0


def test_overlay_chunks_uses_timestamps_not_sequential_concat(tmp_path) -> None:
    first = tmp_path / "first.wav"
    second = tmp_path / "second.wav"
    output = tmp_path / "dub_track.wav"
    create_tone_audio(0.25, first, frequency=440)
    create_tone_audio(0.25, second, frequency=660)

    overlay_chunks_on_timeline(
        [
            {"path": second.as_posix(), "start": 1.4},
            {"path": first.as_posix(), "start": 0.2},
        ],
        total_duration=2.0,
        output_path=output,
    )

    assert measure_audio_duration(output) == 2.0
    assert _max_abs_between(output, 0.22, 0.35) > 0
    assert _max_abs_between(output, 0.7, 1.1) == 0
    assert _max_abs_between(output, 1.42, 1.55) > 0


def test_overlay_truncates_chunk_at_video_end_without_extending_timeline(tmp_path) -> None:
    chunk = tmp_path / "late.wav"
    output = tmp_path / "dub_track.wav"
    create_tone_audio(1.0, chunk, frequency=500)

    overlay_chunks_on_timeline(
        [{"path": chunk.as_posix(), "start": 1.6}],
        total_duration=2.0,
        output_path=output,
    )

    assert measure_audio_duration(output) == 2.0
    assert _max_abs_between(output, 1.7, 1.9) > 0


def test_trim_or_pad_audio_matches_target_duration(tmp_path) -> None:
    source = tmp_path / "source.wav"
    short = tmp_path / "short.wav"
    long = tmp_path / "long.wav"
    create_tone_audio(0.5, source, frequency=500)

    trim_or_pad_audio(source, 1.0, short)
    trim_or_pad_audio(short, 0.25, long)

    assert measure_audio_duration(short) == 1.0
    assert measure_audio_duration(long) == 0.25
