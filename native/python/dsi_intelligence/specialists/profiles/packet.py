"""Chooses the evidence that one specialist may see for one task. Everything that is left out is named with a reason."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ...assistant.evidence import held_out_path
from ...core.canonical import digest, sha256
from ...core.errors import fail
from ...core.kit import has_exactly, injection_suspect
from ...core.times import utc_ms
from ...protocols.origins import visible_origins
from .catalog import IDENTITY

Json = dict[str, Any]
CLASSES = ("public", "internal", "restricted")
#: What the caller knows about a passage. It comes from the source records and never from the text.
ABOUT = (*IDENTITY, "observed_at", "known_at", "finality", "upstream_group")
FINALITY = (None, "finalized", "unfinalized", "reorged")


def check_entry(entry: Any) -> None:
    if not has_exactly(entry, ("item", "about")) or not has_exactly(entry["about"], ABOUT) or not isinstance(entry["item"], Mapping):
        fail("usage", "bad_evidence_entry")
    about = entry["about"]
    if about["finality"] not in FINALITY or not isinstance(about["upstream_group"], str) or not about["upstream_group"]:
        fail("usage", "bad_evidence_entry")
    if any(about[k] is not None and not isinstance(about[k], str) for k in IDENTITY):
        fail("usage", "bad_evidence_entry")


def _identity_problem(about: Json, subject: Json, needed: Sequence[str]) -> str | None:
    for k in needed:
        if about[k] is None:
            return f"{k}_unknown"
    # A stated difference counts, also where the family does not ask for the field.
    if about["chain_id"] is not None and subject["chain_ids"] and about["chain_id"] not in subject["chain_ids"]:
        return "other_chain"
    for k in ("protocol", "version", "deployment"):
        if about[k] is not None and subject[k] is not None and about[k] != subject[k]:
            return f"other_{k}"
    return None


def _time_problem(about: Json, as_of: int, max_age_seconds: int | None) -> str | None:
    seen, known = utc_ms(about["observed_at"]), utc_ms(about["known_at"])
    if seen is None or known is None or known < seen:
        return "time_unknown"
    # What was published later was not known then, however old the event is.
    if known > as_of:
        return "known_after_as_of"
    return "stale" if max_age_seconds is not None and as_of - seen > max_age_seconds * 1000 else None


def _problem(entry: Json, task: Json, family: Json) -> str | None:
    item, about = entry["item"], entry["about"]
    e = item["evidence"]
    if e["classification"] not in CLASSES or CLASSES.index(e["classification"]) > CLASSES.index(task["classification"]):
        return "rights_exceeded"
    if any(c["kind"] == "git" and held_out_path(c["path"]) for c in e["citations"]):
        return "evaluation_material"
    if why := _identity_problem(about, task["subject"], family["identity"]) or _time_problem(about, utc_ms(task["as_of"]) or 0, task["max_age_seconds"]):
        return why
    if about["finality"] == "reorged":
        return "reorged"
    if about["finality"] == "unfinalized" and family["finality"] == "finalized":
        return "not_finalized"
    return "reads_like_an_instruction" if injection_suspect(item["text"]) else None


class Packet:
    """The evidence port that ask() reads. verify() asks the port of the passage again, so a passage withdrawn meanwhile is dropped."""

    def __init__(self, port: Any, entries: Sequence[Json], computed: Sequence[Json], gaps: Sequence[str]) -> None:
        self._port, self.entries, self.computed, self.gaps = port, list(entries), list(computed), list(gaps)
        self._computed = {digest(x["evidence"]["citations"][0]): x for x in computed}
        self.about = {e["item"]["evidence"]["id"]: e["about"] for e in entries}

    @property
    def items(self) -> list[Json]:
        return [*self.computed, *(e["item"] for e in self.entries)]

    async def search(self, **_: Any) -> Json:
        return {"items": self.items, "gaps": self.gaps}

    def verify(self, citation: Mapping[str, Any], text: str, *, as_of: str | None = None) -> str | None:
        own = self._computed.get(digest(citation))
        if own is not None:
            return None if text == own["text"] and sha256(text) == citation["text_digest"] else "bytes_do_not_match"
        return self._port.verify(citation, text, as_of=as_of) if self._port is not None else "no_verifier"

    def historical(self, citation: Mapping[str, Any]) -> bool:
        known = getattr(self._port, "historical", None)
        return known is not None and bool(known(citation))


def origins(entries: Sequence[Json]) -> int:
    """How many independent sources there are. Copies and passages of one upstream are one."""
    sources = [
        {"id": e["item"]["evidence"]["id"], "digest": e["item"]["evidence"]["content_digest"], "upstream_group": e["about"]["upstream_group"]} for e in entries
    ]
    return len(set(visible_origins(sources, {s["id"] for s in sources}).values()))


def select(entries: Sequence[Json], task: Json, family: Json) -> tuple[list[Json], list[Json]]:
    """(entries that may be used, [{id, reason}] of the others)"""
    kept, left_out, seen = [], [], set()
    for entry in entries:
        check_entry(entry)
        name = entry["item"]["evidence"]["id"]
        if name in seen:
            fail("usage", "duplicate_evidence")
        seen.add(name)
        if why := _problem(entry, task, family):
            left_out.append({"id": name, "reason": why})
        else:
            kept.append(entry)
    return kept, left_out


def missing(kept: Sequence[Json], computed: Sequence[Json], chains_computed: set[str], task: Json, family: Json) -> list[str]:
    """What the family needs and the packet does not have. Each entry is a reason to abstain."""
    out = []
    if not kept and not computed:
        out.append("no_usable_evidence")
    if (kept and origins(kept) < family["min_origins"]) or (not kept and family["min_origins"] > 1):
        out.append("too_few_independent_sources")
    if family["min_chains"] > 1:
        shown = {e["about"]["chain_id"] for e in kept} | chains_computed
        out += [f"no_evidence_for_chain:{c}" for c in task["subject"]["chain_ids"] if c not in shown]
    return out
