"""Notices about ledger entries, sent only to inert sinks in memory. Nothing here can reach a person, a queue or a network.

A lost acknowledgement leaves the notice `unresolved`. It is never counted as delivered or as failed, and a retry
uses the same key.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import digest

STATES = ("delivered", "rejected", "unresolved", "pending")
_KINDS = {"recorded": "alert", "amended": "update", "retracted": "correction"}
Outbox = dict[str, dict[str, Any]]


class InertSink:
    """script: one result for each attempt, and the last one repeats.

    "ack", "reject", "lost_ack" (received, but no answer) or "drop" (not received).
    """

    __slots__ = ("_received", "_script", "attempts")

    def __init__(self, script: Sequence[str] = ("ack",)) -> None:
        self._script, self.attempts = tuple(script), 0
        self._received: dict[str, Any] = {}

    def receive(self, key: str, notice: Mapping[str, Any]) -> str | None:
        result = self._script[min(self.attempts, len(self._script) - 1)]
        self.attempts += 1
        if result in ("reject", "drop"):
            return "reject" if result == "reject" else None
        self._received[key] = notice  # same key, same notice: received once
        return "ack" if result == "ack" else None

    def received(self) -> list[Any]:
        return list(self._received.values())


def notice_key(rule: Mapping[str, Any], entry: Mapping[str, Any]) -> str:
    """One key for each ledger entry: an alert that is raised again after a correction is a new notice."""
    of = entry.get("of") or digest(entry["detail"])
    return digest([rule["tenant"], rule["subject"], rule["id"], entry["entry"], entry["event"], entry["known_at"], of])


def _send(row: dict[str, Any], sink: InertSink, key: str, max_attempts: int) -> None:
    while row["state"] in ("pending", "unresolved") and row["attempts"] < max_attempts:
        row["attempts"] += 1
        answer = sink.receive(key, row["notice"])
        if answer == "ack":
            row["state"] = "delivered"
        else:  # a later refusal does not undo an attempt without an answer
            row["state"] = "rejected" if answer == "reject" and row["state"] == "pending" else "unresolved"


def deliver(rule: Mapping[str, Any], entries: Sequence[Mapping[str, Any]], sink: InertSink, *, outbox: Outbox | None = None, max_attempts: int = 3) -> Outbox:
    """Sends each entry once. The outbox maps a key to {notice, state, attempts}."""
    if type(sink) is not InertSink:
        raise TypeError("only an inert sink is allowed")
    box: Outbox = {} if outbox is None else outbox
    for n, e in enumerate(entries):
        key = notice_key(rule, e)
        notice = {"key": key, "kind": _KINDS[e["entry"]], "event": e["event"], "rule": rule["id"], "tenant": rule["tenant"]}
        row = box.setdefault(key, {"notice": notice, "state": "pending", "attempts": 0})
        # Once something newer about this event was sent, an old notice would arrive out of order. It stays as it is.
        newer = (x for x in entries[n + 1 :] if x["event"] == e["event"] and x["known_at"] != e["known_at"])
        if not any(box.get(notice_key(rule, x), {}).get("attempts", 0) > 0 for x in newer):
            _send(row, sink, key, max_attempts)
    return box


def delivery_summary(outbox: Outbox) -> dict[str, Any]:
    n = Counter(row["state"] for row in outbox.values())
    return {**{s: n[s] for s in STATES}, "total": len(outbox), "complete": n["delivered"] == len(outbox)}
