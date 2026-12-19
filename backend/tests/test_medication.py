import json

import pytest

from app.core.medication import normalize_medication, parse_intent
from app.config import Settings


def test_parse_single_medication_intent() -> None:
    result = parse_intent('{"medication_name":"Metformin","confidence":0.9,"is_medication_query":true,"needs_clarification":false}')
    assert result.medication_name == "Metformin"


def test_rejects_untrusted_search_syntax() -> None:
    assert "\\+" in normalize_medication("drug + OR")


def test_malformed_extractor_is_rejected() -> None:
    with pytest.raises(ValueError):
        parse_intent('{"medication_name":"A","confidence":2,"is_medication_query":true,"needs_clarification":false}')


@pytest.mark.parametrize("overrides", [
    {"is_medication_query": False, "needs_clarification": True, "candidates": ["metformin"]},
    {"is_medication_query": False, "candidates": ["metformin"]},
    {"is_medication_query": True, "medication_name": "valsartan", "candidates": ["metformin"]},
])
def test_contradictory_intents_cannot_offer_medication_choices(overrides) -> None:
    payload = {"medication_name": None, "confidence": 0.9, "is_medication_query": False, "needs_clarification": False}
    with pytest.raises(ValueError):
        parse_intent(json.dumps({**payload, **overrides}))


def test_defaults_match_the_nexus_open_weights_testing_path() -> None:
    settings = Settings(_env_file=None)
    assert settings.fireworks_chat_model == "auto"
    assert settings.ranking_backend == "auto"
    assert settings.request_timeout_seconds == 8
    assert settings.passage_selection_timeout_seconds == 10
    assert settings.passage_selection_max_tokens == 4096
