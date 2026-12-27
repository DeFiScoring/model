"""The border to the Rust authority. Python proposes, and Rust decides who approved what.

No Python module checks a signature of an approval, marks one as used, or writes the authority store. A service that needs
an approval takes `authenticate`. Rust publishes its process protocol with issue #114. Until then the default below refuses,
so nothing can be admitted by accident. Tests pass their own stand-in, and that proves the caller, not the authority.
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
        return {"authority": "unavailable", "reason": "the process protocol of issue 114 is not published"}
