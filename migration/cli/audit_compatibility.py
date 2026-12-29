"""Reconcile the existing product lock against immutable Git trees, without importing product content."""

import argparse
import collections
import hashlib
import json
import os
import re
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "tools/intel/contracts/"
OID = re.compile(r"[a-f0-9]{40}")
ANNOTATIONS = {"$comment", "description", "title", "examples"}
SAFE_ENV = {
    "PATH": os.environ.get("PATH", os.defpath), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_ALLOW_PROTOCOL": "", "GIT_OPTIONAL_LOCKS": "0",
}


def git(repo: Path, *args: str, data: bytes = b"") -> bytes:
    return subprocess.run(
        ["git", "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
        input=data, capture_output=True, check=True, env=SAFE_ENV, timeout=60,
    ).stdout


def require_commit(repo: Path, revision: str) -> None:
    if not OID.fullmatch(revision) or git(repo, "rev-parse", "--verify", f"{revision}^{{commit}}").strip().decode() != revision:
        raise ValueError("use an exact commit object ID")


def tree(repo: Path, revision: str) -> dict[str, str | None]:
    require_commit(repo, revision)
    entries = {}
    for raw in git(repo, "ls-tree", "-r", "-z", "--full-tree", revision).split(b"\0"):
        if raw:
            metadata, name = raw.split(b"\t", 1)
            mode, kind, oid = metadata.decode("ascii").split()
            entries[name.decode("utf-8", "surrogateescape")] = oid if mode in ("100644", "100755") and kind == "blob" else None
    return entries


def blobs(repo: Path, ids: set[str]) -> dict[str, bytes]:
    if not ids:
        return {}
    if not all(OID.fullmatch(i) for i in ids):
        raise ValueError("use exact blob IDs")
    ordered = sorted(ids)
    stream = git(repo, "cat-file", "--batch", data=("".join(i + "\n" for i in ordered)).encode())
    at, out = 0, {}
    for oid in ordered:
        stop = stream.index(b"\n", at)
        header = stream[at:stop].decode("ascii").split()
        at = stop + 1
        if header == [oid, "missing"]:
            continue
        if len(header) != 3 or header[:2] != [oid, "blob"]:
            raise ValueError("unexpected Git object response")
        size = int(header[2])
        end = at + size
        if stream[end:end + 1] != b"\n":
            raise ValueError("truncated Git object")
        out[oid] = stream[at:end]
        at = end + 1
    if at != len(stream):
        raise ValueError("trailing Git object data")
    return out


def decode_contract(raw: bytes) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key in contract")
            result[key] = value
        return result

    def invalid_number(_: str) -> None:
        raise ValueError("non-finite number in contract")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_float=Decimal, parse_constant=invalid_number)


def same_json(before: Any, after: Any) -> bool:
    if type(before) is not type(after):
        return False
    if isinstance(before, dict):
        return before.keys() == after.keys() and all(same_json(value, after[key]) for key, value in before.items())
    if isinstance(before, list):
        return len(before) == len(after) and all(same_json(left, right) for left, right in zip(before, after, strict=True))
    return bool(before == after)


def classify(before: Any, after: Any) -> str:
    """A limited structural check. Unrecognized or nested policy changes require consumer tests."""
    if same_json(before, after):
        return "documentation_only"
    if isinstance(before, dict) and isinstance(after, dict):
        if before.get("$schema") and before.get("$schema") == after.get("$schema"):
            if same_json({k: v for k, v in before.items() if k not in ANNOTATIONS}, {k: v for k, v in after.items() if k not in ANNOTATIONS}):
                return "documentation_only"
        elif same_json({k: v for k, v in before.items() if k != "$comment"}, {k: v for k, v in after.items() if k != "$comment"}):
            return "documentation_only"
    if not isinstance(before, dict) or not isinstance(after, dict):
        return "unknown"
    identifiers = {"schema", "version", "$schema", "$id"}
    if not same_json({k: before[k] for k in identifiers & before.keys()}, {k: after[k] for k in identifiers & after.keys()}):
        return "unknown_version"
    if before.get("type") == after.get("type") == "object" and isinstance(before.get("properties"), dict) and isinstance(after.get("properties"), dict):
        old, new = before["properties"], after["properties"]
        required, now = before.get("required", []), after.get("required", [])
        if any(not isinstance(names, list) or not all(isinstance(n, str) for n in names) for names in (required, now)):
            return "unknown"
        required, now = set(required), set(now)
        if now - required or required - now or old.keys() - new.keys() or any(
            old[k].get("type") != new[k].get("type") for k in old.keys() & new.keys() if isinstance(old[k], dict) and isinstance(new[k], dict)
        ):
            return "breaking_change"
        before_rules = {k: v for k, v in before.items() if k != "properties"}
        after_rules = {k: v for k, v in after.items() if k != "properties"}
        if (same_json(before_rules, after_rules) and before.get("additionalProperties", True) is True
                and "patternProperties" not in before and old.keys() < new.keys()
                and all(same_json(value, new[k]) for k, value in old.items())
                and all(new[k] is True or new[k] == {} for k in new.keys() - old.keys())):
            return "compatible_extension_candidate"
    return "behavior_change"


def owners(lock: dict[str, Any]) -> dict[str, set[int]]:
    out: dict[str, set[int]] = collections.defaultdict(set)
    for capability in lock["capabilities"]:
        for path in capability["artifacts"]:
            out[path].update(capability["consumers"])
    for row in lock["related"]:
        out[row["path"]].update(row["consumers"])
    return out


def audit(repo: Path, lock: dict[str, Any], revisions: list[str], model: str) -> dict[str, Any]:
    baseline = lock["product"]["commit"]
    old = tree(repo, baseline)
    scope = lock["artifacts"]
    # Reuse the locked IDs and byte digests. Only changed blobs and newly discovered contracts need payload reads.
    previous = old
    snapshots = []
    consumers = owners(lock)
    for revision in revisions:
        current = tree(repo, revision)
        found = {p for p in current if p.startswith(PREFIX) and p.endswith(".json")} - scope.keys()
        changed = {p for p in scope if old.get(p) != current.get(p)}
        payload_ids = {oid for p in scope.keys() | found if (oid := current.get(p)) is not None}
        # Batch existence checks include unchanged objects so absent objects never count as unchanged.
        response = git(repo, "cat-file", "--batch-check", data=("".join(i + "\n" for i in sorted(payload_ids))).encode())
        records = [line.split() for line in response.decode("ascii").splitlines()]
        if [parts[0] for parts in records] != sorted(payload_ids) or any(
            len(parts) != 3 and parts[1:] != ["missing"] for parts in records
        ):
            raise ValueError("unexpected Git object inventory")
        available = {parts[0] for parts in records if len(parts) == 3 and parts[1] == "blob"}
        payload = blobs(repo, {i for p in changed | found if p.startswith(PREFIX)
                               for i in (old.get(p), current.get(p)) if i})
        rows = {}
        for path, locked in sorted(scope.items()):
            old_id, new_id = old.get(path), current.get(path)
            if locked.get("blob") != old_id:
                raise ValueError(f"lock does not match product tree for {path}")
            if path not in current:
                state, kind = "missing", "breaking_change"
            elif new_id is None or new_id not in available:
                state, kind = "unreadable", "unknown"
            elif old_id == new_id:
                state, kind = "unchanged", "unchanged"
            else:
                state, kind = "changed", "documentation_only" if locked["role"] == "doc" else "unknown"
                if locked["role"] == "contract":
                    if old_id is None or new_id not in payload or old_id not in payload:
                        state = "unreadable"
                    else:
                        try:
                            kind = classify(decode_contract(payload[old_id]), decode_contract(payload[new_id]))
                        except (ArithmeticError, RecursionError, ValueError, TypeError):
                            state = "unreadable"
            if state == "unchanged":
                compatibility = "compatible"
            elif state == "missing" and old_id is not None:
                compatibility = "obsolete"
            elif state == "changed" and kind in ("breaking_change", "unknown_version"):
                compatibility = "incompatible"
            else:
                compatibility = "unreviewed"
            rows[path] = {
                "baseline_blob": old_id, "blob": new_id, "state": state, "classification": kind, "compatibility": compatibility,
                "consumer_issues": sorted(consumers[path]),
                "decision": "retain_existing_pin" if state == "unchanged" else "blocked_pending_consumer_review",
                "changed_since_previous": previous.get(path) != new_id,
            }
            if new_id is not None and new_id in payload:
                rows[path]["sha256"] = hashlib.sha256(payload[new_id]).hexdigest()
        new_paths = current.keys() - old.keys()
        gone_paths = old.keys() - current.keys()
        intelligence = ("tools/intel/", "docs/intel/", "test/intel/")
        snapshots.append({
            "tree_discovery": {
                "added_count": len(new_paths), "removed_count": len(gone_paths),
                "added_intelligence_paths": sorted(p for p in new_paths if p.startswith(intelligence) and p not in scope),
                "removed_intelligence_paths": sorted(p for p in gone_paths if p.startswith(intelligence) and p not in scope),
            },
            "revision": revision, "counts": dict(sorted(collections.Counter(r["state"] for r in rows.values()).items())),
            "artifacts": rows, "unmapped_contracts": {p: {"blob": current[p], "state": "present" if current[p] in available else "unreadable",
                                                        "compatibility": "unreviewed",
                                                        "decision": "blocked_pending_inventory_review"} for p in sorted(found)},
        })
        previous = current
    return {
        "schema": "dsi.compatibility-audit.v1", "model_revision": model, "product": lock["product"],
        "reuse": lock["licence"]["disposition"], "snapshots": snapshots,
    }


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--website", required=True, type=Path)
    cli.add_argument("--model", required=True)
    cli.add_argument("revisions", nargs="+")
    args = cli.parse_args()
    try:
        require_commit(ROOT, args.model)
        locked = decode_contract(git(ROOT, "show", f"{args.model}:compat/website.lock.json"))
        result = audit(args.website, locked, args.revisions, args.model)
    except (OSError, ValueError, subprocess.SubprocessError):
        cli.exit(4, "drift: audit_input_unavailable\n")

    # Each artifact occupies one reviewable line in the machine-readable matrix.
    def compact(value: Any) -> str:
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    print("{")
    for key in ("schema", "product", "model_revision", "reuse"):
        print(f"  {compact(key)}:{compact(result[key])},")
    print('  "snapshots":[')
    for i, snapshot in enumerate(result["snapshots"]):
        print("    {")
        for key in ("revision", "counts", "unmapped_contracts", "tree_discovery"):
            print(f"      {compact(key)}:{compact(snapshot[key])},")
        print('      "artifacts":{')
        rows = [f"        {compact(path)}:{compact(row)}" for path, row in snapshot["artifacts"].items()]
        print(",\n".join(rows))
        print("      }")
        print("    }" + ("," if i + 1 < len(result["snapshots"]) else ""))
    print("  ]\n}")


if __name__ == "__main__":
    main()
