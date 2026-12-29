"""Admit a bounded synthetic Rust shadow observation for one specialist task.

The host supplies the expected digest from its replay. Shadow evidence may stop
an answer but cannot support a chain claim or enter a tool's receipt as a fact.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ...core.canonical import canonical, digest, loads
from ...core.errors import fail
from ...core.kit import has_exactly, is_digest, is_int
from ...core.times import utc_ms

Json = dict[str, Any]
_REPLAY = ("schema", "synthetic", "family", "seed", "input_digest", "monitor", "classifier", "comparison")
_MONITOR = ("schema", "network", "subject", "at", "coverage", "feed_groups", "node_groups", "advancing_groups",
            "chain_progress", "shared_failure_groups", "feeds", "nodes", "removals", "unresolved", "refusals",
            "rhythms_digest", "replay_digest", "availability_digest")
_EVIDENCE = ("id", "digest", "event_at", "collected_at", "known_at")
_SOURCE = ("source", "upstream", "status", "last", "progress")
_STATUS = ("reporting", "no_activity", "missing_observation", "stale_report", "silent", "not_judged")
_NEEDED = ("fresh_independent_feed_observations", "independent_current_chain_heads", "verified_hash_linked_replay", "more_complete_replay")
_COMPARISONS = ("same_availability_signal", "different_availability_signal", "no_classifier_verdict")


def _named(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 256 and all(c.isprintable() for c in value)


def _count(value: Any, maximum: int) -> bool:
    return is_int(value, 0) and value <= maximum


def _evidence(value: Any, at: int) -> bool:
    if not has_exactly(value, _EVIDENCE) or not _named(value["id"]) or not is_digest(value["digest"]):
        return False
    event, collected, known = (utc_ms(value[k]) for k in _EVIDENCE[2:])
    return event is not None and collected is not None and known is not None and event <= at and collected <= known <= at


def _monitor_valid(monitor: Any, at: int) -> bool:
    if not has_exactly(monitor, _MONITOR) or monitor["schema"] != "dsi.availability-shadow/1":
        return False
    if not all(is_digest(monitor[x]) for x in ("rhythms_digest", "replay_digest", "availability_digest")):
        return False
    if monitor["coverage"] not in ("covered", "degraded", "dark", "insufficient_quorum"):
        return False
    if monitor["chain_progress"] not in ("progress_observed", "progress_unconfirmed", "insufficient_quorum"):
        return False
    if not all(isinstance(monitor[x], list) and len(monitor[x]) <= 32 for x in ("feeds", "nodes", "removals", "shared_failure_groups", "unresolved")):
        return False
    if not all(_count(monitor[x], 32) for x in ("feed_groups", "node_groups", "advancing_groups")):
        return False
    if not all(x in _NEEDED for x in monitor["unresolved"]):
        return False
    refusals = monitor["refusals"]
    if not isinstance(refusals, Mapping) or len(refusals) > 32 or not all(_named(k) and is_int(n, 1) for k, n in refusals.items()):
        return False
    for group in monitor["shared_failure_groups"]:
        if not isinstance(group, list) or not 2 <= len(group) <= 32 or not all(_named(x) for x in group):
            return False
    for source in [*monitor["feeds"], *monitor["nodes"]]:
        if not has_exactly(source, _SOURCE) or source["status"] not in _STATUS or not _named(source["source"]):
            return False
        if source["upstream"] is not None and not _named(source["upstream"]):
            return False
        if any(source[k] is not None and not _evidence(source[k], at) for k in ("last", "progress")):
            return False
    for kind in ("feeds", "nodes"):
        if len({s["source"] for s in monitor[kind]}) != len(monitor[kind]):
            return False
    working = sum(s["status"] in ("reporting", "no_activity") and s["last"] is not None for s in monitor["feeds"])
    responding = sum(s["status"] in ("reporting", "stale_report") and s["last"] is not None for s in monitor["nodes"])
    advancing = sum(s["status"] == "reporting" and s["progress"] is not None for s in monitor["nodes"])
    if monitor["feed_groups"] > working or monitor["node_groups"] > responding or monitor["advancing_groups"] > min(advancing, monitor["node_groups"]):
        return False
    for removal in monitor["removals"]:
        if not has_exactly(removal, ("block", "status", "groups", "evidence")) or not _named(removal["block"]):
            return False
        if removal["status"] not in ("evidence_requested", "corroborated_report", "conflicting_reports") or not _count(removal["groups"], 32):
            return False
        evidence = removal["evidence"]
        if not isinstance(evidence, list) or not 1 <= len(evidence) <= 32 or not all(_evidence(e, at) for e in evidence):
            return False
        if removal["groups"] > len(evidence) or (removal["status"] == "corroborated_report" and removal["groups"] < 2):
            return False
    return True


@dataclass(frozen=True, slots=True)
class ShadowObservation:
    """Immutable replay bytes pinned to an exact task and monitored subject."""

    replay: str
    expected_digest: str
    task_digest: str
    subject: str

    def for_task(self, task: Mapping[str, Any]) -> Json:
        if digest(task) != self.task_digest:
            fail("refused", "shadow_for_another_task")
        if len(self.replay.encode()) > 1 << 20:
            fail("refused", "shadow_observation_too_large")
        try:
            value = loads(self.replay)
        except ValueError:
            fail("drift", "shadow_replay_altered")
        if digest(value) != self.expected_digest:
            fail("drift", "shadow_replay_altered")
        if not has_exactly(value, _REPLAY) or value["schema"] != "dsi.synthetic-shadow-replay/1" or value["synthetic"] is not True:
            fail("refused", "shadow_replay_unsupported")
        at = utc_ms(task["as_of"])
        monitor = value["monitor"]
        if at is None or not _monitor_valid(monitor, at):
            fail("refused", "shadow_observation_malformed")
        parts = self.subject.split("|") if _named(self.subject) else []
        if (len(parts) != 3 or not all(_named(x) for x in parts) or monitor["subject"] != self.subject or monitor["network"] != parts[0]
            or task["subject"]["chain_ids"] != [parts[0]] or utc_ms(monitor["at"]) != at or task["classification"] != "public"
            or (task["profile"], task["family"]) != ("cross-chain-reasoning", "finality-state")):
            fail("refused", "shadow_scope_mismatch")
        classifier = value["classifier"]
        if (not _named(value["family"]) or not _count(value["seed"], (1 << 32) - 1) or not is_digest(value["input_digest"])
            or value["comparison"] not in _COMPARISONS or not has_exactly(classifier, ("digest", "findings")) or not is_digest(classifier["digest"])
            or not isinstance(classifier["findings"], list) or len(classifier["findings"]) > 32 or not all(_named(x) for x in classifier["findings"])):
            fail("refused", "shadow_observation_malformed")
        doubts = {
            "shadow_feed_coverage_incomplete": monitor["coverage"] != "covered" or monitor["feed_groups"] < 2,
            "shadow_chain_progress_unconfirmed": monitor["chain_progress"] != "progress_observed" or monitor["advancing_groups"] < 2,
            "shadow_reorganization_unverified": bool(monitor["removals"]),
            "shadow_classifier_uncertain": value["comparison"] != "same_availability_signal",
            "shadow_evidence_needed": bool(monitor["unresolved"] or monitor["refusals"]),
        }
        explanations = {
            "shadow_feed_coverage_incomplete": "The synthetic replay shows incomplete feed coverage. Fresh independent readings are needed.",
            "shadow_chain_progress_unconfirmed": "Current chain progress is unconfirmed in this replay. Independent current heads are needed.",
            "shadow_reorganization_unverified": (
                "The replay contains a reported block removal. A verified hash-linked replay is needed to establish a reorganization."
            ),
            "shadow_classifier_uncertain": "The availability monitor and the classifier do not establish the same signal at this cutoff.",
            "shadow_evidence_needed": "The replay records unresolved evidence requirements.",
        }
        reasons = [reason for reason, holds in doubts.items() if holds]
        return {"input_digest": self.expected_digest, "replay": value, "uncertainty": reasons, "explanations": [explanations[r] for r in reasons]}


def admit_shadow(replay: Mapping[str, Any], *, expected_digest: str, task: Mapping[str, Any], subject: str) -> ShadowObservation:
    """Bind host-pinned output from the synthetic Rust replay to this exact public task."""
    if not is_digest(expected_digest) or digest(replay) != expected_digest:
        fail("drift", "shadow_replay_altered")
    text = canonical(replay)
    if len(text.encode()) > 1 << 20:
        fail("refused", "shadow_observation_too_large")
    admitted = ShadowObservation(text, expected_digest, digest(task), subject)
    admitted.for_task(task)
    return admitted
