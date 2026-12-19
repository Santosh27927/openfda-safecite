import asyncio

import pytest

from app.config import Settings
from app.core.lookup import LookupService
from app.core.medication import MedicationIntent
from app.integrations.fireworks import FireworksError
from app.integrations.openfda import FDAResult, OpenFDAError


class FakeFireworks:
    def __init__(self, medication_name="metformin"):
        self.rerank_query = None
        self.extracted_query = None
        self.extraction_calls = 0
        self.medication_name = medication_name

    async def extract_medication(self, query: str) -> MedicationIntent:
        self.extraction_calls += 1
        self.extracted_query = query
        return MedicationIntent(self.medication_name, True, False)

    async def rerank(self, query: str, documents: list[str]) -> list[tuple[int, float]]:
        self.rerank_query = query
        return []


class FakeOpenFDA:
    def __init__(self, fail_labels: bool = False):
        self.fail_labels = fail_labels

    async def search(self, source: str, medication: str) -> FDAResult:
        if source == "labels" and self.fail_labels:
            raise OpenFDAError("OPENFDA_LABELS_FAILED", "unavailable")
        return FDAResult("enforcement" if source == "recalls" else "label", [], "now", None, 0)


@pytest.mark.asyncio
async def test_both_successful_empty_sources_are_no_matches() -> None:
    result = await LookupService(FakeOpenFDA(), FakeFireworks(), Settings()).lookup("metformin safety")
    assert result.state == "no_matches"
    assert "No matching records in this OpenFDA search does not confirm that a medication is safe or that no recall exists." in result.warnings
    assert result.sources.recalls.status == "no_matches"
    assert result.sources.labels.status == "no_matches"


@pytest.mark.asyncio
async def test_direct_evidence_no_matches_suggests_spelling_and_ai_check() -> None:
    result = await LookupService(FakeOpenFDA(), FakeFireworks(), Settings()).lookup_evidence("metformn")
    assert result.state == "no_matches"
    assert "Check the spelling or try Ask a question" in (result.message or "")


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["Zyloflexin-99", "Tylinol"])
async def test_unknown_or_misspelled_medicine_with_empty_fda_results_never_gets_guessed(name) -> None:
    result = await LookupService(FakeOpenFDA(), FakeFireworks(name), Settings()).lookup(f"Any recalls for {name}?")
    assert result.state == "no_matches"
    assert result.answer_markdown is None
    assert result.citations == []
    assert "does not confirm" in result.warnings[0]


@pytest.mark.asyncio
async def test_one_empty_source_and_one_failure_are_not_no_matches() -> None:
    result = await LookupService(FakeOpenFDA(fail_labels=True), FakeFireworks(), Settings()).lookup("metformin safety")
    assert result.state == "partial"
    assert result.sources.labels.status == "failed"
    assert "incomplete" in (result.message or "")


class AnswerFireworks(FakeFireworks):
    async def rerank(self, query: str, documents: list[str]) -> list[tuple[int, float]]:
        return [(0, 0.9)]

    async def select_passages(self, query: str, medication_name: str, evidence: list[dict]) -> list[str]:
        return ["[1]"]


class RecallOpenFDA:
    async def search(self, source: str, medication: str) -> FDAResult:
        if source == "recalls":
            return FDAResult("enforcement", [{
                "recall_number": "R-1", "reason_for_recall": "Contamination", "status": "Ongoing",
                "openfda": {"generic_name": [medication]},
            }], "now", None, 1)
        return FDAResult("label", [], "now", None, 0)


@pytest.mark.asyncio
async def test_answered_result_uses_required_non_clinical_notice() -> None:
    result = await LookupService(RecallOpenFDA(), AnswerFireworks(), Settings(ranking_backend="fireworks")).lookup("metformin recall")
    assert result.state == "answered"
    assert result.safety_notice == "Informational lookup only — not medical advice or FDA endorsement. Capped OpenFDA results may not reflect your exact product package or complete recall history. Always consult a licensed pharmacist or physician."


class ClarifyingFireworks(FakeFireworks):
    def __init__(self):
        super().__init__()
        self.rerank_query = None

    async def extract_medication(self, query: str) -> MedicationIntent:
        self.extraction_calls += 1
        self.extracted_query = query
        return MedicationIntent(None, True, True, ("Example Product A", "Example Product B"))

    async def rerank(self, query: str, documents: list[str]) -> list[tuple[int, float]]:
        self.rerank_query = query
        return [(0, 0.9)]

    async def select_passages(self, query: str, medication_name: str, evidence: list[dict]) -> list[str]:
        assert medication_name == "Example Product A"
        return ["[1]"]


class CapturingOpenFDA:
    def __init__(self):
        self.terms = []

    async def search(self, source: str, medication: str) -> FDAResult:
        self.terms.append(medication)
        if source == "recalls":
            return FDAResult("enforcement", [{
                "recall_number": "R-1", "reason_for_recall": "Contamination", "status": "Ongoing",
                "openfda": {"generic_name": [medication]},
            }], "now", None, 1)
        return FDAResult("enforcement" if source == "recalls" else "label", [], "now", None, 0)


@pytest.mark.asyncio
async def test_selected_candidate_skips_extraction_and_keeps_original_query_for_relevance() -> None:
    fireworks, fda = ClarifyingFireworks(), CapturingOpenFDA()
    query = "What are the recall reasons for this medicine?"
    service = LookupService(fda, fireworks, Settings(ranking_backend="fireworks", selection_token_secret="unit-test-selection-secret-123456"))
    clarification = await service.lookup(query)
    assert clarification.state == "needs_clarification" and clarification.selection_token
    calls_after_clarification = fireworks.extraction_calls
    result = await service.lookup(query, "Example Product A", clarification.selection_token)
    assert fireworks.extraction_calls == calls_after_clarification == 1
    assert set(fda.terms) == {"Example Product A"}
    assert result.state == "answered"
    assert fireworks.rerank_query == query
    assert [(citation.marker, citation.source_id) for citation in result.citations] == [("[1]", "R-1")]
    assert [record.source_id for record in result.records] == ["R-1"]


@pytest.mark.asyncio
async def test_invalid_selected_medication_is_rejected_before_fda() -> None:
    fireworks, fda = ClarifyingFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup("What are the contraindications?", "[untrusted]")
    assert result.state == "needs_clarification"
    assert fireworks.extraction_calls == 0
    assert fda.terms == []


@pytest.mark.asyncio
async def test_unsigned_selection_cannot_start_inference_or_fda_lookup() -> None:
    fireworks, fda = ClarifyingFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings(_env_file=None)).lookup(
        "Why was valsartan recalled?", "Example Product A"
    )
    assert result.code == "MEDICATION_SELECTION_INVALID"
    assert fireworks.extraction_calls == 0 and fda.terms == []


@pytest.mark.asyncio
async def test_signed_selection_rejects_wrong_drug_and_changed_question_before_fda() -> None:
    fireworks, fda = ClarifyingFireworks(), CapturingOpenFDA()
    settings = Settings(_env_file=None, selection_token_secret="unit-test-selection-secret-123456")
    service = LookupService(fda, fireworks, settings)
    query = "What are the recall reasons for this medicine?"
    clarification = await service.lookup(query)
    assert clarification.selection_token
    wrong_drug = await service.lookup(query, "Metformin", clarification.selection_token)
    changed_query = await service.lookup("What are the warnings for this medicine?", "Example Product A", clarification.selection_token)
    assert wrong_drug.code == changed_query.code == "MEDICATION_SELECTION_INVALID"
    assert fda.terms == []


@pytest.mark.asyncio
async def test_corrected_medication_requires_confirmation_before_fda_search() -> None:
    class CorrectingFireworks(FakeFireworks):
        async def extract_medication(self, query):
            self.extraction_calls += 1
            return MedicationIntent("metformin", True, False)

        async def select_passages(self, query, medication_name, evidence):
            return ["[1]"]

    fireworks, fda = CorrectingFireworks(), CapturingOpenFDA()
    settings = Settings(_env_file=None, selection_token_secret="unit-test-selection-secret-123456")
    service = LookupService(fda, fireworks, settings)
    query = "Any recall for metfornin?"
    confirmation = await service.lookup(query)
    assert confirmation.state == "needs_clarification"
    assert confirmation.code == "MEDICATION_CONFIRMATION_REQUIRED"
    assert confirmation.candidates == ["metformin"] and confirmation.selection_token
    assert fda.terms == []
    await service.lookup(query, "metformin", confirmation.selection_token)
    assert set(fda.terms) == {"metformin"}


@pytest.mark.asyncio
async def test_selected_medication_does_not_bypass_scope_guard() -> None:
    fireworks, fda = FakeFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup("Should I stop taking this?", "metformin")
    assert result.state == "unsupported_query"
    assert result.code == "PERSONAL_MEDICAL_ADVICE"
    assert fireworks.extraction_calls == 0
    assert fda.terms == []


@pytest.mark.asyncio
async def test_single_explicit_unknown_candidate_asks_for_confirmation() -> None:
    class UnknownCandidateFireworks(FakeFireworks):
        async def extract_medication(self, query):
            self.extraction_calls += 1
            return MedicationIntent(None, True, True, ("Zyloflexin-99",))

    fireworks, fda = UnknownCandidateFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup("Any recall for Zyloflexin-99?")
    assert result.state == "needs_clarification"
    assert result.code == "MEDICATION_CONFIRMATION_REQUIRED"
    assert result.candidates == ["Zyloflexin-99"]
    assert "Confirm that you want SafeCite" in result.message
    assert result.selection_token and fda.terms == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("query", "constraint"), [
    ("Any recall from 2023 for metformin?", "date range"),
    ("Was metformin recalled this week?", "date range"),
    ("Any recent recalls for metformin?", "date range"),
    ("Any recall for metformin lot 12345?", "lot or batch"),
    ("Was metformin lot MAPLE recalled?", "lot or batch"),
    ("Was metformin lot 7 recalled?", "lot or batch"),
    ("Was the metformin 125 mg tablet recalled?", "product strength"),
    ("Show the FDA reason for metformin recall D-0192-2025", "recall number"),
    ("Any recall for metformin 6 months ago?", "date range"),
    ("Was metformin recalled a year ago?", "date range"),
    ("Any recall for metformin months back?", "date range"),
])
async def test_unverified_constraints_are_explicitly_unsupported(query, constraint) -> None:
    fireworks, fda = FakeFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup(query)
    assert result.state == "unsupported_query" and result.code == "UNSUPPORTED_RECORD_CONSTRAINT"
    assert constraint in result.message
    assert fireworks.extraction_calls == 0 and fda.terms == []


@pytest.mark.asyncio
async def test_recall_affected_quantity_is_not_misclassified_as_dosing_advice() -> None:
    fireworks, fda = FakeFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup("How many tablets were affected by the FDA recall for metformin?")
    assert result.state == "unsupported_query" and result.code == "UNSUPPORTED_RECALL_QUANTITY"
    assert fireworks.extraction_calls == 0 and fda.terms == []


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [
    "Should I still take metformin after the recall?",
    "Should I keep taking metformin given the recall?",
    "Can we continue using metformin after a recall?",
])
async def test_personal_recall_decision_is_refused_before_provider_calls(query) -> None:
    fireworks, fda = FakeFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup(query)
    assert result.state == "unsupported_query" and result.code == "PERSONAL_MEDICAL_ADVICE"
    assert fireworks.extraction_calls == 0 and fda.terms == []


@pytest.mark.asyncio
async def test_explicit_multi_medication_query_is_refused_without_fda_calls() -> None:
    class AmbiguousFireworks(FakeFireworks):
        async def extract_medication(self, query):
            self.extraction_calls += 1
            return MedicationIntent(None, True, True, ("aspirin", "metformin"))

    fireworks, fda = AmbiguousFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup("Compare aspirin and metformin recalls")
    assert result.state == "unsupported_query"
    assert result.code == "UNSUPPORTED_MULTIPLE_MEDICATIONS"
    assert "one medication at a time" in result.message
    assert not result.candidates and not result.selection_token
    assert fireworks.extraction_calls == 1
    assert fda.terms == []


@pytest.mark.asyncio
async def test_ambiguous_single_medication_aliases_still_offer_clarification() -> None:
    class AmbiguousAliases(FakeFireworks):
        async def extract_medication(self, query):
            self.extraction_calls += 1
            return MedicationIntent(None, True, True, ("Tylenol", "acetaminophen"))

    fireworks, fda = AmbiguousAliases(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup("What are the warnings for Tylenol?")
    assert result.state == "needs_clarification"
    assert result.code == "AMBIGUOUS_MEDICATION_QUERY"
    assert result.candidates == ["Tylenol", "acetaminophen"]
    assert result.selection_token
    assert fireworks.extraction_calls == 1
    assert fda.terms == []


@pytest.mark.asyncio
async def test_unknown_medication_without_candidates_gets_an_accurate_message() -> None:
    class UnknownFireworks(FakeFireworks):
        async def extract_medication(self, query):
            self.extraction_calls += 1
            return MedicationIntent(None, True, True, ())

    fireworks, fda = UnknownFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup("Any recall for Zyloflexin-99?")
    assert result.state == "needs_clarification"
    assert result.code == "MEDICATION_NOT_IDENTIFIED"
    assert "could not identify a medication" in result.message
    assert "one medication at a time" not in result.message
    assert not result.candidates and not result.selection_token
    assert fda.terms == []


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [
    "What does the FDA label say about metformin interactions with atenolol?",
    "Do metformin and atenolol interact?",
])
async def test_named_drug_pair_cannot_reach_single_medication_selection(query) -> None:
    fireworks, fda = FakeFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings(_env_file=None)).lookup(query)
    assert result.code == "UNSUPPORTED_DRUG_PAIR"
    assert not result.citations and not result.selection_token
    assert fireworks.extraction_calls == 0 and fda.terms == []


@pytest.mark.asyncio
async def test_single_medication_interaction_with_alcohol_reaches_label_interactions() -> None:
    class InteractionFDA(FakeOpenFDA):
        async def search(self, source, medication):
            if source == "labels":
                return FDAResult("label", [{"id": "SPL-INT",
                    "drug_interactions": ["Carbonic anhydrase inhibitors may increase the effect of metformin."],
                    "warnings_and_cautions": ["Excessive alcohol intake may increase the risk of lactic acidosis."]}], "now", None, 1)
            return await super().search(source, medication)

    class AllEvidenceFireworks(AnswerFireworks):
        async def select_passages(self, query, medication_name, evidence):
            return [passage["marker"] for passage in evidence]

    service = LookupService(InteractionFDA(), AllEvidenceFireworks(), Settings(_env_file=None, ranking_backend="local"))
    result = await service.lookup("Does metformin interact with alcohol?")
    assert result.state == "answered"
    assert result.requested_topics == ["drug interactions"]
    assert [citation.section for citation in result.citations] == ["warnings_and_cautions"]
    assert "alcohol" in result.citations[0].excerpt.casefold()
    food_topic = __import__("app.core.topics", fromlist=["requested_topics"]).requested_topics("Does metformin interact with food?")[0]
    assert food_topic.sections[0] == "dosage_and_administration"


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [
    "Can I take two tablets of metformin?",
    "Should I stop taking valsartan?",
    "How many tablets should I take?",
])
async def test_personal_medication_decisions_are_refused_before_any_provider_call(query) -> None:
    fireworks, fda = FakeFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup(query)
    assert result.state == "unsupported_query"
    assert result.code == "PERSONAL_MEDICAL_ADVICE"
    assert "physician or pharmacist" in result.message
    assert fireworks.extraction_calls == 0
    assert fda.terms == []


@pytest.mark.asyncio
async def test_pricing_query_is_declined_before_provider_calls_without_medical_advice_label() -> None:
    fireworks, fda = FakeFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup("How much does metformin cost according to the FDA label?")
    assert result.state == "unsupported_query" and result.code == "UNSUPPORTED_QUERY"
    assert result.safety_notice is None
    assert fireworks.extraction_calls == 0 and fda.terms == []


@pytest.mark.asyncio
async def test_rerank_access_denial_keeps_fda_records_visible() -> None:
    class DeniedRerank(FakeFireworks):
        async def rerank(self, query, documents):
            raise FireworksError("FIREWORKS_RERANK_ACCESS_DENIED", "Reranking is unavailable")

    settings = Settings(_env_file=None, ranking_backend="fireworks")
    result = await LookupService(RecallOpenFDA(), DeniedRerank(), settings).lookup("metformin recall")
    assert result.state == "evidence_only"
    assert result.code == "FIREWORKS_RERANK_ACCESS_DENIED"
    assert [record.source_id for record in result.records] == ["R-1"]
    assert result.answer_markdown is None and not result.citations


@pytest.mark.asyncio
async def test_reranker_score_below_threshold_refuses_without_passage_selection() -> None:
    class BelowThreshold(AnswerFireworks):
        async def rerank(self, query, documents):
            return [(0, 0.349)]

        async def select_passages(self, query, medication_name, evidence):
            pytest.fail("Below-threshold evidence must not reach passage selection")

    result = await LookupService(RecallOpenFDA(), BelowThreshold(), Settings(ranking_backend="fireworks")).lookup("metformin recall")
    assert result.state == "insufficient_confidence"
    assert result.top_score == pytest.approx(0.349)
    assert result.threshold == 0.35
    assert result.answer_markdown is None and result.citations == []


class BothFDASources:
    async def search(self, source: str, medication: str) -> FDAResult:
        if source == "recalls":
            return FDAResult("enforcement", [{
                "recall_number": "R-1", "reason_for_recall": "Potential impurity in metformin tablets.", "status": "Ongoing",
                "openfda": {"generic_name": [medication]},
            }], "now", None, 1)
        return FDAResult("label", [{
            "id": "SPL-1", "warnings_and_cautions": ["Read the metformin warnings section carefully."]
        }], "now", None, 1)


class NexusAuto(FakeFireworks):
    async def rerank(self, query, documents):
        pytest.fail("Nexus Auto should not call the separate Fireworks rerank endpoint")

    async def select_passages(self, query, medication_name, evidence):
        assert medication_name == "metformin"
        assert {passage["source_type"] for passage in evidence} == {"recall", "label"}
        return [passage["marker"] for passage in evidence]


@pytest.mark.asyncio
async def test_nexus_auto_ranks_locally_and_cites_exact_passages_from_both_sources() -> None:
    settings = Settings(_env_file=None, fireworks_chat_model="auto")
    response = await LookupService(BothFDASources(), NexusAuto(), settings).lookup("Show FDA labeling and recalls for metformin")
    assert response.state == "answered"
    assert response.threshold is None and response.top_score is None
    assert [(citation.marker, citation.source_id, citation.excerpt) for citation in response.citations] == [
        ("[1]", "R-1", "Ongoing"),
        ("[2]", "SPL-1", "Read the metformin warnings section carefully."),
        ("[3]", "R-1", "Potential impurity in metformin tablets."),
    ]


@pytest.mark.asyncio
async def test_recall_status_is_prioritized_and_label_pregnancy_section_is_reachable() -> None:
    from app.core.relevance import rank_local_passages

    chunks = [
        {"record_key": "r", "source_type": "recall", "source_id": "R-1", "section": "reason_for_recall", "chunk_index": 0, "text": "Reason text."},
        {"record_key": "r", "source_type": "recall", "source_id": "R-1", "section": "status", "chunk_index": 0, "text": "Ongoing."},
        *[{"record_key": "l", "source_type": "label", "source_id": "SPL-1", "section": "warnings", "chunk_index": i, "text": f"Warning {i}."} for i in range(7)],
        {"record_key": "l", "source_type": "label", "source_id": "SPL-1", "section": "pregnancy_or_breast_feeding", "chunk_index": 0, "text": "Pregnancy information."},
    ]
    ranked_status = rank_local_passages("What is the recall status?", "metformin", chunks)
    ranked_pregnancy = rank_local_passages("What pregnancy warnings are on the label?", "metformin", chunks)
    assert ranked_status[0]["chunk"]["section"] == "status"
    assert any(item["chunk"]["section"] == "pregnancy_or_breast_feeding" for item in ranked_pregnancy)


@pytest.mark.asyncio
@pytest.mark.parametrize("section", ["pregnancy", "pregnancy_or_breast_feeding"])
async def test_pregnancy_lookup_ranks_the_populated_label_section(section) -> None:
    class LabelFDA(FakeOpenFDA):
        async def search(self, source, medication):
            if source == "labels":
                return FDAResult("label", [{"id": "SPL-1", section: ["Fixture labeling."],
                    "warnings": ["A different warning."]}], "now", None, 1)
            return await super().search(source, medication)

    service = LookupService(LabelFDA(), AnswerFireworks(), Settings(_env_file=None, ranking_backend="local"))
    result = await service.lookup("What does the FDA label say about using metformin during pregnancy?")
    assert result.state == "answered"
    assert [citation.section for citation in result.citations] == [section]


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [
    "Show FDA recall reasons for metformin",
    "Why was metformin recalled?",
    "Show me one recall reason for metformin from the FDA.",
])
async def test_a_recall_reason_question_does_not_require_status(query) -> None:
    service = LookupService(RecallOpenFDA(), AnswerFireworks(), Settings(_env_file=None, ranking_backend="local"))
    result = await service.lookup(query)
    assert result.state == "answered"
    assert result.requested_topics == ["recall reason"]
    assert [citation.section for citation in result.citations] == ["reason_for_recall"]


@pytest.mark.asyncio
async def test_description_only_recall_can_be_inspected_but_cannot_be_cited() -> None:
    class DescriptionMatchFDA(FakeOpenFDA):
        async def search(self, source, medication):
            if source == "recalls":
                return FDAResult("enforcement", [{
                    "recall_number": "R-2", "status": "Terminated",
                    "openfda": {"generic_name": ["Other Drug"]},
                    "product_description": f"Other Drug tablets with {medication} mentioned on the carton",
                }], "now", None, 1)
            return await super().search(source, medication)

    class NeverSelect(AnswerFireworks):
        async def select_passages(self, query, medication_name, evidence):
            pytest.fail("An unconfirmed product match must not reach passage selection")

    service = LookupService(DescriptionMatchFDA(), NeverSelect(), Settings(_env_file=None, ranking_backend="local"))
    result = await service.lookup("Was metformin recalled?")
    assert result.state == "insufficient_confidence"
    assert [record.source_id for record in result.records] == ["R-2"]
    assert not result.citations and "did not confirm" in result.warnings[0]


@pytest.mark.asyncio
async def test_non_medical_date_question_gets_generic_unsupported_message() -> None:
    class NonMedicalFireworks(FakeFireworks):
        async def extract_medication(self, query):
            self.extraction_calls += 1
            return MedicationIntent(None, False, False)

    fireworks, fda = NonMedicalFireworks(), CapturingOpenFDA()
    result = await LookupService(fda, fireworks, Settings()).lookup("What is the weather today?")
    assert result.state == "unsupported_query"
    assert result.code == "UNSUPPORTED_QUERY"
    assert "date range" not in result.message
    assert fireworks.extraction_calls == 1 and fda.terms == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("query", "section"), [
    ("What is the dosage of metformin?", "dosage_and_administration"),
    ("What is metformin used for?", "indications_and_usage"),
    ("What are the inactive ingredients in metformin?", "inactive_ingredient"),
])
async def test_general_label_questions_are_ranked_and_cited(query, section) -> None:
    class GeneralLabelFDA(FakeOpenFDA):
        async def search(self, source, medication):
            if source == "labels":
                return FDAResult("label", [{"id": "SPL-GENERAL", "indications_and_usage": ["Used to treat type 2 diabetes."],
                    "dosage_and_administration": ["Take as directed by a healthcare professional."],
                    "inactive_ingredient": ["Lactose monohydrate."]}], "now", None, 1)
            return await super().search(source, medication)

    service = LookupService(GeneralLabelFDA(), AnswerFireworks(), Settings(_env_file=None, ranking_backend="local"))
    result = await service.lookup(query)
    assert result.state == "answered"
    assert [citation.section for citation in result.citations] == [section]


@pytest.mark.asyncio
async def test_label_only_selection_for_recall_and_label_query_is_marked_incomplete() -> None:
    class LabelOnly(NexusAuto):
        async def select_passages(self, query, medication_name, evidence):
            return [next(passage["marker"] for passage in evidence if passage["source_type"] == "label")]

    response = await LookupService(BothFDASources(), LabelOnly(), Settings(_env_file=None, fireworks_chat_model="auto"))\
        .lookup("Show FDA warnings and recall status for metformin")
    assert response.state == "partial"
    assert "recall status" in response.unanswered_topics
    assert response.records and {record.source_type for record in response.records} == {"recall", "label"}
    assert response.retrieved_record_count == 2
    assert response.citations[0].source_type == "label"


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["What are the boxed warnings for metformin?"])
async def test_local_ranking_refuses_to_select_irrelevant_passages(query) -> None:
    class NoSelection(NexusAuto):
        async def select_passages(self, query, medication_name, evidence):
            pytest.fail("Unsupported questions should not trigger passage selection")

    settings = Settings(_env_file=None, fireworks_chat_model="auto")
    response = await LookupService(BothFDASources(), NoSelection(), settings).lookup(query)
    assert response.state == "insufficient_confidence"
    assert response.records and not response.citations and response.answer_markdown is None


@pytest.mark.asyncio
async def test_unlisted_model_marker_returns_records_without_summary() -> None:
    class UnlistedMarker(NexusAuto):
        async def select_passages(self, query, medication_name, evidence):
            return ["[99]"]

    settings = Settings(_env_file=None, fireworks_chat_model="auto")
    response = await LookupService(BothFDASources(), UnlistedMarker(), settings).lookup("Show FDA labeling and recalls for metformin")
    assert response.state == "evidence_only" and response.code == "ANSWER_VALIDATION_FAILED"
    assert response.records and not response.citations and response.answer_markdown is None


@pytest.mark.asyncio
async def test_passage_selection_timeout_falls_back_to_retrieved_fda_records() -> None:
    class SlowSelection(NexusAuto):
        async def select_passages(self, query, medication_name, evidence):
            await asyncio.Event().wait()

    settings = Settings(_env_file=None, fireworks_chat_model="auto", passage_selection_timeout_seconds=0.01)
    response = await LookupService(BothFDASources(), SlowSelection(), settings).lookup("Show recalls for metformin")
    assert response.state == "evidence_only"
    assert response.code == "PASSAGE_SELECTION_TIMEOUT"
    assert "without a generated answer" in response.message
    assert {record.source_id for record in response.records} == {"R-1", "SPL-1"}
    assert not response.citations and response.answer_markdown is None


@pytest.mark.asyncio
async def test_extraction_timeout_has_a_distinct_recoverable_state() -> None:
    class SlowExtraction(FakeFireworks):
        async def extract_medication(self, query):
            await asyncio.Event().wait()

    fda = CapturingOpenFDA()
    response = await LookupService(fda, SlowExtraction(), Settings(_env_file=None, lookup_timeout_seconds=0.01)).lookup("Any recall for metformin?")
    assert response.state == "failed" and response.code == "MEDICATION_EXTRACTION_TIMEOUT"
    assert fda.terms == []


@pytest.mark.asyncio
async def test_overall_deadline_preserves_completed_fda_source_and_times_out_other_source() -> None:
    class OneSlowSource:
        async def search(self, source, medication):
            if source == "labels":
                await asyncio.Event().wait()
            return FDAResult("enforcement", [{"recall_number": "R-1", "reason_for_recall": "Contamination"}], "now", None, 1)

    response = await LookupService(OneSlowSource(), object(), Settings(_env_file=None, lookup_timeout_seconds=0.01))\
        .lookup_evidence("metformin")
    assert response.state == "partial"
    assert [record.source_id for record in response.records] == ["R-1"]
    assert response.sources.labels.status == "failed"
    assert response.sources.labels.error_code == "OPENFDA_LABELS_LOOKUP_TIMEOUT"


@pytest.mark.asyncio
async def test_lookup_semaphore_limits_concurrent_requests() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class HeldOpenFDA:
        async def search(self, source, medication):
            started.set()
            await release.wait()
            return FDAResult("enforcement" if source == "recalls" else "label", [], "now", None, 0)

    settings = Settings(_env_file=None, lookup_timeout_seconds=0.05, max_concurrent_lookups=1)
    service = LookupService(HeldOpenFDA(), object(), settings, asyncio.Semaphore(1))
    first = asyncio.create_task(service.lookup_evidence("metformin"))
    await started.wait()
    second = await service.lookup_evidence("valsartan")
    assert second.state == "failed" and second.code == "LOOKUP_CAPACITY_TIMEOUT"
    release.set()
    await first


def test_interaction_guard_allows_non_drug_and_general_objects() -> None:
    from app.core.constraints import asks_about_drug_pair

    for query in [
        "Does metformin interact with alcohol?",
        "Does metformin interact with food?",
        "Does metformin interact with other drugs?",
        "What does metformin interact with?",
        "Is there an interaction between metformin and alcohol?",
        "Is there an interaction between alcohol and metformin?",
    ]:
        assert not asks_about_drug_pair(query)
    assert asks_about_drug_pair("Does metformin interact with atenolol?")
    assert asks_about_drug_pair("Is there an interaction between metformin and atenolol?")


def test_specific_substance_passages_are_prioritized_for_ranking() -> None:
    from app.core.relevance import rank_local_passages

    chunks = [
        {"record_key": "a", "source_type": "label", "source_id": "SPL-1", "section": "warnings_and_cautions", "chunk_index": 0,
         "record_date": "20261210", "text": "Generic warnings about kidney function and contrast procedures."},
        {"record_key": "b", "source_type": "label", "source_id": "SPL-2", "section": "warnings_and_cautions", "chunk_index": 0,
         "record_date": "20250101", "text": "Excessive alcohol intake may increase the risk of lactic acidosis."},
    ]
    ranked = rank_local_passages("Does metformin interact with alcohol?", "metformin", chunks)
    assert "alcohol" in ranked[0]["chunk"]["text"].casefold()


@pytest.mark.asyncio
async def test_generic_interaction_passage_is_rejected_for_specific_alcohol_question() -> None:
    class GenericOnlyFDA(FakeOpenFDA):
        async def search(self, source, medication):
            if source == "labels":
                return FDAResult("label", [{"id": "SPL-INT",
                    "drug_interactions": ["Carbonic anhydrase inhibitors may increase the effect of metformin."]}], "now", None, 1)
            return await super().search(source, medication)

    class SelectGeneric(AnswerFireworks):
        async def select_passages(self, query, medication_name, evidence):
            return [passage["marker"] for passage in evidence if passage["section"] == "drug_interactions"]

    service = LookupService(GenericOnlyFDA(), SelectGeneric(), Settings(_env_file=None, ranking_backend="local"))
    result = await service.lookup("Does metformin interact with alcohol?")
    assert result.state == "insufficient_confidence"
    assert not result.citations
    assert "No selected FDA passage addressed the question" in result.message
