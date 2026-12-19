import re
from typing import Optional

_RECALL_NUMBER = re.compile(r"\b[A-Z]{1,3}-\d{2,6}-(?:19|20|21)\d{2}\b", re.I)
_TIME_QUANTITY = (
    r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|several|"
    r"(?:a\s+)?few|(?:a\s+)?couple(?:\s+of)?|a|an)"
)
_MONTHS = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_DATE = re.compile(
    r"(?<![\w-])(?:19|20|21)\d{2}(?!\w)"  # Year or ISO date.
    r"|\b\d{1,2}/\d{1,2}/\d{2,4}\b"
    r"|\b(?:today|yesterday|recent(?:ly)?)\b"
    r"|\b(?:this|last|past|previous|next)\s+(?:" + _TIME_QUANTITY + r"\s+)?"
    r"(?:days?|weeks?|months?|quarters?|years?)\b"
    r"|\b(?:" + _TIME_QUANTITY + r"\s+)?(?:days?|weeks?|months?|quarters?|years?)\s+(?:ago|back)\b"
    r"|\b(?:in|from|since|before|after|during|between|on|as of)\s+" + _MONTHS + r"\b"
    r"|\blast\s+" + _MONTHS + r"\b",
    re.I,
)
_MEDICATION_CONTEXT = re.compile(
    r"\b(?:recall\w*|label\w*|drugs?|medicines?|medications?|fda|tablets?|capsules?|"
    r"dosage|dose|warnings?|precautions?|side effects?|prescriptions?|prescribed)\b",
    re.I,
)
_LOT_REFERENCE = re.compile(
    r"\b(?:lot|batch)\b\s*(?:(?:number|no\.?|id)\s*)?[:#=]?\s*"
    r"(?!(?:of|is|was|were|has|have|the|a|an|and|or|for|in|to|recall\w*|affected|numbers?)\b)"
    r"[A-Z0-9][A-Z0-9_./-]*\b",
    re.I,
)
_STRENGTH = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:mg|mcg|[µμ]g|g|iu|units?)\b|\b\d+(?:[.,]\d+)?\s*%", re.I)
_NDC = re.compile(r"\bndc\s*[:#]?\s*\d", re.I)
_CURRENT_RECALL = re.compile(r"\b(?:currently|latest|newest)\b", re.I)
_NON_DRUG_INTERACTANT = r"(?:alcohol|foods?|grapefruit(?:\s+juice)?|dairy|milk|caffeine|water|exercise|sunlight|nicotine|other|many|certain|some)"
_WORD = r"[A-Za-z0-9][A-Za-z0-9-]*"
_INTERACTION_PAIR = re.compile(
    r"\binteract(?:ions?|s|ed|ing)?\s+with\s+(?!" + _NON_DRUG_INTERACTANT + r"\b)" + _WORD + r"\b"
    r"|\binteract(?:ions?|s|ed|ing)?\s+between\s+(?!(?:" + _WORD + r"\s+){1,5}and\s+" + _NON_DRUG_INTERACTANT
    + r"\b|" + _NON_DRUG_INTERACTANT + r"\b[^?;.]{0,40}\band\b)" + _WORD + r"\b"
    r"|\binteractions?\s+(?:of|for|involving)\s+[^?;.]{1,80}\band\b(?!\s+(?:recalls?|label(?:s|ing)?|warnings?)\b)"
    r"|\b(?:do|does|can|could)\s+[^?;.]{1,80}\band\b[^?;.]{1,60}\binteract\b",
    re.I,
)


def asks_about_drug_pair(query: str) -> bool:
    return bool(_INTERACTION_PAIR.search(query))


def unsupported_record_constraint(query: str) -> Optional[str]:
    if _RECALL_NUMBER.search(query):
        return "recall number"
    if _LOT_REFERENCE.search(query):
        return "lot or batch"
    if _STRENGTH.search(query) or _NDC.search(query):
        return "product strength or package"
    if _MEDICATION_CONTEXT.search(query) and (_DATE.search(query) or _CURRENT_RECALL.search(query)):
        return "date range or recency"
    return None
