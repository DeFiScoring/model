"""Engineering memory: two separate stores. Attempts are unverified. Experience was reproduced and approved.

lookup() reads experience only. Attempts have their own call and are always marked unverified.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..core.canonical import digest, u16
from ..core.errors import fail, refuse
from ..core.journal import Journal
from ..core.kit import Authenticate, is_int, trim
from ..core.times import iso, utc_ms
from .admission import admit_experience, check_attempt, is_sha, node_of, now_excluded
from .standing import Standing, decision_status

_HEX = re.compile(r"(?:sha256:)?([0-9a-f]{64}|[0-9a-f]{40})", re.ASCII | re.IGNORECASE)
_REVISION = re.compile(r"@[0-9a-f]{40}\Z", re.ASCII | re.IGNORECASE)
_MADE = ("patch_digest", "fixture_digest", "post_fix_sha", "subject_digest")


def _plain(id: str) -> str:
    """One digest or commit has one spelling here: lower case and without "sha256:". Spaces around an ID never count."""
    s = trim(id)
    m = _HEX.fullmatch(s)
    return node_of(m[1].lower() if m else _REVISION.sub(lambda r: r[0].lower(), s))


def _unique(ids: Sequence[str | None]) -> list[str]:
    return list(dict.fromkeys(i for i in ids if i))


def _cited(x: dict[str, Any]) -> list[str]:
    out = []
    for c in x["body"].get("citations") or []:
        document = c["kind"] == "document"
        out += [c["source_id"], c["object_digest"], c["text_digest"]] if document else [f"{c['repo']}@{c['commit']}", c["span_sha256"]]
    return out


def _stated(x: dict[str, Any], body: dict[str, Any]) -> list[str | None]:
    """What an entry or an attempt states about its origin: the task, the symptom, the commits, the patch and the fixture."""
    commits = [name for k in ("pre_fix_sha", "post_fix_sha") if (sha := body.get(k)) for name in (sha, f"{x['repo']}@{sha}")]
    return [f"task:{x['task_id']}", *(body.get(k) for k in ("fingerprint", "patch_digest", "fixture_digest", "subject_digest")), *commits]


def _inputs_of(e: dict[str, Any]) -> list[str]:
    """Everything that an entry rests on. Withdrawing any of it ends the entry."""
    x = e["experience"]
    tries = [node_of(a) for a in x["body"].get("failed_attempts") or []]
    return _unique([*map(node_of, x["parents"]), *e["receipt_digests"], e["decision_digest"], *_cited(x), *_stated(x, x["body"]), *tries])


def _known_at(e: dict[str, Any]) -> int:
    """When an entry became known: the day it was written down, or its stated admission date when that is later."""
    return max(utc_ms(t) or 0 for t in (e["at"], e.get("logged_at")))


def _until(note: dict[str, Any], now: int) -> bool:
    return (utc_ms(note["at"]) or 0) <= now


@dataclass(frozen=True, slots=True)
class _State:
    entries: dict[str, dict[str, Any]]
    notes: list[dict[str, Any]]
    sequence: int
    changed: dict[str, list[str]]
    gone: frozenset[str]
    attempted: frozenset[str]
    attempt_events: list[dict[str, Any]]
    impact: Any

    def live(self, node: str) -> bool:
        return node not in self.gone and self.impact.is_live(node)


def _statuses_at(state: _State, now: int) -> dict[str, str]:
    """Status of every entry as it was at one time. An entry that builds on a changed one has to be proven again."""
    out = {n["id"]: "reverted" for n in state.notes if n["type"] == "revert" and _until(n, now)}
    children: dict[str, list[str]] = {}
    for e in state.entries.values():
        x = e["experience"]
        if x["supersedes"] is not None and _known_at(e) <= now:
            out.setdefault(x["supersedes"], "superseded")
        for p in x["parents"]:
            # A correction may name the entry that it replaces. That one alone does not count against it.
            if p != x["supersedes"]:
                children.setdefault(p, []).append(x["id"])
    queue = list(out)
    while queue:
        for c in children.get(queue.pop(), ()):
            if c not in out:
                out[c] = "parent_changed"
                queue.append(c)
    for id, e in state.entries.items():
        if id not in out:
            out[id] = "review_expired" if (utc_ms(e["experience"]["review_expires_at"]) or 0) <= now else "current"
    return out


def _answer_of(state: _State, attempts: Sequence[dict[str, Any]], task: Any) -> set[str]:
    """Everything that holds the answer to a replayed task: its own entries and attempts, and all that replaced or was derived from them."""
    task_id, base_sha = (task.get("task_id"), task.get("base_sha")) if isinstance(task, dict) else (None, None)
    if not isinstance(task_id, str) or not task_id or not is_sha(base_sha):
        fail("usage", "replay_task_malformed", "task_id and base_sha")
    items: list[tuple[bool, list[Any], list[Any]]] = []
    for e in state.entries.values():
        x, body = e["experience"], e["experience"]["body"]
        made = [body.get(k) for k in _MADE]
        own = x["task_id"] == task_id or body.get("pre_fix_sha") == base_sha
        rests_on = [x["supersedes"], *x["parents"], *(body.get("failed_attempts") or []), *made]
        items.append((own, rests_on, [x["id"], *e["receipt_digests"], e["decision_digest"], *made]))
    for a in attempts:
        own = a["task_id"] == task_id or a["pre_fix_sha"] == base_sha
        items.append((own, [*a["parents"], a["receipt_digest"], a["patch_digest"]], [a["id"], a["receipt_digest"], a["patch_digest"]]))
    # A receipt or a patch of the answer leads to it as well as its ID does.
    followers: dict[str, list[list[str]]] = {}
    out, queue = {f"task:{task_id}"}, [f"task:{task_id}"]

    def take(gives: list[Any]) -> None:
        for node in map(node_of, _unique(gives)):
            if node not in out:
                out.add(node)
                queue.append(node)

    for _, rests_on, gives in items:
        for p in _unique(rests_on):
            followers.setdefault(node_of(p), []).append(gives)
    for own, _, gives in items:
        if own:
            take(gives)
    while queue:
        for gives in followers.pop(queue.pop(), ()):
            take(gives)
    return out


class Memory:
    """See open_memory()."""

    def __init__(
        self, *, tried: Journal, proven: Journal, impact: Any, revocations: Any, exclusion: Any, authenticate: Authenticate | None,
        simulated: bool, now: Callable[[], float], standing: Standing | None,
    ) -> None:
        self._tried, self._proven, self._impact, self._revocations = tried, proven, impact, revocations
        self._exclusion, self._authenticate, self._simulated, self._clock = exclusion, authenticate, simulated, now
        self._standing = standing

    def _load(self) -> _State:
        """Loads the verified store, applies current revocations and registers every entry in the impact map."""
        events = self._proven.entries()
        now = self._revocations() if callable(self._revocations) else None
        withdrawn = now.get("withdrawn") if isinstance(now, dict) else None
        if not isinstance(now, dict) or not is_int(now.get("sequence")) or not isinstance(withdrawn, list) or not all(isinstance(w, str) for w in withdrawn):
            refuse("revocation_state_missing")
        # Entries and withdrawals carry the notice sequence they were made under. An older state than that is a rollback.
        if any(e.get("revocation_sequence", 0) > now["sequence"] for e in events):
            refuse("stale_revocation_state")
        entries = {e["experience"]["id"]: e for e in events if e["type"] == "admit"}
        notes = [e for e in events if e["type"] != "admit"]
        attempt_events = self._tried.entries()
        attempts = [e["attempt"] for e in attempt_events]
        impact = self._impact
        for a in attempts:
            impact.register(id=node_of(a["id"]), kind="memory", parents=_unique([*map(node_of, a["parents"]), a["receipt_digest"], *_stated(a, a)]))
        for e in entries.values():
            impact.register(id=node_of(e["experience"]["id"]), kind="memory", parents=_inputs_of(e))
        ended = [_plain(i) for i in (*withdrawn, *(n["input"] for n in notes if n["type"] == "withdraw"))]
        changed = impact.withdraw(list(dict.fromkeys(ended)))
        gone = frozenset(impact.withdrawn())
        return _State(entries, notes, now["sequence"], changed, gone, frozenset(a["id"] for a in attempts), attempt_events, impact)

    def _decisions(self, state: _State, now: int) -> tuple[dict[str, str], list[str]]:
        cache: dict[str, str] = {}
        affected: dict[str, list[str]] = {"decision_unknown": [], "decision_withdrawn": []}
        for e in state.entries.values():
            if e.get("authenticated") is not True or _known_at(e) > now:
                continue
            subject = {"schema": "dsi.experience-subject.v1", "experience": digest(e["experience"]), "receipts": e["receipt_digests"]}
            status = decision_status(e.get("authority"), self._standing, operation="experience_admit", audience="memory", subject=subject, cache=cache)
            if status != "current":
                affected[status].append(e["decision_digest"])
        return ({node: status for status, decisions in affected.items() for node in self._impact.affected(decisions)}, affected["decision_withdrawn"])

    def _answers(self, state: _State, replay: Any) -> set[str]:
        return _answer_of(state, [e["attempt"] for e in state.attempt_events], replay) if replay else set()

    def record_attempt(self, attempt: dict[str, Any]) -> dict[str, str]:
        check_attempt(attempt, self._exclusion)

        def is_new(events: list[Any]) -> bool:
            old = next((e for e in events if e["attempt"]["id"] == attempt["id"]), None)
            if old and digest(old["attempt"]) != digest(attempt):
                refuse("attempt_changed", "attempts are append-only")
            return old is None

        added = self._tried.append({"attempt": attempt, "logged_at": iso(self._clock())}, is_new)
        return {"status": "duplicate"} if added is None else {"status": "recorded", "trust": "unverified"}

    def attempts(self, *, fingerprint: str, as_of: str, replay: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Earlier tries with this symptom. They are leads, never evidence."""
        now, state = utc_ms(as_of), self._load()
        if now is None:
            fail("usage", "as_of_required")
        answers, out = self._answers(state, replay), []
        for e in state.attempt_events:
            a = e["attempt"]
            node, times = node_of(a["id"]), (utc_ms(a["recorded_at"]), utc_ms(e.get("logged_at")))
            known = all(t is not None and t <= now for t in times)
            if known and node not in answers and a["fingerprint"] == fingerprint and state.live(node) and not now_excluded(a, self._exclusion):
                out.append({**a, "trust": "unverified"})
        return out

    def admit(
        self, *, experience: dict[str, Any], receipts: Sequence[dict[str, Any]] = (), decision: Any, at: str,
        authority: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        ok = admit_experience(
            experience=experience, receipts=receipts, decision=decision, exclusion=self._exclusion, authenticate=self._authenticate,
            simulated=self._simulated, at=at,
        )
        state = self._load()

        def is_new(events: list[Any]) -> bool:
            admitted = [e for e in events if e["type"] == "admit"]
            # A simulated entry could block or supersede a signed one, so one store never holds both.
            if any((e.get("authenticated") is True) != ok["authenticated"] for e in admitted):
                refuse("mixed_store", "simulated and signed entries need separate stores")
            have = next((e for e in admitted if e["experience"]["id"] == experience["id"]), None)
            if have and digest(have["experience"]) != digest(experience):
                refuse("experience_changed", "a correction needs a new entry that supersedes the old one")
            if have and authority is not None and have.get("authority") != authority:
                refuse("experience_reapproval_needs_new_entry")
            return have is None

        if not is_new(self._proven.entries()):
            return {"status": "duplicate"}
        if experience["supersedes"] is not None and experience["supersedes"] not in state.entries:
            refuse("supersedes_unknown_entry")
        tries = experience["body"].get("failed_attempts") or []
        if any(a not in state.attempted for a in tries):
            refuse("unknown_attempt")
        rests_on = [node_of(experience["id"]), *_inputs_of(ok)]
        if any(p in state.gone for p in rests_on) or any(not state.live(node_of(a)) for a in tries):
            refuse("input_withdrawn")
        event = {"type": "admit", "at": at, "logged_at": iso(self._clock()), "revocation_sequence": state.sequence, **ok}
        if authority is not None and ok["authenticated"]:
            event["authority"] = authority
        # Asked again under the lock, because another process can add the same ID in the meantime.
        added = self._proven.append(event, is_new)
        self._load()
        return {"status": "duplicate" if added is None else "admitted"}

    def recorded_decision(self, *, id: str, decision_digest: str) -> bool:
        """Reconcile a finished journal effect without reading actionable advice or asking standing before finish."""
        return any(e["type"] == "admit" and e["experience"]["id"] == id and e["decision_digest"] == decision_digest for e in self._proven.entries())

    def revert(self, *, id: str, reverted_by: str, reason: str, at: str) -> None:
        """A merge was undone. The entry stays as history, because the reason is itself a lesson."""
        state = self._load()
        if id not in state.entries or not is_sha(reverted_by) or not reason or utc_ms(at) is None:
            refuse("memory_malformed", "revert")
        self._proven.append({"type": "revert", "id": id, "reverted_by": reverted_by, "reason": reason, "at": at, "revocation_sequence": state.sequence})

    def withdraw(self, *, input: str, reason: str, at: str) -> dict[str, Any]:
        """Withdraws one input by its ID and returns what became unusable.

        input: a record, a source, a receipt, a patch, a fixture, a commit (alone or as repo@sha), "task:" and a task ID, a
        fingerprint, an attempt or a whole entry. known is False when nothing here uses it yet. It is then kept for later entries.
        """
        state = self._load()
        if not isinstance(input, str) or not input or not reason or utc_ms(at) is None:
            refuse("memory_malformed", "withdrawal")
        target = _plain(input)
        own = {node_of(i) for i in (*state.entries, *state.attempted)}
        known = target in own or len(self._impact.affected([target])) > 0
        self._proven.append({"type": "withdraw", "input": target, "reason": reason, "at": at, "revocation_sequence": state.sequence})
        return {**self._load().changed, "known": known}

    def entries(self, *, as_of: str) -> list[dict[str, Any]]:
        """Every entry with its status and the revision that it comes from. history.py compares this with Git."""
        now, state = utc_ms(as_of), self._load()
        if now is None:
            fail("usage", "as_of_required")
        statuses, (decisions, _), out = _statuses_at(state, now), self._decisions(state, now), []
        for id, e in state.entries.items():
            if _known_at(e) > now:
                continue
            x, body = e["experience"], e["experience"]["body"]
            out.append({
                "id": id, "kind": x["kind"], "repo": x["repo"], "parents": x["parents"], "supersedes": x["supersedes"],
                "base": body.get("pre_fix_sha"), "revision": body.get("post_fix_sha"), "argv": (body.get("test") or {}).get("argv") or [],
                "status": self._entry_status(id, statuses, decisions, state),
            })
        return sorted(out, key=lambda e: u16(e["id"]))

    @staticmethod
    def _entry_status(id: str, statuses: dict[str, str], decisions: dict[str, str], state: _State) -> str:
        node = node_of(id)
        if not state.live(node):
            return "decision_withdrawn" if decisions.get(node) == "decision_withdrawn" else "withdrawn"
        standing = decisions.get(node, "current")
        return standing if statuses[id] == "current" or standing == "decision_withdrawn" else statuses[id]

    def plan_statuses(self, ids: Sequence[str], *, as_of: str) -> dict[str, str]:
        """One standing view for all the IDs in a pending plan, without reading or returning their text."""
        now = utc_ms(as_of)
        if now is None:
            fail("usage", "as_of_required")
        state = self._load()
        statuses, (decisions, _) = _statuses_at(state, now), self._decisions(state, now)
        out = {}
        for id in ids:
            entry = state.entries.get(id)
            if entry is None or _known_at(entry) > now:
                continue
            status = self._entry_status(id, statuses, decisions, state)
            if status == "current":
                experience = entry["experience"]
                if (utc_ms(experience["valid_from"]) or 0) > now or now_excluded(experience, self._exclusion):
                    status = "withheld"
                elif entry.get("authenticated") is not True:
                    status = "not_authenticated"
            out[id] = status
        return out

    def refresh(self) -> dict[str, list[str]]:
        """Applies new revocations to everything derived and returns the memories and plans that changed."""
        state = self._load()
        _, roots = self._decisions(state, int(self._clock()))
        # A temporary outage is withheld in advice and plans but is never entered as a permanent withdrawal.
        changed = self._impact.withdraw(roots)
        return {kind: sorted(set(ids) | set(changed[kind]), key=u16) for kind, ids in state.changed.items()}

    def lookup(
        self, *, as_of: str, fingerprint: str | None = None, kind: str | None = None, repo: str | None = None,
        environment: dict[str, Any] | None = None, replay: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """hits are current experience. history holds superseded, reverted and expired entries, and those built on one of them.
        Nothing from history may be applied. One symptom can have several causes. Then ambiguous is True, and the caller has to
        tell them apart.

        replay: {task_id, base_sha} asks as of the past. The entry that holds the answer to that task is left out.
        """
        now = utc_ms(as_of)
        if now is None:
            fail("usage", "as_of_required")
        loaded = self._load()
        answers = self._answers(loaded, replay)
        entries = {id: e for id, e in loaded.entries.items() if node_of(id) not in answers}
        state = replace(loaded, entries=entries)
        statuses = _statuses_at(state, now)
        decisions, _ = self._decisions(loaded, now)
        reverts: dict[str, dict[str, Any]] = {}
        for n in state.notes:
            if n["type"] == "revert" and _until(n, now):
                reverts.setdefault(n["id"], n)
        env, hits, history, withheld = None if environment is None else digest(environment), [], [], 0
        for id in sorted(entries, key=u16):
            e = entries[id]
            x, body = e["experience"], e["experience"]["body"]
            if any(want is not None and have != want for want, have in ((fingerprint, body.get("fingerprint")), (kind, x["kind"]), (repo, x["repo"]))):
                continue
            # Later knowledge is not mentioned, because even its existence is a hint.
            if _known_at(e) > now or (utc_ms(x["valid_from"]) or 0) > now:
                continue
            if not state.live(node_of(id)) or now_excluded(x, self._exclusion):
                withheld += 1
                continue
            signed, note = e.get("authenticated") is True, reverts.get(id)
            standing = decisions.get(node_of(id), "current")
            # Unbound legacy rows remain readable for private audit. They never enter advice or replay.
            if standing != "current" and (standing == "decision_withdrawn" or e.get("authority") is not None or replay):
                withheld += 1
                continue
            shown = {
                "id": id, "node": node_of(id), "kind": x["kind"], "status": statuses[id], "trust": "reviewed" if signed else "simulated",
                "authenticated": signed, "admitted_at": e["at"], "scope": x["scope"], "counterevidence": x["counterevidence"], "body": body,
                "receipt_digests": e["receipt_digests"], "decision_digest": e["decision_digest"],
                "environment_matches": None if env is None or x["kind"] != "repair" else env == digest(body["environment"]),
            }
            if signed or standing != "current":
                shown["decision_status"] = standing
            if note:
                shown["reverted"] = {"by": note["reverted_by"], "reason": note["reason"]}
            (hits if statuses[id] == "current" else history).append(shown)
        causes = {h["body"]["cause"]["id"] for h in hits if h["kind"] == "repair"}
        return {"hits": hits, "history": history, "withheld": withheld, "ambiguous": len(causes) > 1, "revocation_sequence": state.sequence}


def open_memory(
    *, attempts: str | Path, verified: str | Path, watermarks: str | Path, impact: Any, revocations: Callable[[], Any] | None, exclusion: Any,
    authenticate: Authenticate | None = None, simulated: bool = False, faults: Callable[[str], None] = lambda _: None,
    now: Callable[[], float] = lambda: time.time() * 1000, standing: Standing | None = None,
) -> Memory:
    """attempts, verified: directories, store_dir("attempts") and store_dir("verified") in use. watermarks: a directory outside both.

    impact: the shared map from knowledge/release/impact.py.
    now: the clock that dates entries and attempts. Both count from the day they were written down, whatever date they state.
    authenticate: checks who made a decision, see decision_from(). Without it the store can be read, and admits nothing.
    simulated: True admits without the check, for tests. Such an entry has the trust "simulated" and is never advice.
    revocations: {sequence, withdrawn}, read from the release store on every call. Without it, nothing is returned.
    """
    if os.path.abspath(attempts) == os.path.abspath(verified):
        fail("usage", "stores_must_be_separate")
    marks = Path(watermarks)
    return Memory(
        tried=Journal(dir=attempts, watermark=marks / "attempts.json", faults=faults),
        proven=Journal(dir=verified, watermark=marks / "verified.json", faults=faults),
        impact=impact, revocations=revocations, exclusion=exclusion, authenticate=authenticate, simulated=simulated, now=now, standing=standing,
    )


def revocations_of(store: Any) -> Callable[[], dict[str, Any]]:
    """The revocation state of a release store, in the form that open_memory() reads."""

    def read() -> dict[str, Any]:
        notice = store.status()["notice"]
        return {"sequence": notice["sequence"] if notice else None, "withdrawn": list(store.revoked())}

    return read
