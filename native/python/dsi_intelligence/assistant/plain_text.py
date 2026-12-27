"""Commit subjects are written by anyone. They leave here bounded, printable, without secrets, and are shown as notes only.

Each pattern takes linear time, because anyone can send text that almost matches. So a pattern starts at a fixed word or at
the first character of a run, never at every character of a run.
"""

from __future__ import annotations

import re
import unicodedata
from base64 import b64decode
from collections.abc import Callable
from typing import Any

import regex

from ..core.canonical import u16len
from ..core.jsre import js
from ..core.kit import trim
from .patterns import joined, rx, units

_SIGNED = rx(r"(?:sig|signature|token|key)=[^\s]|x-amz-", "i")
# Ordinary names such as "pypi-setup-guide-2026": words and short numbers, and at least one word.
_WORDS, _WORD = rx(r"^(?:sk|xapp|glpat|pypi)(?:[-_]+(?:[a-z]+|v?\d{1,4}))*[-_]*$"), rx(r"[-_][a-z]{3}")


_PAIR = re.compile(rb"[\x20-\x7e]+:[\x20-\x7e]*")


def _token(m: regex.Match[str]) -> str:
    return m[0] if _WORDS.search(m[0]) and _WORD.search(m[0]) else "[token]"


def _basic(m: regex.Match[str]) -> str:
    """A name and a password in base64. Words such as "Basic configuration" have no colon inside."""
    # One left-over letter holds no whole byte. Node drops it, and Python would refuse the text.
    given = m[1][:-1] if len(m[1]) % 4 == 1 else m[1]
    return "[authorization]" if _PAIR.fullmatch(b64decode(given + "=" * (-len(given) % 4))) else m[0]


def _signed_url(m: regex.Match[str]) -> str:
    q = m[0].find("?")
    return "[signed_url]" if q > 0 and _SIGNED.search(m[0][q:]) else m[0]


_SECRETS: tuple[tuple[regex.Pattern[str], Any], ...] = (
    (rx(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|$)"), "[private_key]"),
    (rx(
        r"(?<![A-Za-z0-9])(?:gh[opsur]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-[\w-]{20,}|xox[abprs]-[\w-]{10,}|xapp-[\w-]{10,}|glpat-[\w-]{16,}"
        r"|npm_[A-Za-z0-9]{30,}|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}|ya29\.[\w-]{20,}|GOCSPX-[\w-]{16,}|glrt-[\w-]{16,}|SG\.[\w-]{16,}\.[\w-]{16,}"
        r"|hf_[A-Za-z0-9]{20,}|pypi-[\w-]{20,}|dop_v1_[A-Za-z0-9]{20,}|whsec_[A-Za-z0-9+/=]{16,}|shp(?:at|ss|ca)_[A-Za-z0-9]{16,}"
        r"|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}|eyJ[\w-]{8,}(?:\.[\w-]*)*)"), _token),
    (rx(r"(?<![A-Za-z0-9])\d{8,10}:[\w-]{35}(?![\w-])"), "[token]"),
    (rx(r"(?<![\w-])[MNO][\w-]{22,27}\.[\w-]{6}\.[\w-]{27,45}(?![\w-])"), "[token]"),
    (rx(r"\bbasic[ \t]+([A-Za-z0-9+/]{8,1000})={0,2}", "i"), _basic),
    # In a sentence only a value with a digit counts, so "the password is required" stays.
    (rx(
        r"\b(?:password|passphrase|secret|token|api key|access key|private key)[ \t]+(?:is|was)[ \t]*:?[ \t]*[\"'`]?(?=[^\s\"'`]{0,200}\d)[^\s\"'`]{6,}",
        "i"), "[credential]"),
    (rx(r"\bbearer[ \t]+(?=[A-Za-z._~+/-]{0,200}\d)[A-Za-z0-9._~+/-]{16,}=*", "i"), "[bearer]"),
    (rx(r"https?:\/\/hooks\.slack\.com\/(?:services|workflows|triggers)\/[^\s)>\]]*", "i"), "[webhook]"),
    (rx(r"\b(?:authorization|proxy-authorization|cookie|set-cookie)\s*[:=]\s*[^\n]+", "i"), "[authorization]"),
    (rx(
        r"(?:password|passwd|passphrase|\bpwd|secret|token|api[_-]?key|access[_-]?key|account[_-]?key|private[_-]?key)[\"']?\s*[:=]\s*[\"']?"
        r"(?!(?:string|number|boolean|required|optional|undefined|null)\b|\.{0,2}\/)[^\s\"',;]{6,}", "i"), "[credential]"),
    (rx(r"(?<![a-z0-9+.-])[a-z0-9+.-]+:\/\/[^\s/@]+@[^\s]+", "i"), "[url_credentials]"),
    (rx(r"https?:\/\/[^\s]+", "i"), _signed_url),
    (rx(r"\bhttps?:\/\/(?:drive|docs)\.google\.com\/[^\s)>\]]*", "i"), "[drive_link]"),
    (rx(r"\b(?:0x)?[0-9a-fA-F]{64}\b"), "[hex_key]"),
    (rx(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    (rx(r"(?:\/(?:home|Users)\/|[A-Za-z]:\\Users\\)[^\s:\"']+"), "[home_path]"),
)
_NEWLINE = rx(r"\r\n?")
_ANSI = rx("\x1b(?:\\[[0-?]*[ -/]*[@-~]|\\][^\x07\x1b]*(?:\x07|\x1b\\\\)?|[@-Z\\\\-_])")
_CONTROL = rx("[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_COMMENT = rx(r"<!--[\s\S]*?(?:-->|$)")
# Invisible and direction-changing characters can hide text from the person who reads it.
_HIDDEN = js(
    r"[\u00ad\u061c\u115f\u1160\u180e\u200b\u200e\u200f\u2028-\u202e\u2060-\u206f\u3164\ufeff\uffa0\ufff9-\ufffb]|\u034f|\u17b4|\u17b5|[\u180b-\u180d]|\u180f"
    r"|(?<!\p{Extended_Pictographic}|[0-9#*](?=\ufe0f\u20e3))[\ufe00-\ufe0f]|(?<!\p{Extended_Pictographic}(?:\ufe0f|\p{Emoji_Modifier})?)\u200d"
    r"|\u200d(?!\p{Extended_Pictographic})|(?<!\p{Script=Arabic})\u200c|\u200c(?!\p{Script=Arabic})|\u2800|[\U000e0000-\U000e007f]"
    r"|[\U000e0100-\U000e01ef]", "u")


def shown_text(value: str, most: int) -> str:
    """The text without secrets, comments and characters that nobody sees, at most `most` characters long."""
    # Bound the work first. Text past this point is never used.
    limit = max(most * 8, 65536)
    text = value if u16len(value) <= limit else joined(units(value)[:limit])
    text = _NEWLINE.sub("\n", unicodedata.normalize("NFC", text))
    text = _CONTROL.sub("", _HIDDEN.sub("", _ANSI.sub("", text)))
    # Before the secrets, because a comment inside a word would hide the word from the patterns.
    text = _COMMENT.sub("", text)
    # Taking a comment out can join the parts of another one. Nothing after that point is trusted.
    text = units(text.partition("<!--")[0])
    for pattern, to in _SECRETS:
        change: Callable[[regex.Match[str]], str] = to if callable(to) else lambda _, word=to: word
        text = pattern.sub(change, text)
    return trim(joined(text))[:most]
