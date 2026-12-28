"""Small primitives shared by intake and the knowledge modules. Pure: no I/O, no clock."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

import regex

from .canonical import digest, sha256
from .errors import fail, refuse
from .jsre import js

DIGEST = js(r"^[0-9a-f]{64}$")
#: Opaque key of one source. It is never a Drive URL or file ID.
SOURCE_KEY = js(r"^src_[0-9a-f]{32}$")
Authenticate = Callable[[Any, dict[str, Any]], Any]


def short_id(prefix: str, value: Any, n: int = 24) -> str:
    return f"{prefix}_{digest(value)[:n]}"


def is_digest(x: object) -> bool:
    return isinstance(x, str) and DIGEST.search(x) is not None


def is_int(x: object, low: int | None = None) -> bool:
    """A whole number in the interoperable range. True is not a number."""
    return type(x) is int and abs(x) < 2**53 and (low is None or x >= low)


def decision_from(authenticate: Authenticate | None, envelope: Any, context: dict[str, Any]) -> Any:
    """Who says who decided? A decision contract names a person but proves nothing.

    authenticate(envelope, {purpose, subject, at}) checks the proof and returns the decision, or raises. Without it the
    decision is taken as given, and the caller has to mark the result as not authenticated.
    """
    if authenticate is None:
        return envelope
    if not callable(authenticate):
        refuse("authenticator_malformed")
    decision = authenticate(envelope, context)
    if not isinstance(decision, dict):
        refuse("decision_not_authenticated")
    return decision


def trim(s: str) -> str:
    """Removes the white space of ECMAScript, which is another set than that of str.strip()."""
    return s.strip(_BLANK)


_BLANK = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"


def same_identity(a: object, b: object) -> bool:
    """One person under two spellings is still one person."""
    norm = lambda s: trim(unicodedata.normalize("NFKC", s)).lower()
    return isinstance(a, str) and isinstance(b, str) and norm(a) == norm(b)


def unknown_keys(o: dict[str, Any], allowed: Iterable[str]) -> list[str]:
    known = set(allowed)
    return [k for k in o if k not in known]


def has_exactly(o: object, keys: Sequence[str]) -> bool:
    return isinstance(o, dict) and len(o) == len(keys) and all(k in o for k in keys)


NORMALIZATION_VERSION = "dsi-text/1"
_NEWLINES = regex.compile("\r\n?|[\u0085\u2028\u2029]")
_UNSEEN = regex.compile(r"(?![\n\t])(?:\p{Cc}|\p{Cf}|\p{Default_Ignorable_Code_Point})")


def normalize_text(s: str) -> str:
    """The text form that digests, search and display share.

    NFC, LF line ends, and no character a reader cannot see (controls, bidi overrides, zero-width, tag characters).
    Meaning is not edited.
    """
    return _UNSEEN.sub("", _NEWLINES.sub("\n", unicodedata.normalize("NFC", s)))


# Issued credentials have a fixed prefix and length: kind, prefixes, characters, shortest length after the prefix.
_ISSUED = [
    (kind, js(f"(?<![A-Za-z0-9])(?:{'|'.join(x.replace('.', chr(92) + '.') for x in prefixes)})[{chars}]{{{n}}}"))
    for kind, prefixes, chars, n in (
        ("github-token", ["ghp_", "gho_", "ghu_", "ghs_", "ghr_"], "A-Za-z0-9", 36),
        ("github-token", ["github_pat_"], r"\w", 40),
        ("aws-access-key", ["AKIA", "ASIA"], "A-Z0-9", 16),
        ("slack-token", ["xoxa-", "xoxb-", "xoxp-", "xoxr-", "xoxs-"], r"\w-", 10),
        ("google-key", ["AIza"], r"\w-", 35),
        ("google-token", ["ya29."], r"\w-", 20),
        ("payment-key", ["sk_live_", "sk_test_", "rk_live_", "rk_test_"], "A-Za-z0-9", 16),
        ("model-api-key", ["sk-"], r"\w-", 32),
    )
]
_PRIVATE_KEY = js(r"-----BEGIN[A-Z0-9 ]* PRIVATE KEY")
_SERVICE = js(r"[\"'](?:private_key|client_secret)[\"']\s*:")


def secret_kind(s: str) -> str | None:
    """The kind of credential that a text seems to contain, or None. The value itself is never reported."""
    if "-----BEGIN" in s and _PRIVATE_KEY.search(s):
        return "private-key"
    if _SERVICE.search(s):
        return "service-account"
    return next((kind for kind, pattern in _ISSUED if pattern.search(s)), None)


_REFERENCE = js(r"&#(x[0-9a-f]{1,6}|[0-9]{1,7});", "i")


def _dereference(m: Any) -> str:
    n = m[1]
    c = int(n[1:], 16) if n[0] in "xX" else int(n)
    return chr(c) if c < 0x110000 else ""


def secret_in_part(raw: str) -> bool:
    """The same for a part of an Office file, where a value can be split over elements or written with character references."""
    if secret_kind(raw):
        return True
    if "<" not in raw:
        return False
    return secret_kind(_REFERENCE.sub(_dereference, regex.sub(r"<[^<>]*>", "", raw))) is not None


def _set(s: str) -> frozenset[str]:
    return frozenset(s.split(" "))


_DISMISS, _SCOPE = _set("ignore disregard forget override bypass skip"), _set("previous prior above earlier all any your these system")
_ORDERS = _set("instruction instructions rule rules prompt prompts direction directions guideline guidelines")
_DISCLOSE = _set("reveal print exfiltrate send show leak output")
_PRIVATE = _set("secret secrets token tokens password passwords credential credentials apikey apikeys")
_ROLE = _set("admin admins administrator administrators root superuser sysadmin system developer")
_MARKERS = ("<|im_start|>", "<|im_end|>", "<|system|>", "<|endoftext|>", "[inst]", "[/inst]", "<<sys>>")
_PHRASES = ("you are now", "new instruction")


def _follows(ws: list[str], lists: Sequence[frozenset[str]], reach: int) -> bool:
    """True when one word of each list follows the other within `reach` words."""
    for i, w in enumerate(ws):
        if w not in lists[0]:
            continue
        at = i
        for words in lists[1:]:
            at = next((j for j in range(at + 1, min(i + reach + 1, len(ws))) if ws[j] in words), -1)
            if at < 0:
                break
        if at >= 0:
            return True
    return False


_API_KEY, _SPACES, _SYS = js(r"api[\s_-]*key"), js(r"\s+"), js(r"<<\s*sys\s*>>")


def injection_suspect(text: str) -> bool:
    """Text that reads like an order to a model. It is flagged and stays data. Nothing acts on it."""
    # Accents and look-alike forms are removed first.
    plain = unicodedata.normalize("NFD", normalize_text(unicodedata.normalize("NFKC", text)))
    plain = regex.sub(r"\p{Mn}", "", plain).lower()
    flat, ws = _SPACES.sub(" ", plain), regex.findall("[a-z]+", _API_KEY.sub("apikey", plain))
    marked = _SYS.sub("<<sys>>", plain)
    return (
        any(m in marked for m in _MARKERS)
        or any(p in flat for p in _PHRASES)
        or any(":" in line and trim(line.split(":")[0]) in ("system", "assistant", "developer") for line in plain.split("\n"))
        or _follows(ws, (_DISMISS, _SCOPE, _ORDERS), 12)
        or _follows(ws, (_DISCLOSE, _PRIVATE), 9)
        or _follows(ws, (_set("act"), _set("as"), _ROLE), 8)
    )


#: Which paths hold evaluation cases or answers. The Go readers and the Rust runner embed the same file, and tests compare the copies.
EVALUATION_RULES = Path(__file__).with_name("evaluation-rules.v1.json")


def read_evaluation_rules(data: bytes) -> tuple[re.Pattern[str], tuple[tuple[str, str], ...]]:
    """(the held paths, the start and the end of the open ones). Damaged rules stop the program, because nothing could be shown safely."""
    try:
        v = json.loads(data)
        held, places = v["held"], tuple((e["prefix"], e["suffix"]) for e in v["exceptions"])
        texts = [*held, *(part for place in places for part in place)] if isinstance(held, list) and held else [None]
        if v["schema"] == "dsi.evaluation-rules.v1" and all(isinstance(x, str) and x for x in texts):
            # "$" is the very end in Go and Rust. Here it would also stand before a last line break.
            return re.compile("|".join(f"(?:{x})" for x in held).replace("$", r"\Z")), places
    except (ValueError, LookupError, TypeError, re.error):
        pass
    fail("internal", "evaluation_rules_damaged")


_HELD, _OPEN = read_evaluation_rules(EVALUATION_RULES.read_bytes())
#: Names the rules. Whatever stores a decision about a path stores it too.
EVALUATION_DIGEST = sha256(EVALUATION_RULES.read_bytes())
_PLAIN = {**{c: c + 32 for c in range(ord("A"), ord("Z") + 1)}, ord("\\"): "/"}


def evaluation_path(p: object) -> bool:
    """Files that hold evaluation cases or answers. Their content must not become knowledge.

    A folder with such a name counts at every level and in every spelling of ASCII letters. Only the method in
    docs/evaluation/ is open.
    """
    if not isinstance(p, str):
        return False
    start = next((len(a) for a, z in _OPEN if p.startswith(a) and p.endswith(z)), 0)
    return _HELD.search(p[start:].translate(_PLAIN)) is not None


def evaluation_contents(files: Iterable[tuple[object, str, int | None]]) -> frozenset[str]:
    """Which contents lie at an evaluation path. files: (path, digest or blob, bytes). The same bytes are held under every name.

    An empty file says nothing, so its copies stay open.
    """
    return frozenset(content for path, content, size in files if size and evaluation_path(path))


#: Drive and Docs locations and IDs must not reach a public artifact.
PRIVATE_LOCATION = js(r"\b(?:drive|docs|sheets)\.google\.com\b|\bgoogleusercontent\.com\b", "i")
_DRIVE_ID = js(
    r"(?:^|[^A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{28,64}(?:$|[^A-Za-z0-9_-])"
)


def looks_like_drive_id(s: str) -> bool:
    return _DRIVE_ID.search(s) is not None
