import pytest

from app.core.citations import build_citations, eligible_ranked, render_selected_evidence


def test_confidence_boundary_and_citation_validation() -> None:
    chunk = {"record_key": "recall-1", "source_type": "recall", "source_id": "R1", "section": "reason", "chunk_index": 0, "chunk_id": "c1", "text": "Recall due to contamination."}
    eligible = eligible_ranked([{"chunk": chunk, "score": 0.35}], 0.35)
    citations, evidence = build_citations(eligible)
    assert citations[0]["marker"] == "[1]"
    assert evidence[0]["marker"] == "[1]"
    answer, selected = render_selected_evidence(["[1]"], citations, evidence)
    assert answer.endswith("[1]")
    assert selected[0]["excerpt"] == chunk["text"]
    with pytest.raises(ValueError, match="Invalid selection"):
        render_selected_evidence(["[2]"], citations, evidence)
    with pytest.raises(ValueError, match="Invalid selection"):
        render_selected_evidence(["[1]", "[1]"], citations, evidence)
