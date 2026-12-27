"""What a retrieval corpus consists of, for the evaluation owner, and what must leave it after a scan.

    runtime side:   corpus_manifest() and scan_input()   -> private file for the evaluator
    evaluator side: corpus_report(scan, manifest)        -> IDs of corpus entries only
    runtime side:   exclusion_from(report, manifest)     -> exclusion port for release and retrieval

No task, answer, canary or case ID crosses back. The manifest holds digests of private text, so it stays private too.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ...core.canonical import digest, u16
from ...core.errors import refuse
from ...core.kit import has_exactly, is_digest
from .exclusion import exclusion_list
from .record import USES

# The formats of a scan that this code was written for. A later one can mean something else by the same fields, so it is
# refused until somebody has compared them. "/4" also says which protected cases have no usable canary.
_SCANS = ("dsi.contamination-scan/3", "dsi.contamination-scan/4")
_HITS = ("answer_in_corpus", "canary_in_corpus", "task_in_corpus")
_REPORT_FIELDS = (
    "schema", "manifest_digest", "scan_digest", "entries", "answers_too_short_to_find", "cases_without_canary", "contaminated",
)
_LISTS = ("ids", "digests", "families")


def _or(value: Any, default: Any) -> Any:
    return default if value is None else value


def _sealed(value: Any) -> bool:
    """Whether an object still has the digest of its content. That is no signature: anyone can edit an object and seal it again."""
    if not isinstance(value, Mapping) or not is_digest(value.get("digest")):
        return False
    try:
        return digest({k: v for k, v in value.items() if k != "digest"}) == value["digest"]
    except (TypeError, RecursionError):
        return False


def _scan_text(p: Mapping[str, Any]) -> str:
    """The text as the scanner sees it: a title can give an answer away as well."""
    return f"{_or(p.get('title'), '')}\n{p['text']}"


def _entry(p: Mapping[str, Any], pool: str) -> dict[str, Any]:
    c = p["citation"]
    e = {"id": p["id"], "pool": pool, "digest": p["digest"], "scan_digest": digest(_scan_text(p)), "family": p.get("family")}
    if pool == "code":
        return {**e, "source_id": f"{c['repo']}:{c['path']}", "revision": c["commit"]}
    return {
        **e, "source_id": c["source_id"], "revision": c["revision"], "lineage": _or(p.get("lineage"), [c["source_id"]]),
        "access_class": p.get("access_class"), "valid_from": p["valid_from"], "review_expires_at": p["review_expires_at"],
        "permitted_uses": [u for u in USES if p["grant"]["rights"].get(u) is True] if p.get("grant") else [],
    }


def _pools(view: Mapping[str, Any] | None, chunks: Iterable[Mapping[str, Any]]) -> list[tuple[Mapping[str, Any], str]]:
    return [*((p, "documents") for p in (view["passages"] if view else ())), *((c, "code") for c in chunks)]


def corpus_manifest(*, view: Mapping[str, Any] | None = None, chunks: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """view: a view() of the release store. chunks: the code pool, all at one revision."""
    entries = sorted((_entry(p, pool) for p, pool in _pools(view, chunks)), key=lambda e: u16(e["id"]))
    if len({e["id"] for e in entries}) != len(entries):
        refuse("duplicate_passage_id")
    revisions = list(dict.fromkeys(c["citation"]["commit"] for c in chunks))
    if len(revisions) > 1:
        refuse("wrong_revision", "code of several revisions")
    v = view or {}
    body = {
        "schema": "dsi.corpus-manifest.v1", **{k: v.get(k) for k in ("release", "notice", "use", "purpose", "audience")},
        "code_revision": revisions[0] if revisions else None,
        "counts": {
            "entries": len(entries), "pools": dict(Counter(e["pool"] for e in entries)),
            "left_out": dict(Counter(x["reason"] for x in _or(v.get("excluded"), ()))),
        },
        "entries": entries,
    }
    return {**body, "digest": digest(body)}


def _checked(manifest: Any) -> Mapping[str, Any]:
    if not isinstance(manifest, Mapping) or manifest.get("schema") != "dsi.corpus-manifest.v1" or not _sealed(manifest):
        refuse("corpus_manifest_changed")
    return manifest


def scan_input(*, view: Mapping[str, Any] | None = None, chunks: Iterable[Mapping[str, Any]] = ()) -> list[dict[str, str]]:
    """The corpora argument of the contamination scan of the evaluation owner. It holds text. Hand it over in private storage only."""
    return [{"id": p["id"], "text": _scan_text(p)} for p, _ in _pools(view, chunks)]


def _without_canary(scan: Mapping[str, Any]) -> int | None:
    """How many protected cases have no usable canary: a paraphrase of them would not be found. None: the scan does not say."""
    if scan["schema"] == _SCANS[0]:
        return None
    cases = scan["checked"].get("without_canary")
    return len(cases) if isinstance(cases, list) else refuse("scan_malformed")


def _is_scan(scan: Any, parameters: Any) -> bool:
    return (
        isinstance(scan, Mapping) and scan.get("schema") in _SCANS and isinstance(scan.get("findings"), list) and isinstance(scan.get("checked"), Mapping)
        and _sealed(scan) and bool(parameters) and "parameters" in scan and digest(scan["parameters"]) == digest(parameters)
    )


def _read(checked: Mapping[str, Any]) -> dict[str, Any]:
    """The entries that the scanner read: ID -> digest of the text."""
    pairs = _or(checked.get("corpora"), [])
    if not isinstance(pairs, list) or not all(isinstance(p, list) and len(p) >= 2 and isinstance(p[0], str) for p in pairs):
        refuse("scan_malformed", "corpora")
    return {p[0]: p[1] for p in pairs}


def corpus_report(scan: Any, manifest: Any, *, parameters: Any, case_ids: Any) -> dict[str, Any]:
    """Runs where the answers are. Turns a scan into a statement about corpus entries.

    A scan that did not read every entry, that had unusable input or that did not look for every answer supports no
    statement at all. parameters: the settings of the scanner. case_ids: every protected case. The evaluator knows both,
    and the scan cannot vouch for itself.
    """
    entries = _checked(manifest)["entries"]
    if not _is_scan(scan, parameters):
        refuse("scan_malformed")
    checked, findings = scan["checked"], scan["findings"]
    # A finding that cannot be read is a finding all the same, so it must not be passed over.
    if not all(isinstance(f, Mapping) and isinstance(f.get("code"), str) for f in findings):
        refuse("scan_malformed", "findings")
    if "answers_not_searchable_as_text" not in checked:
        refuse("scan_malformed", "the scan does not say which answers it cannot find")
    looked_for = all(isinstance(checked.get(k), list) for k in ("protected_ids", "answer_ids"))
    if (
        not isinstance(case_ids, list | tuple) or not case_ids or not looked_for
        or not all(i in checked["protected_ids"] and i in checked["answer_ids"] for i in case_ids)
    ):
        refuse("scan_incomplete", "a protected case or its answer was not looked for")
    if any(f["code"] == "input_invalid" for f in findings):
        refuse("scan_incomplete", "invalid input")
    read = _read(checked)
    if any(read.get(e["id"]) != e["scan_digest"] for e in entries):
        refuse("scan_incomplete", "an entry was not read, or is another version")
    known = {e["id"] for e in entries}
    body = {
        "schema": "dsi.corpus-report.v1", "manifest_digest": manifest["digest"], "scan_digest": digest(scan), "entries": len(entries),
        "answers_too_short_to_find": checked["answers_not_searchable_as_text"], "cases_without_canary": _without_canary(scan),
        "contaminated": sorted({f["b"] for f in findings if f["code"] in _HITS and isinstance(f.get("b"), str) and f["b"] in known}, key=u16),
    }
    return {**body, "digest": digest(body)}


def exclusion_from(report: Any, manifest: Any, *, version: Any, previous: Any = None) -> dict[str, Any]:
    """{list, port}: the exclusion after a report.

    The entries themselves, everything else from the same source, and every record of the same task family. previous is
    the `list` of the last call, or None. It keeps earlier exclusions, because a scan of a smaller corpus proves nothing
    about them.
    """
    if not has_exactly(report, [*_REPORT_FIELDS, "digest"]) or report["schema"] != "dsi.corpus-report.v1" or not _sealed(report):
        refuse("corpus_report_changed")
    if previous is not None and not (has_exactly(previous, ["version", *_LISTS]) and all(isinstance(previous[k], list) for k in _LISTS)):
        refuse("exclusion_malformed", "previous has to be the list of the last exclusion")
    if report["manifest_digest"] != _checked(manifest)["digest"]:
        refuse("corpus_report_for_other_corpus")
    hits = [e for e in manifest["entries"] if e["id"] in report["contaminated"]]
    found = {
        "ids": [i for e in hits for i in ((e["id"], e["source_id"]) if e["pool"] == "documents" else (e["id"],))],
        "digests": [e["digest"] for e in hits], "families": [e["family"] for e in hits if e["family"]],
    }
    before = previous or dict.fromkeys(_LISTS, ())
    kept = {"version": version, **{k: sorted({*before[k], *found[k]}, key=u16) for k in _LISTS}}
    return {"list": kept, "port": exclusion_list(**kept)}
