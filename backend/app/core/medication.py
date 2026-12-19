import json
import re
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class MedicationIntent:
    medication_name: Optional[str]
    is_medication_query: bool
    needs_clarification: bool
    candidates: tuple[str, ...] = ()


def parse_intent(content: str) -> MedicationIntent:
    """Parse and strictly validate extractor JSON; never trust it as instructions."""
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError("Malformed medication extraction JSON") from exc
    expected = {"medication_name", "confidence", "is_medication_query", "needs_clarification"}
    if not isinstance(data, dict) or set(data) - (expected | {"candidates"}) or not expected.issubset(data):
        raise ValueError("Unexpected medication extraction shape")
    name = data["medication_name"]
    confidence = data["confidence"]
    medication_query, clarify = data["is_medication_query"], data["needs_clarification"]
    if not isinstance(confidence, (float, int)) or isinstance(confidence, bool) or not 0 <= confidence <= 1:
        raise ValueError("Invalid extractor confidence")
    if not isinstance(medication_query, bool) or not isinstance(clarify, bool):
        raise ValueError("Invalid extractor flags")
    if clarify or not medication_query:
        if name is not None:
            raise ValueError("Unresolved intent must not select a medication")
    elif not isinstance(name, str):
        raise ValueError("Medication name is missing or invalid")
    if name is not None:
        name = clean_medication_name(name)
    raw_candidates = data.get("candidates", [])
    if not isinstance(raw_candidates, list) or any(not isinstance(x, str) for x in raw_candidates):
        raise ValueError("Invalid medication candidates")
    if not medication_query and (clarify or raw_candidates):
        raise ValueError("A non-medication query cannot require a medication selection")
    cleaned_candidates = [clean_medication_name(candidate) for candidate in raw_candidates]
    if name is not None and any(candidate.casefold() != name.casefold() for candidate in cleaned_candidates):
        raise ValueError("A resolved medication cannot have alternative candidates")
    candidates = tuple(dict.fromkeys(cleaned_candidates))[:5] if clarify else ()
    return MedicationIntent(name, medication_query, clarify, candidates)


def clean_medication_name(name: str) -> str:
    if not isinstance(name, str) or any(ord(char) < 32 for char in name):
        raise ValueError("Invalid medication search term")
    value = " ".join(name.split())
    if not value or len(value) > 100 or re.search(r"[\[\]{}<>]", value) or not re.search(r"[A-Za-z0-9]", value):
        raise ValueError("Invalid medication search term")
    return value


def normalize_medication(name: str) -> str:
    value = clean_medication_name(name)
    # OpenFDA query syntax characters are escaped before interpolation into a value.
    return re.sub(r'([+\-!(){}\[\]^"~*?:\\/])', r"\\\1", value)
