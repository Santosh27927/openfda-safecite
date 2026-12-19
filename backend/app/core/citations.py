import string
from typing import Any

from app.core.topics import contains_required_term

MARKDOWN_ESCAPES = str.maketrans({char: "\\" + char for char in string.punctuation})


def eligible_ranked(ranked: list[dict[str, Any]], threshold: float) -> list[dict[str, Any]]:
    return [item for item in ranked if item["score"] >= threshold]


def build_citations(ranked: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered = sorted(ranked, key=lambda x: (-x["score"], x["chunk"]["source_type"], x["chunk"]["source_id"], x["chunk"]["section"], x["chunk"]["chunk_index"]))
    citations, evidence = [], []
    for index, item in enumerate(ordered, 1):
        chunk = item["chunk"]
        marker = f"[{index}]"
        citations.append({"marker": marker, "source_type": chunk["source_type"], "source_id": chunk["source_id"], "record_key": chunk["record_key"], "section": chunk["section"], "score": item["score"]})
        evidence.append({"marker": marker, "source_type": chunk["source_type"], "source_id": chunk["source_id"],
                         "section": chunk["section"], "match_basis": chunk.get("match_basis", []), "text": chunk["text"]})
    return citations, evidence


def render_selected_evidence(markers: list[str], citations: list[dict[str, Any]],
                             evidence: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    by_marker = {citation["marker"]: (citation, passage) for citation, passage in zip(citations, evidence)}
    if len(markers) > 3 or len(set(markers)) != len(markers) or any(marker not in by_marker for marker in markers):
        raise ValueError("Invalid selection of FDA passages")

    excerpts, selected = [], []
    for index, marker in enumerate(markers, 1):
        citation, passage = by_marker[marker]
        final_marker = f"[{index}]"
        quote = passage["text"]
        selected.append({**citation, "marker": final_marker, "excerpt": quote})
        excerpts.append(f"> {' '.join(quote.split()).translate(MARKDOWN_ESCAPES)} {final_marker}")
    return "\n\n".join(excerpts), selected


def filter_selected_evidence(selected: list[dict[str, Any]], required_terms: tuple[str, ...]) -> tuple[str, list[dict[str, Any]]]:
    if not required_terms:
        return "", list(selected)
    matching = [item for item in selected if contains_required_term(item["excerpt"], required_terms)]
    excerpts, output = [], []
    for index, item in enumerate(matching, 1):
        final_marker = f"[{index}]"
        quote = item["excerpt"]
        output.append({**item, "marker": final_marker})
        excerpts.append(f"> {' '.join(quote.split()).translate(MARKDOWN_ESCAPES)} {final_marker}")
    return "\n\n".join(excerpts), output
