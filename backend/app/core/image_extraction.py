from dataclasses import dataclass
import json
import re
from typing import Any

from app.core.medication import clean_medication_name


@dataclass(frozen=True)
class ImageExtraction:
    text: str
    candidates: tuple[str, ...]


_JSON_OBJECT = re.compile(r"\{.*\}", re.S)


class NoPrintedTextError(ValueError):
    pass
MAX_TEXT_LENGTH = 4000
MAX_CANDIDATES = 5


def parse_image_extraction(content: str) -> ImageExtraction:
    """Parse the vision model response without trusting inferred medical facts."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Empty image extraction response")

    payload: Any = None
    try:
        payload = json.loads(content)
    except ValueError:
        match = _JSON_OBJECT.search(content)
        if match:
            try:
                payload = json.loads(match.group(0))
            except ValueError as exc:
                raise ValueError("Image extraction response was not valid JSON") from exc
        else:
            raise ValueError("Image extraction response was not valid JSON")

    if not isinstance(payload, dict) or set(payload) - {"text", "candidates"} or "text" not in payload:
        raise ValueError("Image extraction response had an invalid schema")
    text = payload["text"]
    raw_candidates = payload.get("candidates", [])
    if not isinstance(text, str) or not text.strip():
        raise NoPrintedTextError("Image extraction response had empty text")
    if not isinstance(raw_candidates, list) or any(not isinstance(item, str) for item in raw_candidates):
        raise ValueError("Image extraction response had invalid candidates")

    normalized_text = " ".join(text.split())[:MAX_TEXT_LENGTH].rstrip()
    if not normalized_text:
        raise NoPrintedTextError("Image extraction response had empty text")
    candidates: list[str] = []
    seen: set[str] = set()
    for item in raw_candidates:
        try:
            candidate = clean_medication_name(item)
        except ValueError:
            continue
        key = candidate.casefold()
        if key in seen:
            continue
        seen.add(key)
        candidates.append(candidate)
        if len(candidates) >= MAX_CANDIDATES:
            break
    return ImageExtraction(normalized_text, tuple(candidates))
