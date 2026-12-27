"""The versioned export manifest (dsi.export-manifest.v1). It is checked completely before any member is opened."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from typing import Any

from ..core.canonical import u16len
from ..core.errors import refuse
from ..core.jsre import js
from ..core.kit import PRIVATE_LOCATION, SOURCE_KEY, has_exactly, is_digest, is_int, looks_like_drive_id, same_identity, secret_kind, unknown_keys
from ..core.times import is_utc
from .jstext import decode_utf8, parse_json, trim
from .zip import unsafe_path

MANIFEST_SCHEMA = "dsi.export-manifest.v1"
SOURCE_STATES = ("proposed", "verified", "rejected", "superseded", "unclassified")
ACCESS = ("programme-internal", "restricted", "withheld", "public")
TAB_DISPOSITIONS = ("import", "hold", "out-of-scope")
_REQUIRED = ("path", "bytes", "sha256", "source_key", "revision", "modified_at", "parent_key", "access_class", "disposition", "source_state")
_OPTIONAL = ("original_ids", "supersedes", "aliases", "tabs", "family", "eval_holdout", "attribution")
_TOP = ("schema", "version", "export_id", "exported_at", "exported_by", "members")
_TAB = ("disposition", "id_column", "state_column", "header", "reviewer", "reviewed_at", "hidden_reviewed")
#: What the source says about itself. `licence` is a statement by the source. Only a reviewed grant permits a use.
_ATTRIBUTION = ("author", "publisher", "published_at", "licence")
_EXPORT_ID, _REVISION = re.compile("[a-z0-9][a-z0-9._-]{2,80}"), re.compile("rev_[A-Za-z0-9_-]{1,80}")

# Names of fields that hold a credential in common formats, in any spelling: apiKey, api_key, API-KEY.
_CREDENTIAL_WORDS = ("token", "secret", "password", "passwd", "credential", "privatekey", "apikey", "clientid")
_CAMEL, _NOT_LETTERS = re.compile("([a-z])([A-Z])"), re.compile("[^a-z]+")


def _credential_name(key: str) -> bool:
    parts = _NOT_LETTERS.split(_CAMEL.sub(r"\1 \2", key).lower())
    joined = "".join(parts)
    return "auth" in parts or any(w in joined for w in _CREDENTIAL_WORDS)


def _source_key(x: object) -> bool:
    return isinstance(x, str) and SOURCE_KEY.search(x) is not None


def _filled(x: object) -> bool:
    return isinstance(x, str) and trim(x) != ""


def _attribution(m: dict[str, Any]) -> bool:
    if "attribution" not in m:
        return True
    a = m["attribution"]
    return has_exactly(a, _ATTRIBUTION) and all(
        a[k] is None or (is_utc(a[k]) if k == "published_at" else _filled(a[k]) and u16len(a[k]) <= 200) for k in _ATTRIBUTION
    )


def _ids(m: dict[str, Any], key: str) -> bool:
    if key not in m:
        return True
    a = m[key]
    return isinstance(a, list) and len(a) <= 200 and all(isinstance(x, str) and x and u16len(x) <= 200 for x in a)


def _revision(x: object) -> bool:
    """A digest, or a short name that does not look like the ID of a real document."""
    return is_digest(x) or (isinstance(x, str) and _REVISION.fullmatch(x) is not None and not looks_like_drive_id(x[4:]))


def _tabs(tabs: object) -> bool:
    return isinstance(tabs, dict) and all(isinstance(t, dict) and t.get("disposition") in TAB_DISPOSITIONS and not unknown_keys(t, _TAB) for t in tabs.values())


def _walk(v: Any, visit: Callable[[str, bool], None], depth: int = 0) -> None:
    """visit(text, is a key) for every text in the value."""
    if depth > 12:
        refuse("manifest_malformed", "too deep")
    if isinstance(v, str):
        visit(v, False)
    elif isinstance(v, dict):
        for k, x in v.items():
            visit(k, True)
            _walk(x, visit, depth + 1)
    elif isinstance(v, list):
        for x in v:
            _walk(x, visit, depth + 1)


def _no_credential(s: str, is_key: bool) -> None:
    if secret_kind(s) or (is_key and _credential_name(s)):
        refuse("manifest_credential")


def _no_location(s: str, _: bool) -> None:
    if PRIVATE_LOCATION.search(s):
        refuse("manifest_private_location")


def check_manifest(data: bytes) -> dict[str, Any]:
    """The manifest, or a refusal that names the rule and never the value."""
    try:
        m = parse_json(decode_utf8(data))
    except ValueError:
        refuse("manifest_malformed", "not UTF-8 JSON")
    _walk(m, _no_credential)
    if not has_exactly(m, _TOP) or m["schema"] != MANIFEST_SCHEMA or not is_int(m["version"]) or m["version"] != 1:
        refuse("manifest_malformed", "fields")
    if not (isinstance(m["export_id"], str) and _EXPORT_ID.fullmatch(m["export_id"])) or not is_utc(m["exported_at"]) or not _filled(m["exported_by"]):
        refuse("manifest_malformed", "header")
    members = m["members"]
    if not isinstance(members, list) or not 0 < len(members) <= 5000:
        refuse("manifest_malformed", "members")
    paths: set[str] = set()
    versions: set[tuple[str, str]] = set()
    for x in members:
        _check_member(x, m["exported_by"], paths, versions)
    _walk([{k: x.get(k) for k in ("path", "original_ids", "aliases", "attribution")} for x in members], _no_location)
    return m


def _check_member(x: Any, exported_by: str, paths: set[str], versions: set[tuple[str, str]]) -> None:
    if not isinstance(x, dict) or any(k not in x for k in _REQUIRED) or unknown_keys(x, _REQUIRED + _OPTIONAL):
        refuse("manifest_malformed", "member fields")
    if unsafe_path(x["path"]) or x["path"].endswith("/"):
        refuse("member_unsafe_path")
    path = unicodedata.normalize("NFC", x["path"]).lower()
    if path in paths:
        refuse("member_duplicate_path")
    paths.add(path)
    if not is_int(x["bytes"], 0) or not is_digest(x["sha256"]):
        refuse("manifest_malformed", "member size or digest")
    if not _source_key(x["source_key"]) or not (x["parent_key"] is None or _source_key(x["parent_key"])):
        refuse("manifest_malformed", "source key")
    if not _revision(x["revision"]):
        refuse("manifest_malformed", "revision must be opaque")
    if x["modified_at"] is not None and not is_utc(x["modified_at"]):
        refuse("manifest_malformed", "modified_at")
    if x["access_class"] not in ACCESS or x["disposition"] not in ("import", "hold") or x["source_state"] not in SOURCE_STATES:
        refuse("manifest_malformed", "classification")
    if not all(_ids(x, k) for k in ("original_ids", "aliases", "supersedes")):
        refuse("manifest_malformed", "identifiers")
    if not _attribution(x):
        refuse("manifest_malformed", "attribution")
    if "tabs" in x:
        if not _tabs(x["tabs"]):
            refuse("manifest_malformed", "tabs")
        _check_reviews(x["tabs"], exported_by)
    version = (x["source_key"], x["revision"])
    if version in versions:
        refuse("member_duplicate_source", "one source revision listed twice")
    versions.add(version)


def _check_reviews(tabs: dict[str, Any], exported_by: str) -> None:
    """The exporter cannot release a tab alone. A second person decides, by name and date."""
    for t in tabs.values():
        if t["disposition"] != "import":
            continue
        if not _filled(t.get("reviewer")) or not is_utc(t.get("reviewed_at")):
            refuse("tab_not_reviewed")
        if same_identity(t["reviewer"], exported_by):
            refuse("self_review", "a tab disposition")


_STATE_WORDS = {
    "verified": ("verified", "confirmed", "validated", "independently verified", "pass", "passed"),
    "rejected": ("rejected", "refuted", "disproved", "invalid", "fail", "failed"),
    "superseded": ("superseded", "replaced", "obsolete", "withdrawn", "deprecated"),
    "proposed": ("proposed", "open", "candidate", "draft", "pending", "in progress", "unverified", "not verified", "partially verified", "provisional"),
}
_STATE_OF = {word: state for state, words in _STATE_WORDS.items() for word in words}
_BLANKS = js(r"\s+")


def source_state(text: str | None) -> str:
    """Exact words only. "Not verified" is proposed, and anything that is not listed stays unclassified."""
    t = _BLANKS.sub(" ", trim(unicodedata.normalize("NFKC", text or "")).lower())
    return _STATE_OF.get(t[:-1] if t.endswith((".", "!")) else t, "unclassified")
