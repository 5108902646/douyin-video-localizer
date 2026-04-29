from pathlib import Path
from typing import Any

from app.utils.timecode import seconds_to_ass_time


def escape_ass_text(text: str) -> str:
    return text.replace("{", r"\{").replace("}", r"\}").replace("\n", r"\N")


def break_subtitle_text(text: str, min_chars: int = 18, max_chars: int = 28) -> str:
    words = text.strip().split()
    if not words:
        return ""
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        candidate = " ".join([*current, word]).strip()
        if current and len(candidate) > max_chars:
            lines.append(" ".join(current))
            current = [word]
            if len(lines) == 1:
                continue
        else:
            current.append(word)
    if current:
        lines.append(" ".join(current))
    if len(lines) <= 2:
        return r"\N".join(lines)

    first = lines[0]
    rest = " ".join(lines[1:])
    if len(first) < min_chars and rest:
        rest_words = rest.split()
        while rest_words and len(first) < min_chars:
            first = f"{first} {rest_words.pop(0)}".strip()
        rest = " ".join(rest_words)
    return r"\N".join([first, rest])


def safe_margin_above_blur(
    video_height: int,
    configured_margin_v: int,
    blur_y_ratio: float,
    padding: int = 24,
) -> int:
    blur_top = int(video_height * blur_y_ratio)
    minimum_margin = max(0, video_height - blur_top + padding)
    return max(configured_margin_v, minimum_margin)


def _ass_color(color: str) -> str:
    named = {
        "white": "&H00FFFFFF",
        "black": "&H00000000",
    }
    return named.get(color.lower(), color)


def generate_ass_content(
    segments: list[dict[str, Any]],
    video_width: int,
    video_height: int,
    style_config: dict[str, Any] | None = None,
) -> str:
    style = style_config or {}
    font = style.get("font", "Arial")
    font_size = int(style.get("font_size") or max(28, min(58, round(video_height * 0.048))))
    margin_v = int(style.get("margin_v", 130))
    primary = _ass_color(style.get("primary_color", "white"))
    outline = _ass_color(style.get("outline_color", "black"))
    shadow = int(style.get("shadow", 1))
    outline_width = int(style.get("outline", 3))

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        f"PlayResX: {video_width}",
        f"PlayResY: {video_height}",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font},{font_size},{primary},&H000000FF,{outline},&H64000000,"
        f"0,0,0,0,100,100,0,0,1,{outline_width},{shadow},2,40,40,{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    for segment in segments:
        start = seconds_to_ass_time(float(segment["start"]))
        end = seconds_to_ass_time(float(segment["end"]))
        text = segment.get("translated_text") or segment.get("text") or ""
        broken = break_subtitle_text(str(text))
        lines.append(f"Dialogue: 0,{start},{end},Default,,0,0,0,,{escape_ass_text(broken)}")

    return "\n".join(lines) + "\n"


def generate_ass_file(
    segments: list[dict[str, Any]],
    video_width: int,
    video_height: int,
    style_config: dict[str, Any] | None,
    output_path: str | Path,
) -> None:
    content = generate_ass_content(segments, video_width, video_height, style_config)
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
