from app.utils.ass import generate_ass_content


def test_generate_ass_content_contains_style_and_dialogue() -> None:
    segments = [
        {
            "id": 1,
            "start": 0.12,
            "end": 2.8,
            "translated_text": "Xin chao moi nguoi",
        }
    ]
    content = generate_ass_content(segments, 1080, 1920, {"font": "Arial", "margin_v": 140})

    assert "[Script Info]" in content
    assert "Style: Default,Arial" in content
    assert "Dialogue: 0,0:00:00.12,0:00:02.80" in content
    assert "Xin chao moi nguoi" in content


def test_generate_ass_escapes_override_braces() -> None:
    content = generate_ass_content(
        [{"id": 1, "start": 0, "end": 1, "translated_text": "A {bad} tag"}],
        720,
        1280,
        None,
    )
    assert r"A \{bad\} tag" in content

