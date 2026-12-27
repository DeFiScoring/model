"""Typed failures of the inference gateway.

Each code has a class and says whether the same request may succeed later. A message never carries prompt text, model
output or a file path.
"""

from __future__ import annotations

from typing import Any

from ..core.errors import DsiError

_CLASSES: dict[str, tuple[str, ...]] = {
    "request": ("invalid_request", "unsupported_role", "context_exceeded", "capability_unsupported", "duplicate_attempt"),
    "policy": ("policy_denied", "model_not_approved", "no_qualified_route", "remote_denied"),
    "capacity": ("insufficient_memory", "overloaded", "budget_exceeded", "meter_unavailable"),
    "stopped": ("cancelled", "timeout", "halted"),
    "backend": ("backend_unavailable", "backend_error", "backend_identity_mismatch"),
    "output": ("malformed_output", "schema_mismatch", "truncated", "refused_by_model", "empty_output", "usage_missing", "output_limit_exceeded"),
}
_RETRYABLE = {"overloaded", "meter_unavailable", "timeout", "backend_unavailable", "backend_error"}
ERRORS: dict[str, dict[str, Any]] = {code: {"class": cls, "retryable": code in _RETRYABLE} for cls, codes in _CLASSES.items() for code in codes}

#: Exit-code kind for each class.
_KIND = {"request": "usage", "policy": "refused", "capacity": "refused", "stopped": "failed", "backend": "unavailable", "output": "failed"}


def _known(code: object) -> str:
    return code if isinstance(code, str) and code in ERRORS else "backend_error"


class InferenceError(DsiError):
    """The message is the code alone. detail holds a fixed text for the record."""

    def __init__(self, code: object, detail: str | None = None) -> None:
        c = _known(code)
        super().__init__(_KIND[ERRORS[c]["class"]], c)
        self.error_class: str = ERRORS[c]["class"]
        self.retryable: bool = ERRORS[c]["retryable"]
        if detail is not None:
            self.detail = detail


def failure(code: object, detail: str | None = None) -> dict[str, Any]:
    c = _known(code)
    return {"code": c, **ERRORS[c], **({} if detail is None else {"detail": detail})}


#: Runtime port code (INT-049 spelling) to ours.
FROM_RUNTIME = {
    "invalid-request": "invalid_request", "invalid-provider": "backend_unavailable", "provider-unknown": "backend_unavailable",
    "provider-ambiguous": "invalid_request", "remote-not-approved": "remote_denied", "model-not-approved": "model_not_approved",
    "model-unsupported": "backend_identity_mismatch", "capability-unsupported": "capability_unsupported", "context-exceeded": "context_exceeded",
    "capabilities-invalid": "backend_error", "cancelled": "cancelled", "timeout": "timeout", "provider-unavailable": "backend_unavailable",
    "provider-error": "backend_error", "malformed-output": "malformed_output",
}
_SAME = ("cancelled", "timeout", "halted", "overloaded", "output_limit_exceeded")
_REFUSALS = {
    "invalid_task": "invalid_request", "prompt_too_large": "context_exceeded", "duplicate_task_id": "duplicate_attempt",
    "context_too_large": "context_exceeded", "insufficient_memory": "insufficient_memory", "hardware_unknown": "insufficient_memory",
}


def from_scheduler(result: dict[str, Any]) -> str:
    """Scheduler port result (INT-053 spelling) to ours."""
    outcome, code = result.get("outcome"), result.get("code")
    if outcome in _SAME:
        return outcome
    if outcome == "runtime_error":
        return "malformed_output" if code == "malformed_runtime_output" else "backend_error"
    return _REFUSALS.get(code, "no_qualified_route")
