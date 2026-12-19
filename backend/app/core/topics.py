import re
from dataclasses import dataclass

from app.core.evidence import LABEL_SECTIONS


@dataclass(frozen=True)
class Topic:
    key: str
    label: str
    source_type: str
    sections: tuple[str, ...]
    coverage_sections: tuple[str, ...] = ()


_RECALL = re.compile(r"\brecall(?:s|ed|ing)?\b", re.I)
_REASON = re.compile(r"\b(?:reasons?|why|causes?|because|contaminat\w*)\b", re.I)
_CLASSIFICATION = re.compile(r"\bclass(?:ification)?\s*(?:i{1,3}|[1-3])\b|\bclassification\b", re.I)
_STATUS = re.compile(r"\b(?:status|active|ongoing|terminated|completed|still recalled)\b", re.I)
_BOXED = re.compile(r"\b(?:boxed|black[- ]box) warnings?\b", re.I)
_CONTRA = re.compile(r"\bcontraindications?\b|\bdo not use\b", re.I)
_INTERACTION = re.compile(r"\binteractions?\b|\binteract(?:s|ing)?\b", re.I)
_ALCOHOL = re.compile(r"\balcohol\b", re.I)
_FOOD_OR_DRINK = re.compile(r"\b(?:foods?|grapefruit(?:\s+juice)?|dairy|milk|caffeine|water)\b", re.I)
_PREGNANCY = re.compile(r"\b(?:pregnan\w*|breast[- ]?feed\w*|nurs\w*)\b", re.I)
_PREGNANCY_WARNING = re.compile(
    r"\b(?:pregnancy|breastfeeding|nursing)\s+(?:warnings?|precautions?)\b"
    r"|\b(?:warnings?|precautions?)\s+(?:about|during|for|in)\s+(?:pregnancy|breastfeeding|nursing)\b", re.I
)
_WARNINGS = re.compile(r"\bwarnings?\b|\bprecautions?\b", re.I)
_SIDE_EFFECTS = re.compile(r"\bside effects?\b|\badverse reactions?\b", re.I)
_DOSAGE = re.compile(
    r"\b(?:dosage|dosing)\b"
    r"|\b(?:what|which)\s+(?:is\s+|are\s+)?(?:the\s+)?(?:recommended\s+|usual\s+|typical\s+|maximum\s+|standard\s+|fda\s+|label\s+)?dose\b"
    r"|\b(?:recommended|usual|typical|maximum|standard|fda|label)\s+(?:daily\s+)?dose\b"
    r"|\bhow\s+(?:is|should|to|do you|can)\b[^?;.]{0,60}\b(?:take|taken|use|used|administer(?:ed)?)\b",
    re.I,
)
_INDICATIONS = re.compile(
    r"\bindicat(?:ion|ions|ed)\b|\bused\s+(?:for|to\s+treat)\b|\btreats?\b"
    r"|\bwhat\s+(?:is|are)\s+[^?;.]{1,60}\bfor\s*[?.!]?\s*$",
    re.I,
)
_INGREDIENTS = re.compile(r"\bingredients?\b", re.I)
_GENERAL_LABEL = re.compile(r"\b(?:labels?|labeling|labelling|drug facts)\b", re.I)


def requested_topics(query: str) -> list[Topic]:
    topics: list[Topic] = []
    if _RECALL.search(query):
        asks_reason = _REASON.search(query)
        asks_classification = _CLASSIFICATION.search(query)
        if _STATUS.search(query) or not (asks_reason or asks_classification):
            topics.append(Topic("recall_status", "recall status", "recall", ("status", "reason_for_recall", "classification"), ("status",)))
        if asks_reason:
            topics.append(Topic("recall_reason", "recall reason", "recall", ("reason_for_recall",)))
        if asks_classification:
            topics.append(Topic("recall_classification", "recall classification", "recall", ("classification",)))

    if _BOXED.search(query):
        topics.append(Topic("boxed_warning", "boxed warning", "label", ("boxed_warning",)))
    if _CONTRA.search(query):
        topics.append(Topic("contraindications", "contraindications", "label", ("contraindications", "do_not_use")))
    if _INTERACTION.search(query):
        if _ALCOHOL.search(query):
            interaction_sections = ("warnings_and_cautions", "warnings", "drug_interactions", "ask_doctor_or_pharmacist")
        elif _FOOD_OR_DRINK.search(query):
            interaction_sections = ("dosage_and_administration", "drug_interactions", "warnings_and_cautions", "warnings", "ask_doctor_or_pharmacist")
        else:
            interaction_sections = ("drug_interactions", "ask_doctor_or_pharmacist")
        topics.append(Topic("drug_interactions", "drug interactions", "label", interaction_sections))
    if _PREGNANCY.search(query):
        topics.append(Topic("pregnancy", "pregnancy and breastfeeding", "label", ("pregnancy", "pregnancy_or_breast_feeding")))
    if _SIDE_EFFECTS.search(query):
        topics.append(Topic("adverse_reactions", "side effects", "label", ("adverse_reactions",)))
    if _INDICATIONS.search(query):
        topics.append(Topic("indications", "uses and indications", "label", ("indications_and_usage", "purpose")))
    if _DOSAGE.search(query):
        topics.append(Topic("dosage", "dosage and administration", "label", ("dosage_and_administration", "dosage_forms_and_strengths")))
    if _INGREDIENTS.search(query):
        topics.append(Topic("ingredients", "ingredients", "label", ("active_ingredient", "inactive_ingredient")))
    if _WARNINGS.search(_PREGNANCY_WARNING.sub("", _BOXED.sub("", query))):
        topics.append(Topic("warnings", "warnings and precautions", "label", ("warnings", "warnings_and_cautions", "user_safety_warnings", "other_safety_information")))
    if _GENERAL_LABEL.search(query) and not any(topic.source_type == "label" for topic in topics):
        topics.append(Topic("labeling", "drug labeling", "label", LABEL_SECTIONS))
    return topics


def unanswered_topics(query: str, selected_citations: list[dict]) -> list[str]:
    covered_sections = {citation.get("section") for citation in selected_citations}
    return [topic.label for topic in requested_topics(query)
            if not covered_sections.intersection(topic.coverage_sections or topic.sections)]


def required_substance_terms(query: str) -> tuple[str, ...]:
    if not _INTERACTION.search(query):
        return ()
    groups = (
        (_ALCOHOL, ("alcohol", "alcoholic")),
        (re.compile(r"\bfoods?\b", re.I), ("food", "foods", "meal", "meals", "eat", "eating", "diet", "fed", "fasting", "empty stomach")),
        (re.compile(r"\bgrapefruit\b", re.I), ("grapefruit",)),
        (re.compile(r"\bdairy\b", re.I), ("dairy", "milk")),
        (re.compile(r"\bmilk\b", re.I), ("milk", "dairy")),
        (re.compile(r"\bcaffeine\b", re.I), ("caffeine",)),
        (re.compile(r"\bwater\b", re.I), ("water", "fluid")),
    )
    terms = [term for pattern, synonyms in groups if pattern.search(query) for term in synonyms]
    return tuple(dict.fromkeys(terms))


def contains_required_term(text: str, terms: tuple[str, ...]) -> bool:
    folded = text.casefold()
    return any(re.search(r"(?<!\w)" + re.escape(term.casefold()) + r"(?!\w)", folded) for term in terms)
