from app.core.evidence import normalize_records
from app.integrations.openfda import FDAResult


def test_normalizes_citation_eligible_recall_and_excludes_missing_id() -> None:
    result = FDAResult("enforcement", [{"recall_number": "R-1", "reason_for_recall": "Contamination"}, {"reason_for_recall": "No ID"}], "now", None, 2)
    records, chunks, warnings = normalize_records(result, None)
    assert records[0].source_id == "R-1"
    assert chunks[0]["source_id"] == "R-1"
    assert warnings and "citation id was missing" in warnings[0]


def test_conflicting_identical_source_ids_are_excluded() -> None:
    result = FDAResult("enforcement", [{"recall_number": "R-1", "reason_for_recall": "A"}, {"recall_number": "R-1", "reason_for_recall": "B"}], "now", None, 2)
    records, chunks, warnings = normalize_records(result, None)
    assert records == [] and chunks == [] and warnings


def test_long_label_text_is_split_into_bounded_chunks() -> None:
    result = FDAResult("label", [{"id": "SPL-1", "boxed_warning": "x" * 5000}], "now", None, 1)
    _, chunks, _ = normalize_records(None, result)
    assert len(chunks) > 1
    assert all(len(chunk["text"]) <= 1800 for chunk in chunks)


def test_otc_warning_sections_are_displayed_and_rankable() -> None:
    result = FDAResult("label", [{"id": "SPL-OTC", "warnings": ["Stop use if rash occurs."],
        "do_not_use": ["Do not use with other products containing acetaminophen."],
        "ask_doctor": ["Ask a doctor before use if you have liver disease."]}], "now", None, 1)
    records, chunks, _ = normalize_records(None, result)
    assert records[0].display["warnings"] == ["Stop use if rash occurs."]
    assert {chunk["section"] for chunk in chunks} == {"warnings", "do_not_use", "ask_doctor"}


def test_recall_match_basis_distinguishes_identifier_from_description() -> None:
    result = FDAResult("enforcement", [
        {"recall_number": "R-1", "product_description": "Aspirin tablets", "openfda": {"generic_name": ["acetylsalicylic acid"]}},
        {"recall_number": "R-2", "product_description": "Aspirin tablets", "openfda": {"generic_name": ["aspirin"]}},
    ], "now", None, 2)
    records, _, _ = normalize_records(result, None, "aspirin")
    basis = {record.source_id: record.display["match_basis"] for record in records}
    assert basis["R-1"] == ["product_description"]
    assert basis["R-2"] == ["product_identifier", "product_description"]


def test_recall_report_date_and_label_set_id_are_displayed() -> None:
    recalls = FDAResult("enforcement", [{"recall_number": "R-REPORT", "report_date": "20261201",
        "status": "Terminated", "reason_for_recall": "Packaging issue"}], "now", None, 1)
    labels = FDAResult("label", [{"id": "SPL-ID", "set_id": "SPL-SET", "effective_time": "20261201",
        "brand_name": ["Example Brand"], "warnings": ["Read the label."]}], "now", None, 1)
    records, _, _ = normalize_records(recalls, labels)
    by_id = {record.source_id: record.display for record in records}
    assert by_id["R-REPORT"]["report_date"] == "20261201"
    assert by_id["R-REPORT"]["status"] == "Terminated"
    assert by_id["SPL-ID"]["set_id"] == "SPL-SET"


def test_active_and_terminated_recalls_remain_distinct_records() -> None:
    result = FDAResult("enforcement", [
        {"recall_number": "R-ACTIVE", "status": "Ongoing", "reason_for_recall": "Contamination"},
        {"recall_number": "R-CLOSED", "status": "Terminated", "reason_for_recall": "Labeling issue"},
    ], "now", None, 2)
    records, _, _ = normalize_records(result, None)
    assert {record.source_id for record in records} == {"R-ACTIVE", "R-CLOSED"}
    assert {record.display["status"] for record in records} == {"Ongoing", "Terminated"}


def test_records_remain_newest_first_within_each_fda_source() -> None:
    recalls = FDAResult("enforcement", [
        {"recall_number": "R-OLD", "recall_initiation_date": "20230101"},
        {"recall_number": "R-NEW", "recall_initiation_date": "20261201"},
    ], "now", None, 2)
    labels = FDAResult("label", [
        {"id": "L-OLD", "effective_time": "20230101"},
        {"id": "L-NEW", "effective_time": "20261201"},
    ], "now", None, 2)
    records, _, _ = normalize_records(recalls, labels)
    recalls_by_date = [record.source_id for record in records if record.source_type == "recall"]
    labels_by_date = [record.source_id for record in records if record.source_type == "label"]
    assert recalls_by_date == ["R-NEW", "R-OLD"]
    assert labels_by_date == ["L-NEW", "L-OLD"]
