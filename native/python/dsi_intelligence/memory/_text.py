"""Two small text rules. covers() is also a rule of the planner, which is not part of this runtime."""

from __future__ import annotations


def covers(scope: str, path: str) -> bool:
    """Whether a named path covers another one. A name without a final slash can be a file or a directory."""
    return scope == path or path.startswith(scope if scope.endswith("/") else f"{scope}/") or f"{path}/" == scope


def head16(s: str, units: int) -> str:
    """The first UTF-16 code units of a text. Digests were made over text cut this way, also through a character."""
    if len(s) * 2 <= units:
        return s
    return s.encode("utf-16-le", "surrogatepass")[: units * 2].decode("utf-16-le", "surrogatepass")
