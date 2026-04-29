import json
import logging
from typing import Any

import httpx

from app.config import Settings, get_settings


logger = logging.getLogger(__name__)


class TranslationError(RuntimeError):
    pass


def _max_chars_for_duration(duration: float) -> int:
    return max(18, min(70, int(duration * 15)))


def _mock_translate_text(source_text: str, target_lang: str) -> str:
    if not source_text.strip():
        return ""
    return f"[{target_lang}] {source_text}"


def translate_segments(
    segments: list[dict[str, Any]],
    source_lang: str = "zh",
    target_lang: str = "vi",
    style: str = "natural short spoken Vietnamese",
    glossary: dict[str, str] | None = None,
    settings: Settings | None = None,
) -> list[dict[str, Any]]:
    cfg = settings or get_settings()
    if cfg.mock_translation:
        return [
            {
                "id": segment["id"],
                "start": segment["start"],
                "end": segment["end"],
                "duration": segment["duration"],
                "source_text": segment.get("source_text", ""),
                "translated_text": _mock_translate_text(segment.get("source_text", ""), target_lang),
                "max_chars": _max_chars_for_duration(float(segment["duration"])),
                "speaker": segment.get("speaker", "speaker_1"),
            }
            for segment in segments
        ]

    if not cfg.openai_api_key:
        raise TranslationError("OPENAI_API_KEY is required when MOCK_TRANSLATION=false.")

    transcript = "\n".join(f"{item['id']}. {item.get('source_text', '')}" for item in segments)
    prompt = (
        "Translate these short video subtitle segments. Keep each translation concise enough "
        "for the original duration. Return JSON only as a list of objects with id and translated_text.\n"
        f"Source language: {source_lang}\n"
        f"Target language: {target_lang}\n"
        f"Style: {style}\n"
        f"Glossary: {json.dumps(glossary or {}, ensure_ascii=False)}\n\n"
        f"{transcript}"
    )
    response = httpx.post(
        f"{cfg.openai_base_url.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {cfg.openai_api_key}"},
        json={
            "model": cfg.openai_model,
            "messages": [
                {"role": "system", "content": "You are a precise subtitle translator."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        },
        timeout=120,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"].strip()
    try:
        translated_items = json.loads(content)
    except json.JSONDecodeError as exc:
        logger.error("Translation response was not JSON: %s", content)
        raise TranslationError("Translation provider returned non-JSON output.") from exc

    by_id = {int(item["id"]): item["translated_text"] for item in translated_items}
    output = []
    for segment in segments:
        output.append(
            {
                "id": segment["id"],
                "start": segment["start"],
                "end": segment["end"],
                "duration": segment["duration"],
                "source_text": segment.get("source_text", ""),
                "translated_text": by_id.get(int(segment["id"]), segment.get("source_text", "")),
                "max_chars": _max_chars_for_duration(float(segment["duration"])),
                "speaker": segment.get("speaker", "speaker_1"),
            }
        )
    return output


def rewrite_shorter_for_tts(
    text: str,
    target_duration: float,
    target_lang: str = "vi",
    settings: Settings | None = None,
) -> str:
    cfg = settings or get_settings()
    if cfg.mock_translation:
        max_chars = _max_chars_for_duration(target_duration)
        return text[:max_chars].rstrip()
    if not cfg.openai_api_key:
        raise TranslationError("OPENAI_API_KEY is required to rewrite TTS text.")
    response = httpx.post(
        f"{cfg.openai_base_url.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {cfg.openai_api_key}"},
        json={
            "model": cfg.openai_model,
            "messages": [
                {
                    "role": "system",
                    "content": "Rewrite subtitles for short dubbing. Return only the rewritten line.",
                },
                {
                    "role": "user",
                    "content": (
                        f"Target language: {target_lang}\n"
                        f"Target duration: {target_duration:.2f}s\n"
                        f"Make this shorter while keeping meaning:\n{text}"
                    ),
                },
            ],
            "temperature": 0.2,
        },
        timeout=60,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"].strip()

