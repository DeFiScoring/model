"""The stable interface of retrieval for other modules (the assistant uses it for `dsi-intelligence ask`).

    await search(query=, revision=, release=, as_of=, k=, filters=, signal=) -> result
    resolve(source, as_of=) -> {ok: true, id, digest, text, state} | {ok: false, code}

Within v1, fields are only added. A consumer ignores the fields that it does not know, and it treats every status other
than "ok" as an abstention.
"""

from __future__ import annotations

from collections.abc import Mapping

from ..core.canonical import sha256
from ..core.contracts import problems
from ..core.jsre import js
from ..core.kit import is_digest, is_int

RETRIEVAL_INTERFACE = "dsi.retrieval.v1"
HISTORICAL = ("rejected", "superseded")
_COMMIT = js(r"^[0-9a-f]{40}$")
_ABSENT = object()


def _text(x: object) -> bool:
    return isinstance(x, str)


def _given(x: object) -> bool:
    """An empty list is a value, although Python takes it for false."""
    return x not in (None, False, "")


def _release(x: object) -> bool:
    return x is None or (isinstance(x, Mapping) and is_int(x.get("generation")) and is_digest(x.get("manifest_sha256")))


def _reasons(x: object) -> bool:
    return isinstance(x, list) and all(isinstance(e, Mapping) and _text(e.get("id")) and _text(e.get("reason")) for e in x)


def _supports(p: object) -> bool:
    return isinstance(p, Mapping) and _given(p.get("supported")) and p.get("state") not in HISTORICAL


def _evidence(x: object) -> bool:
    return isinstance(x, Mapping) and is_int(x.get("origins"), 1) and is_int(x.get("passages"), 1)


def _copies(x: object) -> bool:
    return isinstance(x, list) and all(isinstance(c, Mapping) and _text(c.get("id")) and not problems("citation", c.get("source")) for c in x)


def _passage_problems(p: object, at: str) -> list[str]:
    if not isinstance(p, Mapping):
        return [at]
    flags = all(isinstance(p.get(k), bool) for k in ("supported", "injection_suspect"))
    checks = (
        ("copies" not in p or _copies(p["copies"]), ".copies"),
        (all(_text(p.get(k)) for k in ("id", "trust", "state")) and flags and p.get("kind") in ("doc", "code", "proposal"), ""),
        (not problems("citation", p.get("source")), ".source"),
        (_text(p.get("text")) and sha256(p["text"]) == p.get("digest"), ".digest"),
        (p.get("kind") == "code" or "access_class" in p, ".access_class"),
        (not _given(p.get("claim")) or (_text(p.get("stance")) and isinstance(p.get("disputed"), bool)), ".claim"),
    )
    return [at + name for ok, name in checks if not ok]


def result_problems(r: object) -> list[str]:
    """What is wrong with a result, as a list. An empty list means that the result keeps the interface."""
    if not isinstance(r, Mapping):
        return ["result"]
    revision, passages = r.get("revision", _ABSENT), r.get("passages")
    checks = [
        (r.get("status") in ("ok", "refused"), "status"),
        (revision is None or (isinstance(revision, str) and _COMMIT.search(revision) is not None), "revision"),
        (_release(r.get("release", _ABSENT)), "release"),
        (_reasons(r.get("excluded")), "excluded"),
        (isinstance(passages, list), "passages"),
    ]
    if isinstance(passages, list):
        if r.get("status") == "refused":
            checks.append((_text(r.get("code")) and not passages, "refusal"))
        else:
            checks += [
                (any(map(_supports, passages)), "support"),
                (isinstance(r.get("degraded"), list) and isinstance(r.get("possible_conflicts"), list), "warnings"),
                (_evidence(r.get("evidence")), "evidence"),
            ]
    out = [name for ok, name in checks if not ok]
    for i, p in enumerate(passages if isinstance(passages, list) else ()):
        out += _passage_problems(p, f"passages[{i}]")
    return out
