from app.utils.timecode import clamp_time, duration, seconds_to_ass_time, seconds_to_srt_time


def test_seconds_to_srt_time() -> None:
    assert seconds_to_srt_time(0) == "00:00:00,000"
    assert seconds_to_srt_time(1.234) == "00:00:01,234"
    assert seconds_to_srt_time(3661.5) == "01:01:01,500"


def test_seconds_to_ass_time() -> None:
    assert seconds_to_ass_time(0) == "0:00:00.00"
    assert seconds_to_ass_time(1.236) == "0:00:01.24"
    assert seconds_to_ass_time(3661.5) == "1:01:01.50"


def test_clamp_and_duration() -> None:
    assert clamp_time(-1) == 0
    assert clamp_time(12, maximum=10) == 10
    assert duration(1.25, 4.75) == 3.5
    assert duration(5, 3) == 0

