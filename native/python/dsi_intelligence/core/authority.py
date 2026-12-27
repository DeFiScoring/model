"""The border to the Rust authority. Python proposes, and Rust decides who approved what.

No Python module checks a signature of an approval, marks one as used, or writes the authority store. A service that needs
an approval takes `authenticate`. approvals/ connects it to the Rust program. Where no authority is connected, the default below
refuses, so nothing can be admitted by accident.
"""

from __future__ import annotations

from typing import Any, NoReturn, Protocol

from .errors import fail


class Authority(Protocol):
    def authenticate(self, envelope: Any, context: dict[str, Any]) -> dict[str, Any]:
        """Returns the decision of a signed approval for this {purpose, subject, at}, or raises DsiError."""
        ...


class UnavailableAuthority:
    """Every question is refused. status() says why, for the command line."""

    def authenticate(self, envelope: Any, context: dict[str, Any]) -> NoReturn:
        fail("unavailable", "authority_unavailable", "the Rust authority is not connected, so no approval can be checked")

    @staticmethod
    def status() -> dict[str, str]:
        return {"authority": "unavailable", "reason": "no authority store is configured for this command"}
