"""From an incident of the alert timeline to the fact record that `explain.py` checks.

Every number is copied from a reading that was known at `known_by`, and that reading is the evidence. A retracted
incident gives a withdrawn record, so nothing can be explained from it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import digest, order
from ..core.times import utc_ms
from .timeline import incidents, stamp

Row = Mapping[str, Any]


def _reading_at(known: Sequence[Row], at: str) -> Row | None:
    """The newest revision of the reading at one time."""
    return max((r for r in known if r["at"] == at), key=lambda r: r["revision"], default=None)


class _Record:
    def __init__(self, rule: Row, quantity: Row, expires_at: str) -> None:
        self.rule, self.unit, self.expires_at = rule, quantity["unit"], expires_at
        self.base = {"unit": quantity["unit"], "decimals": quantity["decimals"]}
        self.fields: dict[str, Any] = {}
        self.evidence: dict[str, Any] = {}

    def cite(self, name: str, as_of: str, stated: Mapping[str, Any]) -> None:
        content = {"readings": {f: {"value": v, "unit": self.unit, "at": as_of} for f, v in stated.items()}}
        self.evidence[name] = {
            "tenant": self.rule["tenant"],
            "subject": self.rule["subject"],
            "content": content,
            "digest": digest(content),
            "as_of": as_of,
            "expires_at": self.expires_at,
        }

    def reading(self, field: str, label: str, series: str, at: str | None, known: Sequence[Row]) -> None:
        r = None if at is None else _reading_at(known, at)
        value, name = None if r is None else r["value"], f"reading.{field}"
        self.fields[field] = {"label": label, "value": value, **self.base, "evidence": name if r else None}
        if value is not None:
            self.fields[field]["series"] = {"name": series, "at": at}
        if r and at:
            self.cite(name, at, {} if value is None else {field: value})

    def level(self, field: str, label: str) -> None:
        self.fields[field] = {"label": label, "value": self.rule[field], **self.base, "evidence": "rule"}


def incident_record(*, rule: Row, readings: Sequence[Row], known_by: str, incident: str, subject_name: str, quantity: Row, max_age_s: int) -> dict[str, Any] | None:
    """quantity: {unit, decimals, labels: {opened, cleared, trigger, clear, series}} names what was measured.

    The record may be shown for `max_age_s` after `known_by`. After that it has to be built again, so that a later
    correction is not missed for longer. None when the incident was not known at `known_by`.
    """
    cut = utc_ms(known_by) or 0
    known = [r for r in readings if (utc_ms(r["known_at"]) or 0) <= cut]
    found = next((i for i in incidents(rule, known) if i["id"] == incident), None) if known else None
    if found is None:
        return None
    entries, labels = found["entries"], quantity["labels"]

    def time_of(event: str | None) -> str | None:
        return next((e["at"] for e in reversed(entries) if e["event"] == event and e["entry"] != "retracted"), None)

    first = min((e["at"] for e in entries), key=order, default=None)
    record = _Record(rule, quantity, stamp(cut + max_age_s * 1000))
    record.reading("opened", labels["opened"], labels["series"], time_of(found["opened_by"]) or first, known)
    record.level("trigger", labels["trigger"])
    if found["status"] == "cleared":
        record.reading("cleared", labels["cleared"], labels["series"], time_of(found["cleared_by"]), known)
        record.level("clear", labels["clear"])
    record.cite("rule", record.fields["opened"].get("series", {}).get("at", first), {"trigger": rule["trigger"], "clear": rule["clear"]})
    head = {"schema": "dsi.fact-record/1", "tenant": rule["tenant"], "subject": rule["subject"], "subject_name": subject_name, "as_of": known_by}
    status = "withdrawn" if found["status"] == "retracted" else "current"
    return {
        **head,
        "status": status,
        "incident": {"id": found["id"], "status": found["status"], "entries_digest": digest(entries)},
        "fields": record.fields,
        "evidence": record.evidence,
    }
