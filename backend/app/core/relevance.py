import re
from typing import Any

from app.core.topics import contains_required_term, requested_topics, required_substance_terms

WORDS = re.compile(r"[^\W_]+")
COMMON_WORDS = set("about any are does fda for have is me of on or please record records show tell the there what which with".split())
MAX_PASSAGES = 5

PERSONAL_MEDICAL_DECISION = re.compile(
    r"\bis it safe\b|\bhow much should i take\b"
    r"|\b(?:can|should|may|could|would)\s+(?:i|we|my \w+)\s+"
    r"(?:(?:still|continue to|continue|safely|keep|be)\s+)*"
    r"(?:take|taking|start|stop|change|use|using|mix|skip|increase|decrease)\b"
    r"|\bhow many\s+(?:tablets?|pills?|doses?)\s+(?:should|can|may|do)\s+i\b"
    r"|\b(?:double|increase|decrease|skip)\s+(?:my\s+)?(?:dose|medication)\b"
)
OUTSIDE_SCOPE = re.compile(r"\b(?:price|pricing|cost|in stock|where (?:can i|to) buy)\b", re.I)
RECALL_QUANTITY = re.compile(r"\bhow many\s+(?:tablets?|pills?|units?|packages?)\b.{0,100}\b(?:affected|recalled|recovered|in the recall)\b", re.I)


def is_outside_scope_question(query: str) -> bool:
    return bool(OUTSIDE_SCOPE.search(query) or PERSONAL_MEDICAL_DECISION.search(query.casefold()))


def is_personal_medical_decision(query: str) -> bool:
    return bool(PERSONAL_MEDICAL_DECISION.search(query.casefold()))


def asks_unsupported_recall_quantity(query: str) -> bool:
    return bool(RECALL_QUANTITY.search(query))


def rank_local_passages(query: str, medication: str, chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Choose topic-mapped candidates round-robin before enforcing the shared passage cap."""
    if is_outside_scope_question(query):
        return []
    topics = requested_topics(query)
    if not topics:
        return []

    terms = set(WORDS.findall(query.casefold())) - set(WORDS.findall(medication.casefold())) - COMMON_WORDS
    required_terms = required_substance_terms(query)
    groups: list[list[dict[str, Any]]] = []
    for topic in topics:
        priorities = {section: len(topic.sections) - index for index, section in enumerate(topic.sections)}
        candidates = [chunk for chunk in chunks if chunk["source_type"] == topic.source_type and chunk["section"] in priorities]
        candidates.sort(key=lambda chunk: (
            contains_required_term(chunk["text"], required_terms) if required_terms else False,
            "product_identifier" in chunk.get("match_basis", []),
            priorities[chunk["section"]],
            len(terms.intersection(WORDS.findall(chunk["text"].casefold()))),
            chunk.get("record_date", ""),
            chunk.get("source_id", ""),
        ), reverse=True)
        groups.append(candidates)

    ranked: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    max_depth = max((len(group) for group in groups), default=0)
    for depth in range(max_depth):
        for group in groups:
            if depth >= len(group):
                continue
            chunk = group[depth]
            identity = (chunk["record_key"], chunk["section"], chunk["chunk_index"])
            if identity in seen:
                continue
            seen.add(identity)
            ranked.append({"chunk": chunk, "score": 1 / (len(ranked) + 1)})
            if len(ranked) >= MAX_PASSAGES:
                return ranked
    return ranked
