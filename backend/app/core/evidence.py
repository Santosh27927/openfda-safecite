import hashlib
import json
import re
from typing import Any, Optional, Tuple

from app.api.schemas import EvidenceRecord
from app.integrations.openfda import FDAResult

LABEL_SECTIONS = (
    "boxed_warning", "warnings", "warnings_and_cautions", "contraindications",
    "drug_interactions", "do_not_use", "ask_doctor", "ask_doctor_or_pharmacist",
    "stop_use", "when_using", "pregnancy", "pregnancy_or_breast_feeding", "adverse_reactions",
    "user_safety_warnings", "other_safety_information", "indications_and_usage",
    "dosage_and_administration", "dosage_forms_and_strengths", "active_ingredient",
    "inactive_ingredient", "purpose",
)


def _text(value: Any) -> str:
    if isinstance(value, list):
        return "\n".join(_text(item) for item in value if item is not None)
    if isinstance(value, dict):
        return " ".join(_text(item) for item in value.values())
    return str(value) if value is not None else ""


def _canonical(raw: dict[str, Any]) -> str:
    return json.dumps(raw, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def normalize_records(recall_result: Optional[FDAResult], label_result: Optional[FDAResult],
                      medication_term: Optional[str] = None, *, include_chunks: bool = True,
                      include_raw: bool = True) -> Tuple[list[EvidenceRecord], list[dict[str, Any]], list[str]]:
    candidates: list[tuple[str, str, FDAResult, dict[str, Any], dict[str, Any]]] = []
    warnings: list[str] = []
    medication_match = re.compile(r"(?<!\w)" + re.escape(medication_term.casefold()) + r"(?!\w)") if medication_term else None
    for source_type, result, id_field in (("recall", recall_result, "recall_number"), ("label", label_result, "id")):
        if not result:
            continue
        for raw in result.records:
            source_id = raw.get(id_field)
            if not isinstance(source_id, str) or not source_id.strip():
                warnings.append(f"A {source_type} record was excluded because its FDA citation id was missing.")
                continue
            source_id = source_id.strip()
            openfda = raw.get("openfda") if isinstance(raw.get("openfda"), dict) else {}
            display = {key: value for key, value in raw.items() if key in (
                "product_description", "reason_for_recall", "classification", "status", "recalling_firm",
                "recall_initiation_date", "report_date", "effective_time", "set_id", *LABEL_SECTIONS)}
            display["brand_name"] = openfda.get("brand_name", [])
            display["generic_name"] = openfda.get("generic_name", [])
            display["product_ndc"] = openfda.get("product_ndc", [])
            if medication_match:
                match_basis = []
                if any(medication_match.search(_text(openfda.get(field)).casefold()) for field in ("generic_name", "brand_name")):
                    match_basis.append("product_identifier")
                if source_type == "recall" and medication_match.search(_text(raw.get("product_description")).casefold()):
                    match_basis.append("product_description")
                display["match_basis"] = match_basis or ["unclassified_openfda_match"]
            candidates.append((source_type, source_id, result, raw, display))
    by_identity: dict[tuple[str, str], list[tuple[str, str, FDAResult, dict[str, Any], dict[str, Any]]]] = {}
    for entry in candidates:
        by_identity.setdefault((entry[0], entry[1]), []).append(entry)
    records: list[EvidenceRecord] = []
    chunks: list[dict[str, Any]] = []
    def record_order(item: tuple[tuple[str, str], list[tuple[str, str, FDAResult, dict[str, Any], dict[str, Any]]]]):
        (source_type, source_id), group = item
        date_field = "recall_initiation_date" if source_type == "recall" else "effective_time"
        raw_date = group[0][3].get(date_field)
        return source_type, str(raw_date) if isinstance(raw_date, str) else "", source_id

    for (source_type, source_id), group in sorted(by_identity.items(), key=record_order, reverse=True):
        unique = {_canonical(item[3]) for item in group}
        if len(unique) > 1:
            warnings.append(f"Conflicting FDA records share {source_type} id {source_id}; excluded from citations.")
            continue
        _, _, result, raw, display = group[0]
        digest = hashlib.sha256(_canonical(raw).encode()).hexdigest()[:16]
        record_key = f"{source_type}-{digest}"
        endpoint = "drug/enforcement" if source_type == "recall" else "drug/label"
        record = EvidenceRecord(record_key=record_key, source_type=source_type, source_id=source_id,
            endpoint=endpoint, fetched_at=result.fetched_at, source_last_updated=result.last_updated,
            display=display, raw=raw if include_raw else {})
        records.append(record)
        if not include_chunks:
            continue
        if source_type == "recall" and medication_match and "product_identifier" not in display["match_basis"]:
            warnings.append(f"Recall {source_id} is available to inspect. The FDA product identifiers did not confirm a match for this medication.")
            continue
        fields = ["product_description", "reason_for_recall", "classification", "status", "recalling_firm"] if source_type == "recall" else list(LABEL_SECTIONS)
        raw_date = raw.get("recall_initiation_date" if source_type == "recall" else "effective_time")
        record_date = raw_date if isinstance(raw_date, str) else ""
        for section in fields:
            text = _text(raw.get(section)).strip()
            if not text:
                continue
            # Keep prompts bounded while preserving paragraph boundaries where possible.
            parts = re.split(r"\n+|(?<=[.!?])\s+", text)
            current = ""
            chunks_for_section = []
            for part in parts:
                if len(part) > 1800:
                    if current:
                        chunks_for_section.append(current)
                        current = ""
                    offset = 0
                    while offset < len(part):
                        chunks_for_section.append(part[offset:offset + 1800])
                        offset += 1680
                    continue
                if len(current) + len(part) + 1 > 1800 and current:
                    chunks_for_section.append(current)
                    carry = (current[-120:] + " " + part).strip()
                    current = carry if len(carry) <= 1800 else part
                else:
                    current = (current + " " + part).strip()
            if current:
                chunks_for_section.append(current)
            for index, content in enumerate(chunks_for_section):
                if content.strip():
                    chunk_id = hashlib.sha256(f"{record_key}:{section}:{index}:{content}".encode()).hexdigest()[:20]
                    chunks.append({"record_key": record_key, "source_type": source_type, "source_id": source_id,
                                   "section": section, "chunk_index": index, "chunk_id": chunk_id,
                                   "record_date": record_date, "match_basis": display.get("match_basis", []),
                                   "text": content.strip()})
    return records, chunks, warnings
