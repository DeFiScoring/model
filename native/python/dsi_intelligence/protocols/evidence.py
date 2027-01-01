"""Resolve a passage against a pinned release, admitted observations and offline chain replay."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from ..assistant.retrieval import release_id
from ..core.canonical import digest, sha256
from ..core.errors import refuse
from ..core.kit import is_digest, is_int
from ..core.times import utc_ms
from ._values import is_id, is_label, is_network
from .graph_build import _groups

Json = dict[str, Any]


@dataclass(frozen=True)
class Deployment:
    chain_id: str
    protocol: str
    version: str
    deployment: str


@dataclass(frozen=True)
class Observation:
    """An admitted deployment/observation record, loaded by the operator's provenance port."""

    release: str
    record: str
    passage_digest: str
    identity: Deployment
    observed_at: str
    known_at: str
    evidence_digest: str
    block: tuple[int, str] | None = None
    relation_digest: str | None = None
    locator: str | None = None


@dataclass(frozen=True)
class ReplayPoint:
    """Canonical block and finality proven by the replay port at the requested knowledge cutoff."""

    chain_id: str
    position: int
    hash: str
    parent_hash: str | None
    effective_at: str
    known_at: str
    finality: str
    evidence_digest: str
    cutoff: str


class Release(Protocol):
    def view(self, *, purpose: str, audience: str, use: str = "rag") -> Mapping[str, Any]: ...

    def recheck(self, view: Mapping[str, Any], ids: Sequence[str]) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class ResolvedEvidence:
    identity: Deployment
    observed_at: str
    known_at: str
    finality: str | None
    origin: str
    release: str
    classification: str
    block: ReplayPoint | None
    provenance_digest: str

    def profile_metadata(self) -> Json:
        """The verified metadata shape accepted by the existing specialist profile."""
        identity = self.identity
        return {"chain_id": identity.chain_id, "protocol": identity.protocol, "version": identity.version,
                "deployment": identity.deployment, "observed_at": self.observed_at, "known_at": self.known_at,
                "finality": self.finality, "upstream_group": self.origin}


def _time(value: str) -> int:
    result = utc_ms(value)
    return result if result is not None else refuse("observation_time_unknown")


class EvidenceResolver:
    """The ports are trusted readers of admitted records and replay, never maps from a task or model reply.

    The release is snapshotted for one audience and purpose. A revocation, release switch, or
    notice change invalidates the resolver, including past queries. The caller can reopen a
    permitted historical generation if its release service supports that.
    """

    def __init__(
        self, *, store: Release, release: str, purpose: str, audience: str, use: str = "rag",
        observations: Callable[[str, str, str | None], Sequence[Observation]],
        replay: Callable[[str, int, str], ReplayPoint | None],
        provider: Callable[[str, str], str | None],
    ) -> None:
        view = store.view(purpose=purpose, audience=audience, use=use)
        if release_id(view["release"]) != release:
            refuse("release_identity_mismatch")
        self.release = release
        self._store, self._view = store, deepcopy(dict(view))
        self._passages = {p["id"]: p for p in self._view["passages"]}
        self._replacements: dict[str, int] = {}
        for passage in (*self._view["passages"], *self._view["hidden"]):
            for old in passage.get("supersedes", ()):
                since = _time(passage["valid_from"])
                self._replacements[old] = min(self._replacements.get(old, since), since)
        self._observations, self._replay, self._provider = observations, replay, provider

    def assert_current(self) -> None:
        if self._store.recheck(self._view, ())["same_state"] is not True:
            refuse("release_changed")

    def _origin(self, record: str, known_at: str, cutoff: int) -> str:
        # Keep visible lineage bridges, even when they are not cited in this question.
        every = []
        usable = set()
        for passage in self._passages.values():
            if _time(passage["valid_from"]) > cutoff:
                continue
            lineage = passage.get("lineage")
            if not isinstance(lineage, list) or not lineage or not all(is_id(i) for i in lineage):
                continue
            mapped = [self._provider(i, known_at) for i in lineage]
            if all(is_id(i) for i in mapped):
                usable.add(passage["id"])
            # Unknown identifiers can join two proven origins, but cannot create a usable origin.
            keys = [*(f"lineage.{digest(i)}" for i in lineage), *(f"provider.{digest(i)}" for i in mapped if is_id(i))]
            every.append({**passage, "lineage": keys})
        if record not in usable:
            refuse("upstream_origin_unknown")
        return _groups(every, ())[record]

    def _admitted(
        self, record: str, citation: Mapping[str, Any], text_digest: str, relation_digest: str | None, locator: str | None, known_at: str,
    ) -> tuple[Json, Observation]:
        p = self._passages.get(record)
        if p is None or p["source_state"] != "verified" or p.get("injection_suspect"):
            refuse("record_not_usable")
        if citation != p["citation"] or p["digest"] != text_digest or sha256(p["text"]) != text_digest:
            refuse("passage_identity_mismatch")
        state = self._store.recheck(self._view, (record,))
        if not state["same_state"] or record not in state["live"]:
            refuse("release_changed")
        cutoff = _time(known_at)
        if _time(p["valid_from"]) > cutoff:
            refuse("known_after_cutoff")
        if p["review_expires_at"] is not None and _time(p["review_expires_at"]) <= cutoff:
            refuse("review_expired")
        replacement = self._replacements.get(record)
        if replacement is not None and replacement <= cutoff:
            refuse("record_superseded")
        eligible = [
            o for o in self._observations(self.release, record, relation_digest)
            if o.release == self.release and o.record == record and o.passage_digest == text_digest
            and (o.relation_digest, o.locator) == (relation_digest, locator) and _time(o.known_at) <= cutoff
        ]
        if len(eligible) != 1:
            refuse("ambiguous_observation" if eligible else "observation_not_admitted")
        return p, eligible[0]

    def resolve(
        self, record: str, citation: Mapping[str, Any], text_digest: str, *, at: str, known_at: str,
        expected: Deployment | None = None, max_age_seconds: int | None = None, require_finalized: bool = True,
        relation_digest: str | None = None, locator: str | None = None,
    ) -> ResolvedEvidence:
        """Validate one exact passage. No document text, source IDs or addresses leave the proof."""
        cutoff, effective = _time(known_at), _time(at)
        if max_age_seconds is not None and not is_int(max_age_seconds, 0):
            refuse("invalid_max_age")
        if relation_digest is not None:
            if not isinstance(locator, str) or not is_digest(relation_digest):
                refuse("unverified_locator")
            self._verify_locator(record, locator)
        elif locator is not None:
            refuse("unverified_locator")
        p, o = self._admitted(record, citation, text_digest, relation_digest, locator, known_at)
        identity, seen, learned = o.identity, _time(o.observed_at), _time(o.known_at)
        if not (is_network(identity.chain_id) and is_label(identity.version) and identity.version.strip()
                and all(is_id(i) for i in (identity.protocol, identity.deployment))):
            refuse("deployment_identity_unknown")
        if expected is not None and identity != expected:
            refuse("deployment_identity_mismatch")
        if seen > effective or learned < seen or not is_digest(o.evidence_digest):
            refuse("observation_time_mismatch")
        if max_age_seconds is not None and effective - seen > max_age_seconds * 1000:
            refuse("stale_observation")
        point = None
        if o.block is not None:
            position, block_hash = o.block
            if not is_int(position, 0) or not isinstance(block_hash, str) or not block_hash.strip():
                refuse("block_lineage_unknown")
            point = self._replay(identity.chain_id, position, known_at)
            if point is None or (point.chain_id, point.position) != (identity.chain_id, position):
                refuse("block_lineage_unknown")
            if point.hash != block_hash or point.finality == "orphaned":
                refuse("reorged")
            block_time, replay_known = _time(point.effective_at), _time(point.known_at)
            if (not is_digest(point.evidence_digest) or _time(point.cutoff) != cutoff or not block_time <= replay_known <= cutoff
                    or point.finality not in ("finalized", "safe", "policy_depth", "observed")
                    or block_time > seen or point.parent_hash == point.hash
                    or (position > 0 and (not isinstance(point.parent_hash, str) or not point.parent_hash.strip()))):
                refuse("block_lineage_unknown")
        finality = None if point is None else "finalized" if point.finality == "finalized" else "unfinalized"
        if require_finalized and finality != "finalized":
            refuse("not_finalized")
        origin = self._origin(record, known_at, cutoff)
        times = [o.known_at, p["valid_from"]]
        if point is not None:
            times.append(point.known_at)
        known = max(times, key=_time)
        proof = digest({"release": self.release, "record": record, "record_digest": p["digest"], "observation": o.evidence_digest,
                        "citation_digest": digest(citation), "origin": origin, "replay": asdict(point) if point else None, "relation": relation_digest,
                        "locator": locator, "identity": asdict(identity), "observed_at": o.observed_at, "known_at": known, "finality": finality})
        classification = {"public": "public", "programme-internal": "internal", "restricted": "restricted"}.get(p["access_class"])
        if classification is None:
            refuse("rights_exceeded")
        return ResolvedEvidence(identity, o.observed_at, known, finality, origin, self.release, classification, point, proof)

    def _verify_locator(self, record: str, locator: str) -> None:
        """Check the graph's UTF-16 span against the authorized passage. Neither the quote nor raw text is returned."""
        p = self._passages.get(record)
        words = locator.split() if isinstance(locator, str) else []
        if p is not None and len(words) == 4 and words[0] == "characters" and words[2] == "to":
            a, b = words[1], words[3]
            if a.isascii() and b.isascii() and a.isdigit() and b.isdigit() and len(a) <= 8 and len(b) <= 8:
                raw = p["text"].encode("utf-16-le", errors="surrogatepass")
                start, end = int(a) * 2, int(b) * 2
                if 0 <= start < end <= len(raw):
                    try:
                        if raw[start:end].decode("utf-16-le").strip():
                            return
                    except UnicodeDecodeError:
                        pass
        refuse("unverified_locator")
