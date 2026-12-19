import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Optional

_PROCESS_SECRET = secrets.token_bytes(32)


def _secret(configured: Optional[str]) -> bytes:
    return configured.encode("utf-8") if configured else _PROCESS_SECRET


def issue_selection_token(query: str, candidates: list[str], configured_secret: Optional[str], ttl_seconds: int) -> str:
    payload = {
        "query_hash": hashlib.sha256(query.encode("utf-8")).hexdigest(),
        "candidates": candidates,
        "expires_at": int(time.time()) + ttl_seconds,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()).rstrip(b"=").decode()
    signature = hmac.new(_secret(configured_secret), encoded.encode("ascii"), hashlib.sha256).digest()
    signed = base64.urlsafe_b64encode(signature).rstrip(b"=").decode()
    return f"{encoded}.{signed}"


def verify_selection_token(token: str, query: str, selected_medication: str,
                           configured_secret: Optional[str]) -> bool:
    try:
        encoded, provided_signature = token.split(".", 1)
        expected_signature = base64.urlsafe_b64encode(
            hmac.new(_secret(configured_secret), encoded.encode("ascii"), hashlib.sha256).digest()
        ).rstrip(b"=").decode()
        if not hmac.compare_digest(provided_signature, expected_signature):
            return False
        payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        candidates = payload.get("candidates")
        return (
            isinstance(payload, dict)
            and isinstance(candidates, list)
            and type(payload.get("expires_at")) is int
            and payload["expires_at"] > int(time.time())
            and payload.get("query_hash") == hashlib.sha256(query.encode("utf-8")).hexdigest()
            and any(isinstance(candidate, str) and candidate.casefold() == selected_medication.casefold()
                    for candidate in candidates)
        )
    except (ValueError, TypeError, AttributeError, json.JSONDecodeError):
        return False
