"""Local store of signed releases.

Text leaves it only through view(), and only while the signature, the manifest, every object digest, the applied
revocation notice, the grant and the evaluation exclusion hold.

    generations/g<N>-<sha>/{envelope.json,objects/<sha>}   staged elsewhere, then renamed
    notices/<sha>.json                                     signed revocation notices
    <watermark>                                            the active generation, and the highest generation
                                                           and notice ever accepted. One rename switches all three

The watermark lives outside this directory. A store restored from an old backup cannot bring back an old release.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from ...core.canonical import canonical, sha256
from ...core.errors import DsiError, refuse
from ...core.kit import has_exactly, is_digest, is_int
from ...core.lock import store_lock
from ...core.state import private_dir, state_root
from ._values import ms
from .envelope import TYPES, open_envelope, parse_canonical, payload_digest, read_pinned
from .exclusion import excluded
from .record import check_record, grant_allows, passage_of
from .wire import LIMITS, check_manifest, check_notice, check_succession, dead_records, generation_revoked

_EMPTY: dict[str, Any] = {"active": None, "high": None, "notice": None, "released": []}
_GENERATION = re.compile(r"g(\d+)-([0-9a-f]{64})", re.ASCII)
Read = Callable[[str], bytes | None]


def _same(a: Mapping[str, Any] | None, b: Mapping[str, Any] | None) -> bool:
    if a is None or b is None:
        return a is b
    return a["generation"] == b["generation"] and a["manifest_sha256"] == b["manifest_sha256"]


def _is_generation(g: object) -> bool:
    return has_exactly(g, ["generation", "manifest_sha256"]) and is_int(g["generation"]) and is_digest(g["manifest_sha256"])  # type: ignore[index]


def _is_mark(m: Any) -> bool:
    return (
        has_exactly(m, ["active", "high", "notice", "released"])
        and isinstance(m["released"], list) and all(_is_generation(g) for g in m["released"])
        and all(g is None or _is_generation(g) for g in (m["active"], m["high"]))
        and (m["notice"] is None or (has_exactly(m["notice"], ["sequence", "sha256"]) and is_digest(m["notice"]["sha256"])))
    )


def _flush(file: Path, data: bytes) -> None:
    with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _replace(file: Path, data: bytes) -> None:
    tmp = file.with_name(f"{file.name}.{secrets.token_hex(6)}")
    _flush(tmp, data)
    os.replace(tmp, file)


def _read(file: Path, code: str) -> bytes:
    try:
        return file.read_bytes()
    except FileNotFoundError:
        refuse(code)


def _holds(check: Callable[[], Any]) -> bool:
    """Whether a check passes. Any other end, also an unexpected one, is a no."""
    try:
        check()
        return True
    except Exception:
        return False


def _inherit_access(passages: list[dict[str, Any]]) -> None:
    children: dict[str, list[str]] = defaultdict(list)
    by_id = {p["id"]: p for p in passages}
    for p in passages:
        for parent in p["depends_on"]:
            children[parent].append(p["id"])
    # Visit the strongest class first. Each passage and its outgoing edges are visited at most once.
    assigned: set[str] = set()
    for access in ("restricted", "programme-internal"):
        pending = [i for i, p in by_id.items() if p["access_class"] == access]
        while pending:
            item = pending.pop()
            if item in assigned:
                continue
            assigned.add(item)
            by_id[item]["access_class"] = access
            pending.extend(children[item])


class ReleaseStore:
    def __init__(
        self, *, dir: str | Path, watermark: str | Path, keyring: Mapping[str, Any], channel: str, exclusion: Any,
        now: Callable[[], float], faults: Callable[[str], None],
    ) -> None:
        if not os.path.isabs(dir) or not os.path.isabs(watermark):
            refuse("store_path", "absolute paths required")
        self._root, self._mark = state_root({"DSI_HOME": str(dir)}), state_root({"DSI_HOME": str(watermark)})
        if self._mark == self._root or self._root in self._mark.parents:
            refuse("watermark_inside_store", "a restore would roll it back too")
        self._generations, self._notices, self._staging = (self._root / d for d in ("generations", "notices", "staging"))
        for d in (self._generations, self._notices, self._staging, self._mark.parent):
            private_dir(d)
        self._keyring, self._channel, self._exclusion, self._now, self._faults = keyring, channel, exclusion, now, faults

    # Files

    def _dir(self, g: Mapping[str, Any]) -> Path:
        return self._generations / f"g{g['generation']}-{g['manifest_sha256']}"

    def _notice_file(self, sha: str) -> Path:
        return self._notices / f"{sha}.json"

    def _load_mark(self) -> dict[str, Any]:
        if not self._mark.exists():
            if any(self._notices.iterdir()) or any(self._generations.iterdir()):
                refuse("watermark_missing", "cannot prove that this store is current")
            return _EMPTY
        m = parse_canonical(_read(self._mark, "watermark_missing"), "watermark_corrupt")
        return m if _is_mark(m) else refuse("watermark_corrupt")

    def _save_mark(self, m: Mapping[str, Any]) -> None:
        _replace(self._mark, canonical(m).encode())

    def _open(self, data: bytes, kind: str) -> dict[str, Any]:
        return open_envelope(data, keyring=self._keyring, type=TYPES[kind], at=self._now())

    def _load_notice(self, m: Mapping[str, Any]) -> dict[str, Any]:
        """The applied notice, for serving."""
        if not m["notice"]:
            refuse("notice_missing")
        v = self._open(_read(self._notice_file(m["notice"]["sha256"]), "stale_revocation_state"), "notice")
        # The payload is signed, so it is a notice. Its shape is still checked below, and the comparison comes first.
        sequence = v["payload"].get("sequence") if isinstance(v["payload"], dict) else None
        if v["sha256"] != m["notice"]["sha256"] or sequence != m["notice"]["sequence"]:
            refuse("stale_revocation_state")
        return check_notice(v["payload"], channel=self._channel, at=self._now())

    def _past_notice(self, m: Mapping[str, Any]) -> dict[str, Any]:
        """The applied notice, only to compare with it or to list what it revoked, so its age and key do not matter."""
        if not m["notice"]:
            refuse("notice_missing")
        sha = m["notice"]["sha256"]
        payload = read_pinned(_read(self._notice_file(sha), "stale_revocation_state"), type=TYPES["notice"], sha256=sha)
        issued = payload.get("issued_at") if isinstance(payload, dict) else None
        return check_notice(payload, channel=self._channel, at=ms(issued))

    def _object(self, g: Mapping[str, Any], hex_: str) -> bytes:
        return _read(self._dir(g) / "objects" / hex_, "object_missing")

    def _items(self, manifest: Mapping[str, Any], get: Read) -> list[dict[str, Any]]:
        return [self._check_object(o, get(o["digest"][7:])) for o in manifest["objects"]]

    def _load_generation(self, g: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Re-reads and re-verifies a whole generation."""
        v = self._open(_read(self._dir(g) / "envelope.json", "generation_missing"), "manifest")
        generation = v["payload"].get("generation") if isinstance(v["payload"], dict) else None
        if v["sha256"] != g["manifest_sha256"] or generation != g["generation"]:
            refuse("generation_tampered")
        manifest = check_manifest(v["payload"], channel=self._channel, at=self._now())
        return manifest, self._items(manifest, lambda hex_: self._object(g, hex_))

    def _check_object(self, entry: Mapping[str, Any], data: bytes | None) -> dict[str, Any]:
        if not isinstance(data, bytes | bytearray) or len(data) != entry["size"] or f"sha256:{sha256(data)}" != entry["digest"]:
            refuse("object_digest_mismatch")
        record = check_record(parse_canonical(data, "record_malformed"))
        if record["record_id"] != entry["record_id"] or canonical(record["provenance"]) != canonical(entry["admission"]):
            refuse("record_mismatch")
        # A signature proves who sent the release, and not that a person admitted the record. Test records stay in the test channel.
        if self._channel != "synthetic" and record["data"]["decision_checked"] is not True:
            refuse("admission_not_proven")
        return {"record": record, "digest": entry["digest"]}

    def _ever_released(self, m: Mapping[str, Any]) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
        """Every generation on disk, for finding what was once served. The directory name pins the content."""
        names = sorted(d.name for d in self._generations.iterdir())
        # A lost generation would make the list of revoked records shorter without a word.
        if any(self._dir(g).name not in names for g in m["released"]):
            refuse("generation_missing", "restore it from a backup")
        out = []
        for name in names:
            parts = _GENERATION.fullmatch(name) or refuse("generation_tampered")
            g = {"generation": int(parts[1]), "manifest_sha256": parts[2]}
            data = _read(self._generations / name / "envelope.json", "generation_missing")
            manifest = read_pinned(data, type=TYPES["manifest"], sha256=g["manifest_sha256"])
            out.append((g, self._items(manifest, lambda hex_, name=name: _read(self._generations / name / "objects" / hex_, "object_missing"))))
        return out

    # Repair

    def _repair_notice(self, m: Mapping[str, Any], data: bytes) -> bool:
        """Puts a lost or damaged file of the applied notice back, also after it expired. Its digest is known, so nothing else fits."""
        sha = m["notice"]["sha256"]
        file, intact = self._notice_file(sha), lambda b: _holds(lambda: read_pinned(b, type=TYPES["notice"], sha256=sha))
        if not intact(data) or (file.exists() and intact(file.read_bytes())):
            return False
        _replace(file, data)
        return True

    def _repair_generation(self, m: Mapping[str, Any], envelope: bytes, objects: Mapping[str, bytes]) -> dict[str, Any] | None:
        """Restores the damaged or lost files of any generation that was active once. It changes nothing else."""
        sha = payload_digest(envelope, type=TYPES["manifest"])
        g = next((x for x in m["released"] if x["manifest_sha256"] == sha), None)
        if g is None:
            return None
        try:
            manifest = read_pinned(envelope, type=TYPES["manifest"], sha256=g["manifest_sha256"])
        except DsiError:
            return None
        if _holds(lambda: self._compare_with_stored(g, manifest, envelope)):
            return None
        if len(objects) != len(manifest["objects"]):
            refuse("object_unlisted")
        self._items(manifest, objects.get)
        self._place(g, envelope, objects)
        return {**g, "records": len(objects), "repaired": True}

    def _compare_with_stored(self, g: Mapping[str, Any], manifest: Mapping[str, Any], envelope: bytes) -> None:
        """Raises when the stored files are damaged or lost, or when only the new envelope has a good signature."""
        have = (self._dir(g) / "envelope.json").read_bytes()
        read_pinned(have, type=TYPES["manifest"], sha256=g["manifest_sha256"])
        if not _holds(lambda: self._open(have, "manifest")) and _holds(lambda: self._open(envelope, "manifest")):
            refuse("signature_invalid")
        self._items(manifest, lambda hex_: self._object(g, hex_))

    def _place(self, g: Mapping[str, Any], envelope: bytes, objects: Mapping[str, bytes]) -> None:
        tmp = self._staging / secrets.token_hex(8)
        private_dir(tmp / "objects")
        _flush(tmp / "envelope.json", envelope)
        for hex_, data in objects.items():
            _flush(tmp / "objects" / hex_, data)
        self._faults("staged")
        if self._dir(g).exists():
            os.rename(self._dir(g), tmp.with_name(f"{tmp.name}-damaged"))
        os.rename(tmp, self._dir(g))

    # Changes

    def apply_notice(self, data: bytes) -> dict[str, Any]:
        """Applies a signed notice. It takes effect at once, before any release work."""
        with store_lock(self._root / "writer.lockdb"):
            m = self._load_mark()
            if m["notice"] and self._repair_notice(m, data):
                return {"sequence": m["notice"]["sequence"], "active": m["active"], "rolled_back": False}
            v = self._open(data, "notice")
            notice, sha = check_notice(v["payload"], channel=self._channel, at=self._now()), v["sha256"]
            # A restored store can lack the current notice. The same signed notice repairs it; an older one does not.
            if not m["notice"] or m["notice"]["sha256"] != sha:
                if m["notice"] and notice["sequence"] <= m["notice"]["sequence"]:
                    refuse("notice_equivocation" if notice["sequence"] == m["notice"]["sequence"] else "notice_rollback")
                before = {"notice": self._past_notice(m), "sha256": m["notice"]["sha256"]} if m["notice"] else None
                check_succession(before, {"notice": notice, "sha256": sha})
            file = self._notice_file(sha)
            if not file.exists() or file.read_bytes() != data:
                _replace(file, data)
            self._faults("notice-written")
            active, rolled_back = m["active"], False
            if active and generation_revoked(notice, active["generation"]):
                to = notice["rollback_to"]
                rolled_back = to is not None and self._dir(to).exists() and _holds(lambda: self._load_generation(to))
                active = {"generation": to["generation"], "manifest_sha256": to["manifest_sha256"]} if rolled_back else None
            self._save_mark({**m, "active": active, "notice": {"sequence": notice["sequence"], "sha256": sha}})
            return {"sequence": notice["sequence"], "active": active, "rolled_back": rolled_back}

    def activate(self, *, envelope: bytes, objects: Mapping[str, bytes]) -> dict[str, Any]:
        """Verifies a release completely in staging, then switches to it with one rename."""
        with store_lock(self._root / "writer.lockdb"):
            m = self._load_mark()
            repaired = self._repair_generation(m, envelope, objects)
            if repaired:
                return repaired
            notice, v = self._load_notice(m), self._open(envelope, "manifest")
            manifest = check_manifest(v["payload"], channel=self._channel, at=self._now())
            g = {"generation": manifest["generation"], "manifest_sha256": v["sha256"]}
            high, previous = m["high"], manifest["previous"]
            if high and g["generation"] < high["generation"]:
                refuse("release_rollback")
            if high and g["generation"] == high["generation"] and not _same(g, high):
                refuse("release_equivocation")
            if high and previous and previous["generation"] == high["generation"] and not _same(previous, high):
                refuse("release_chain_mismatch")
            # A channel that withholds a newer notice cannot also deliver a newer release.
            if ms(manifest["created_at"]) > ms(notice["issued_at"]) + LIMITS["skew_ms"]:
                refuse("notice_older_than_release")
            if generation_revoked(notice, g["generation"]):
                refuse("release_revoked")
            self._save_mark({**m, "high": g})  # before the objects, so a blocked download cannot be followed by an older release
            if len(objects) != len(manifest["objects"]):
                refuse("object_unlisted")
            items = self._items(manifest, objects.get)
            if dead_records(items, notice):
                refuse("release_contains_revoked")
            for f in self._staging.iterdir():
                shutil.rmtree(f) if f.is_dir() and not f.is_symlink() else f.unlink()
            # Files of this release that were damaged are replaced as a whole.
            if not _holds(lambda: self._load_generation(g)):
                self._place(g, envelope, objects)
            self._faults("promoted")
            self._save_mark({**m, "active": g, "high": g, "released": [*(x for x in m["released"] if not _same(x, g)), g]})
            return {**g, "records": len(items)}

    # Reading

    def view(self, *, purpose: str, audience: str, use: str = "rag") -> dict[str, Any]:
        """Verified passages for one use, purpose and audience. Every call re-verifies the files.

        The result carries a state token: recheck() must pass before anything derived from it is shown.
        """
        m = self._load_mark()
        notice, active = self._load_notice(m), m["active"] or refuse("no_release")
        if generation_revoked(notice, active["generation"]):
            refuse("release_revoked")
        manifest, items = self._load_generation(active)
        at, every = self._now(), [passage_of(x["record"]) for x in items]
        # Text derived from evaluation material leaks it, so descendants go too.
        excluded_passages = [p for p in every if excluded(self._exclusion, p)]
        held_text = {p["digest"] for p in excluded_passages}
        held_objects = {p["citation"]["object_digest"] for p in excluded_passages}
        held = {p["id"] for p in every if p["digest"] in held_text or p["citation"]["object_digest"] in held_objects}
        dead, tainted = dead_records(items, notice), dead_records(items, notice, held)
        denied = {}
        for p in every:
            reason = grant_allows(p["grant"], use=use, purpose=purpose, audience=audience, at=at)
            if reason is None and ms(p["review_expires_at"]) <= at:
                reason = "review_expired"
            if reason is None and ms(p["valid_from"]) > at:
                reason = "not_yet_valid"
            if reason is not None:
                denied[p["id"]] = reason
        unavailable = dead_records(items, notice, denied.keys()) if denied else dead
        passages, out, hidden = [], [], []
        for p in every:
            if p["id"] in dead:
                reason = "revoked"
            elif p["id"] in tainted:
                reason = "evaluation_material"
            else:
                reason = denied.get(p["id"])
                if reason is None and p["id"] in unavailable:
                    reason = "dependency_unavailable"
            if reason is None:
                passages.append(p)
                continue
            out.append({"id": p["id"], "reason": reason})
            # Lets a reader say that a claim is disputed or was replaced, without the text. Evaluation material leaves no trace.
            if reason != "evaluation_material":
                hidden.append({"id": p["id"], "reason": reason, **{k: p[k] for k in ("valid_from", "supersedes", "claim", "stance") if k in p}})
        _inherit_access(passages)
        return {
            "release": {"channel": self._channel, **active, "expires_at": manifest["expires_at"]},
            "notice": {"sequence": m["notice"]["sequence"], "sha256": m["notice"]["sha256"]},
            "use": use, "purpose": purpose, "audience": audience, "passages": passages, "hidden": hidden, "excluded": out,
        }

    def recheck(self, view: Mapping[str, Any], ids: Iterable[str]) -> dict[str, Any]:
        """IDs from an earlier view that may still be shown. It fails when nothing may be shown at all."""
        now = self.view(use=view["use"], purpose=view["purpose"], audience=view["audience"])
        was = {p["id"]: p for p in view["passages"]}
        current = {p["id"]: p for p in now["passages"]}
        changed = {i for i, p in current.items() if was.get(i) != p}
        unavailable = set()
        if changed:
            items = [{"record": {"record_id": i, "depends_on": p["depends_on"]}, "digest": p["digest"]} for i, p in current.items()]
            unavailable = dead_records(items, {"revoked_records": []}, changed)
        same = _same(now["release"], view["release"]) and now["notice"]["sha256"] == view["notice"]["sha256"]
        return {"same_state": same, "live": [i for i in ids if i in current and i not in unavailable]}

    def revoked(self) -> list[str]:
        """Records that were released once and may not be used now. Feed the list to the impact map.

        Named ones, their descendants in any generation, and the content of a revoked generation. A record that the
        active release serves is left out, unless it is named.
        """
        m = self._load_mark()
        notice = self._past_notice(m)
        gone, live = set(), set()
        for g, items in self._ever_released(m):
            dead, whole = dead_records(items, notice), generation_revoked(notice, g["generation"])
            for x in items:
                i = x["record"]["record_id"]
                if whole or i in dead:
                    gone.add(i)
                elif _same(g, m["active"]):
                    live.add(i)
        named = {r["record_id"] for r in notice["revoked_records"] if r["digest"] is None}
        return sorted((gone - live) | named)

    def notice_state(self) -> dict[str, Any]:
        """The notice that readers are checked against now, and when it stops to count. It fails like view() when there is none."""
        notice = self._load_notice(self._load_mark())
        return {"sequence": notice["sequence"], "expires_at": notice["expires_at"]}

    def status(self) -> dict[str, Any]:
        m = self._load_mark()
        return {"active": m["active"], "high": m["high"], "notice": m["notice"]}


def _clock() -> float:
    return time.time_ns() // 1_000_000


def open_release_store(
    *, dir: str | Path, watermark: str | Path, keyring: Mapping[str, Any], channel: str, exclusion: Any = None,
    now: Callable[[], float] = _clock, faults: Callable[[str], None] = lambda _: None,
) -> ReleaseStore:
    """now() returns milliseconds. Without an exclusion port nothing is served."""
    return ReleaseStore(dir=dir, watermark=watermark, keyring=keyring, channel=channel, exclusion=exclusion, now=now, faults=faults)
