"""A stable name for a failure. Equal fingerprints mean equal symptoms and not equal causes."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from ..core.canonical import digest
from ..core.errors import fail, refuse
from ..core.jsre import js
from ..core.kit import normalize_text, secret_kind, trim
from ._text import head16

_COLOUR = js(r"\u001b?\[[0-9;]*m")
_TIME = js(r"\b\d{4}-\d{2}-\d{2}T[\d:.]+Z?\b")
# These two ignore case in ASCII only, so no other letter can pass for a hexadecimal digit.
_HEX = re.compile(r"\b0x[0-9a-f]+\b", re.ASCII | re.IGNORECASE)
_HASH = re.compile(r"\b[0-9a-f]{16,}\b", re.ASCII | re.IGNORECASE)
_PATH = js(r"(?:file:\/\/)?(?:[A-Za-z]:)?(?:[\\/][\w.@+-]+)+")
_LINE = js(r":\d+(?::\d+)?\b")
_NUMBER = js(r"\b\d+(?:\.\d+)?")
_SPACES = js(r"\s+")
_SEPARATOR = re.compile(r"[\\/]")


def _file_name(path: str) -> str:
    return _SEPARATOR.split(path)[-1]


def normalize_message(text: str) -> str:
    """Removes what differs between two runs of one failure: paths, times, addresses, hashes, numbers and durations."""
    s = head16(normalize_text(text).split("\n")[0], 2000)
    s = _COLOUR.sub("", s)
    s = _TIME.sub("<time>", s)
    s = _HEX.sub("<hex>", s)
    s = _HASH.sub("<hash>", s)
    s = _PATH.sub(lambda m: f"<path>/{_file_name(m[0])}", s)
    s = _LINE.sub(":<line>", s)
    s = _NUMBER.sub("<n>", s)
    return trim(_SPACES.sub(" ", s))


def _frame(f: Any) -> str:
    if not isinstance(f, dict) or not isinstance(f.get("file"), str) or not isinstance(f.get("name"), str | None):
        fail("usage", "failure_malformed")
    # A frame without a name is common. Its spelling is part of digests that are already stored.
    name = f.get("name", "undefined")
    return f"{_file_name(f['file'])}#{'null' if name is None else name}"


def fingerprint(*, test: Any, error: Any, message: Any, frames: Sequence[Any] = ()) -> dict[str, Any]:
    """frames: [{file, name}]. Line numbers are left out, because unrelated edits move them."""
    if not all(isinstance(x, str) and x for x in (test, error, message)) or not isinstance(frames, list | tuple):
        fail("usage", "failure_malformed")
    if secret_kind(message):
        refuse("secret_like_value")
    signature = {"test": test, "error": error, "message": normalize_message(message), "frames": [_frame(f) for f in frames[:3]]}
    return {"id": digest({"schema": "dsi.failure-fingerprint.v1", **signature}), "signature": signature}
