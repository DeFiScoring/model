"""The approved content of one dataset as one file, the same bytes every time. The only place where text or values leave a dataset."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from ..core.canonical import canonical, digest, loads, sha256
from ..core.errors import refuse
from ..core.kit import Authenticate, has_exactly
from .build import Record, check_dataset
from .facts import observation_matches
from .use import approve_use, recheck_dataset

_RECEIPT = ("schema", "manifest_digest", "items", "bytes", "sha256", "permit", "digest")
_SHOWN = ("id", "kind", "split", "group", "role", "entity", "scope", "event_at", "known_at", "source_id", "source_digest", "digest")


def _metadata(item: Record) -> Record:
    shown = (*_SHOWN, "published_at", "fetched_at", "revision", "block", "correction_of", "observation_group") if "block" in item else _SHOWN
    return {k: item[k] for k in shown}


def take_snapshot(
    manifest: Any, materials: Sequence[Record], decision: Any, *, at: str, built_by: str, exclusion: Any, withdrawn: Iterable[str],
    authenticate: Authenticate | None = None, simulated: bool = False,
) -> Record:
    """{"data": bytes, "receipt"}. It checks the stores and the decision again itself, so no older answer can be passed in."""
    release = check_dataset(manifest)["release"]
    if release is not None and (not isinstance(release, dict) or release.get("channel") != "synthetic"):
        refuse("test_authority_only")
    recheck = recheck_dataset(manifest, materials, at=at, exclusion=exclusion, withdrawn=withdrawn)
    permit = approve_use(manifest, recheck, decision, at=at, built_by=built_by, authenticate=authenticate, simulated=simulated)
    of = {m["id"]: m for m in materials}
    lines = []
    for x in manifest["items"]:
        m = of[x["id"]]
        body = {"text": m["text"]} if x["kind"] == "passage" else m["values"]
        if (sha256(m["text"]) if x["kind"] == "passage" else digest(m["values"]["values"])) != x["digest"]:
            refuse("material_changed")
        lines.append(canonical({**_metadata(x), **body}))
    data = "".join(f"{line}\n" for line in lines).encode()
    receipt = {
        "schema": "dsi.dataset-snapshot.v1", "manifest_digest": manifest["digest"], "items": len(lines), "bytes": len(data), "sha256": sha256(data),
        "permit": permit,
    }
    return {"data": data, "receipt": {**receipt, "digest": digest(receipt)}}


def check_snapshot(data: bytes, receipt: Any, manifest: Any, *, simulated: bool = False) -> None:
    """Whether a file is still the snapshot of this manifest. It does not say that the use is still allowed.

    Version 1 receipts support integrity checks for fixtures. Their embedded permit cannot authorize access.
    """
    m = check_dataset(manifest)
    if (
        not has_exactly(receipt, _RECEIPT) or receipt["schema"] != "dsi.dataset-snapshot.v1"
        or digest({k: v for k, v in receipt.items() if k != "digest"}) != receipt["digest"]
    ):
        refuse("snapshot_receipt_changed")
    permit = receipt["permit"]
    if not isinstance(permit, dict) or not isinstance(permit.get("authenticated"), bool):
        refuse("snapshot_receipt_changed", "permit")
    if simulated is not True or permit["authenticated"] is not False:
        refuse("snapshot_not_authenticated")
    if (
        receipt["manifest_digest"] != m["digest"] or sha256(data) != receipt["sha256"]
        or receipt["bytes"] != len(data) or receipt["items"] != len(m["items"])
    ):
        refuse("snapshot_changed")
    lines = data.splitlines(keepends=True)
    if len(lines) != len(m["items"]):
        refuse("snapshot_changed", "items")
    for line, item in zip(lines, m["items"], strict=True):
        try:
            actual = loads(line)
        except ValueError:
            refuse("snapshot_changed", "invalid row")
        metadata = _metadata(item)
        if not isinstance(actual, dict) or any(actual.get(k) != v for k, v in metadata.items()):
            refuse("snapshot_changed", "metadata")
        body = {k: v for k, v in actual.items() if k not in metadata}
        if item["kind"] == "passage":
            valid = has_exactly(body, ("text",)) and isinstance(body["text"], str) and sha256(body["text"]) == item["digest"]
        elif "block" in item:
            valid = observation_matches(item, body, group=item["observation_group"])
        else:
            valid = has_exactly(body, ("values", "missing")) and digest(body["values"]) == item["digest"]
        if not valid or canonical({**metadata, **body}).encode() + b"\n" != line:
            refuse("snapshot_changed", "content")
