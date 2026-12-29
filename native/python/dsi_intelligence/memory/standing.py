"""Private references to finished authority operations. No envelope, token or reviewer proof is retained."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..core.canonical import digest
from ..core.errors import DsiError
from ..core.kit import is_int

Standing = Callable[[dict[str, Any]], str | None]
_WITHDRAWN = {"decision_revoked", "reviewer_withdrawn", "key_withdrawn"}


def decision_status(
    reference: Any, standing: Standing | None, *, operation: str, audience: str, subject: Any, cache: dict[str, str],
) -> str:
    """Check once per read, and only for the operation that refers to the exact subject stored with the effect."""
    if not isinstance(reference, dict) or not is_int(reference.get("attempt"), 1) or standing is None:
        return "decision_unknown"
    request = reference.get("request")
    expected = digest(subject)
    if not isinstance(request, dict) or (request.get("operation"), request.get("audience")) != (operation, audience):
        return "decision_unknown"
    if request.get("input_digest") != expected or request.get("subject") != {"kind": "evidence", "digest": expected}:
        return "decision_unknown"
    key = digest(reference)
    if key not in cache:
        try:
            why = standing(reference)
        except (DsiError, OSError):
            why = "authority_unavailable"
        withdrawn = isinstance(why, str) and why in _WITHDRAWN
        cache[key] = "current" if why is None else "decision_withdrawn" if withdrawn else "decision_unknown"
    return cache[key]
