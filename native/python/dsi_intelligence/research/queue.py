"""The private research queue. It stores gaps and decisions about them.

It starts no work, fetches nothing and never changes knowledge: an answer has to go through intake and admission like any
other source.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import digest, u16
from ..core.contracts import decision_allows
from ..core.errors import DsiError, refuse
from ..core.journal import Journal
from ..core.kit import Authenticate, decision_from
from ..core.times import is_utc, utc_ms
from ..memory.standing import Standing, decision_status
from .gaps import by_priority

Item = dict[str, Any]
_GAPS_PER_BATCH = 512


def closure_subject(gap: Mapping[str, Any], record_ids: Iterable[str]) -> dict[str, Any]:
    """What a reviewer signs to close a gap: this revision, answered by these released records."""
    return {"schema": "dsi.gap-closure.v1", "gap_id": gap["id"], "revision": gap["revision"], "record_ids": sorted(record_ids, key=u16)}


def _items(
    events: Iterable[Mapping[str, Any]], gone: set[str], standing: Standing | None = None, *, check_ids: set[str] | None = None,
) -> dict[str, Item]:
    items: dict[str, Item] = {}
    for e in events:
        _apply(items, e)
    # An answer that was withdrawn is no answer any more.
    cache: dict[str, str] = {}
    for i in items.values():
        reference = i.pop("_authority", None)
        if i["status"] != "closed":
            continue
        if any(r in gone for r in i["record_ids"]):
            i.update(status="open", covered_by=None, reopened=True)
        elif i["authenticated"] and (check_ids is None or i["gap"]["id"] in check_ids):
            subject = closure_subject(i["gap"], i["record_ids"])
            status = "decision_unbound" if reference is None else decision_status(
                reference, standing, operation="gap_close", audience="research", subject=subject, cache=cache,
            )
            if status != "current":
                i.update(status="open", covered_by=None, reopened=True, closure_status=status)
                for key in ("record_ids", "closed_at", "authenticated"):
                    i.pop(key)
    return items


def _apply(items: dict[str, Item], e: Mapping[str, Any]) -> None:
    if e["type"] == "gap":
        old = items.get(e["gap"]["id"])
        items[e["gap"]["id"]] = {
            "gap": e["gap"], "status": "open", "first_seen": old["first_seen"] if old else e["at"], "covered_by": None,
            "reopened": old is not None and old["status"] == "closed",
        }
    elif e["type"] == "cover":
        items[e["gap_id"]].update(status="covered", covered_by=e["work_id"])
    elif e["type"] == "close":
        items[e["gap_id"]].update(
            status="closed", record_ids=e["record_ids"], closed_at=e["at"], authenticated=e.get("authenticated") is True, _authority=e.get("authority"),
        )


def _shown(gap: Mapping[str, Any]) -> str:
    """What a reader of an open gap would see change. Its age is left out, because that changes by itself."""
    return digest([gap["revision"], gap["evidence"], gap["invalidation_scope"], gap["flags"]])


def _is_unchanged(old: Item, gap: Mapping[str, Any]) -> bool:
    if old["gap"]["revision"] != gap["revision"]:
        return False
    # After a closure the affected claims get fewer. Only a claim that was not known before opens the gap again.
    if old["status"] == "closed":
        return gap["evidence"] == old["gap"]["evidence"] and set(gap["invalidation_scope"]) <= set(old["gap"]["invalidation_scope"])
    return _shown(old["gap"]) == _shown(gap)


def _rests_on(gap: Mapping[str, Any], gone: set[str]) -> bool:
    return any(x in gone for x in (*gap["evidence"]["source_ids"], *gap["evidence"]["record_ids"]))


def _judge(
    gap: dict[str, Any], old: Item | None, gone: set[str], work_id: str | None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """What a submitted gap counts as, and the events that store it. old: the same gap in the queue."""
    if _rests_on(gap, gone):
        return ["excluded"], []
    same = old is not None and _is_unchanged(old, gap)
    counts, events = ["unchanged" if same else "updated" if old else "added"], []
    if not same:
        # The same problem keeps its expiry date, so that repeated runs cannot postpone it for ever.
        keeps = old is not None and old["status"] != "closed" and old["gap"]["revision"] == gap["revision"]
        events.append({"type": "gap", "gap": {**gap, "proposed_expiry": old["gap"]["proposed_expiry"]} if old and keeps else gap})
    if work_id is not None and not (same and old and (old["status"] != "open" or old.get("closure_status") == "decision_unknown")):
        events.append({"type": "cover", "gap_id": gap["id"], "work_id": work_id})
        counts.append("covered")
    return counts, events


class ResearchQueue:
    """See open_queue()."""

    def __init__(
        self, log: Journal, withdrawn: Callable[[], Any], released: Callable[[str], Any], authenticate: Authenticate | None, simulated: bool,
        standing: Standing | None = None,
    ) -> None:
        self._log, self._withdrawn, self._released, self._authenticate, self._simulated = log, withdrawn, released, authenticate, simulated
        self._standing = standing

    def _gone(self, events: Iterable[Mapping[str, Any]]) -> tuple[set[str], set[str]]:
        """Everything that was ever withdrawn, and the part of it that was written down.

        A later call that forgets the list does not bring material back. A record comes back only when it is no longer
        listed and the active release serves it.
        """
        now = self._withdrawn()
        if not isinstance(now, list | tuple) or not all(isinstance(x, str) for x in now):
            refuse("revocation_state_missing")
        noted = {x for e in events if e["type"] == "withdrawn" for x in e["ids"]}
        return {x for x in noted if self._released(x) is not True} | set(now), noted

    def _load(self, at: str, *, writes: bool = True, waits: bool = True, check_ids: set[str] | None = None) -> tuple[dict[str, Item], set[str], int]:
        """The gaps, what is withdrawn and the length of the log. New withdrawals are written down, unless writes is False.

        waits=False: a reader does not wait for another writer. The next call writes the withdrawal down.
        """
        if not is_utc(at):
            refuse("as_of_required")
        events = self._log.entries()
        (gone, noted), seen = self._gone(events), len(events)
        if writes and (fresh := sorted(gone - noted, key=u16)):
            try:
                self._log.append({"type": "withdrawn", "ids": fresh, "at": at})
                seen += 1
            except DsiError as e:
                if waits or e.code != "store_locked":
                    raise
        return _items(events, gone, self._standing, check_ids=check_ids), gone, seen

    def submit(self, gaps: Sequence[dict[str, Any]], *, at: str, open_work: Sequence[Mapping[str, Any]] = (), dry_run: bool = False) -> dict[str, int]:
        """Adds what is new. A gap that is already known with the same evidence is left alone, whatever its status.

        New evidence updates an open gap and opens a closed one again. With dry_run, nothing is written, and the counts say
        what would be. open_work: [{id, gap_ids}] is work that already exists elsewhere. It covers the gap instead of
        repeating it.
        """
        if not is_utc(at):
            refuse("as_of_required")
        n = {"added": 0, "updated": 0, "unchanged": 0, "covered": 0, "excluded": 0}
        covered_by: dict[str, str] = {}
        for work in open_work:
            for gap_id in work["gap_ids"]:
                covered_by.setdefault(gap_id, work["id"])

        # A batch with two revisions of the same item needs an identity that survives a partial write. Separate
        # submissions can legitimately report an earlier state again, so global revision history is not a guard.
        first: dict[str, dict[str, Any]] = {}
        revised = set()
        for gap in gaps:
            gap_id = gap["id"]
            original = first.setdefault(gap_id, gap)
            if gap_id not in revised and original is not gap and _shown(original) != _shown(gap):
                revised.add(gap_id)
        batch = digest([(g["id"], _shown(g), covered_by.get(g["id"])) for g in gaps]) if revised else None

        def plan(history: list[Any], chunk: Sequence[dict[str, Any]], start: int) -> list[dict[str, Any]]:
            gone, noted = self._gone(history)
            items = _items(history, gone, self._standing, check_ids={g["id"] for g in chunk})
            positions = {e["gap"]["id"]: e["batch_position"] for e in history if batch is not None and e.get("batch") == batch}
            events = []
            if not dry_run and (fresh := sorted(gone - noted, key=u16)):
                events.append({"type": "withdrawn", "ids": fresh, "at": at})
            for position, gap in enumerate(chunk, start):
                gap_id = gap["id"]
                old = items.get(gap_id)
                done = positions.get(gap_id, -1)
                prior = position < done or (position == done and old is not None and _shown(old["gap"]) != _shown(gap))
                if prior and not _rests_on(gap, gone):
                    n["unchanged"] += 1
                    continue
                counts, changes = _judge(gap, old, gone, covered_by.get(gap_id))
                for key in counts:
                    n[key] += 1
                for change in changes:
                    event = {**change, "at": at}
                    if change["type"] == "gap" and gap_id in revised:
                        event.update(batch=batch, batch_position=position)
                    _apply(items, event)
                    if not dry_run:
                        events.append(event)
            return events

        if dry_run:
            plan(self._log.entries(), gaps, 0)
        else:
            for start in range(0, max(1, len(gaps)), _GAPS_PER_BATCH):
                self._log.append_batch(lambda history, offset=start: plan(history, gaps[offset : offset + _GAPS_PER_BATCH], offset))
        return n

    def withdrawn(self) -> list[str]:
        return sorted(self._gone(self._log.entries())[0], key=u16)

    def list(self, *, at: str, status: str = "open") -> list[Item]:
        """Gaps, most urgent first. One that rests on withdrawn material is left out from the moment of the withdrawal."""
        items, gone, _ = self._load(at, waits=False)
        now = utc_ms(at) or 0
        out = [
            {**i, "overdue": (utc_ms(i["gap"]["proposed_expiry"]) or 0) <= now}
            for i in items.values() if i["status"] == status and not _rests_on(i["gap"], gone)
        ]
        return sorted(out, key=lambda i: by_priority(i["gap"]))

    def recorded_close(self, *, gap_id: str, decision_digest: str) -> bool:
        return any(e["type"] == "close" and e["gap_id"] == gap_id and e["decision_digest"] == decision_digest for e in self._log.entries())

    def gap_for_review(self, *, gap_id: str, at: str) -> dict[str, Any]:
        """The current visible gap, including an already closed one whose request may be retried."""
        items, gone, _ = self._load(at, waits=False, check_ids={gap_id})
        entry = items.get(gap_id)
        if entry is None or _rests_on(entry["gap"], gone):
            refuse("gap_not_open")
        return entry["gap"]

    def close(self, *, gap_id: str, record_ids: Any, decision: Any, at: str, authority: dict[str, Any] | None = None) -> None:
        """Closing needs released evidence and a human reviewer. The gap's own finding cannot close it."""
        items, gone, _ = self._load(at, check_ids={gap_id})
        item = items.get(gap_id)
        if item is None or item["status"] == "closed":
            refuse("gap_not_open")
        if item.get("closure_status") == "decision_unknown":
            refuse("closure_standing_unknown")
        if not isinstance(record_ids, list) or not record_ids or any(not isinstance(r, str) or r in gone or self._released(r) is not True for r in record_ids):
            refuse("closure_without_released_evidence")
        if all(r in item["gap"]["evidence"]["record_ids"] for r in record_ids):
            refuse("closure_repeats_the_problem")
        if self._authenticate is None and self._simulated is not True:
            refuse("authentication_required")
        subject = closure_subject(item["gap"], record_ids)
        decision = decision_from(self._authenticate, decision, {"purpose": "gap_close", "subject": subject, "at": at})
        ok, reason = decision_allows(decision, kind="review", subject_kind="evidence", subject=subject, at=at)
        if not ok:
            refuse("closure_not_reviewed", reason)
        if decision["decided_by"]["kind"] != "human":
            refuse("closure_not_reviewed", "a person has to decide")

        def still_open(events: Sequence[Mapping[str, Any]]) -> bool:
            """Asked under the lock: another process can close the gap or give it new evidence in the meantime."""
            current_gone, _ = self._gone(events)
            now = _items(events, current_gone, self._standing, check_ids={gap_id}).get(gap_id)
            if now is None or now["status"] == "closed" or _shown(now["gap"]) != _shown(item["gap"]):
                refuse("gap_not_open")
            if now.get("closure_status") == "decision_unknown":
                refuse("closure_standing_unknown")
            if _rests_on(now["gap"], current_gone) or any(r in current_gone or self._released(r) is not True for r in record_ids):
                refuse("closure_without_released_evidence")
            return True

        event = {"type": "close", "gap_id": gap_id, "record_ids": record_ids, "decision_digest": digest(decision)}
        if authority is not None and self._authenticate is not None:
            event["authority"] = authority
        self._log.append({**event, "authenticated": self._authenticate is not None, "at": at}, still_open)


def open_queue(
    *, dir: str | Path, watermark: str | Path, withdrawn: Callable[[], Any] | None, released: Callable[[str], Any] = lambda _: False,
    authenticate: Authenticate | None = None, simulated: bool = False, standing: Standing | None = None,
) -> ResearchQueue:
    """withdrawn: () -> IDs of revoked sources and records.

    released: (record_id) -> does the release store serve it now, so is it in the passages of view()? A record that a
    notice revoked is still in the active release, but it is not served.
    authenticate: checks who made a decision, see decision_from(). Without it no gap can be closed, except with
    simulated=True, which is for tests.
    """
    if not callable(withdrawn):
        refuse("revocation_state_missing")
    return ResearchQueue(Journal(dir=dir, watermark=watermark), withdrawn, released, authenticate, simulated, standing)
