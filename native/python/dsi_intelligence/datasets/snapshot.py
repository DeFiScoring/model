"""The approved content of one dataset as one file, the same bytes every time. The only place where text or values leave a dataset."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from ..core.canonical import canonical, digest, loads, sha256
from ..core.errors import refuse
from ..core.kit import Authenticate
from .build import Record, check_dataset
from .use import approve_use, recheck_dataset

_SHOWN = ("id", "kind", "split", "group", "role", "entity", "scope", "event_at", "known_at", "source_id", "source_digest", "digest")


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
        lines.append(canonical({**{k: x[k] for k in _SHOWN}, **body}))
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
    if not isinstance(receipt, dict) or digest({k: v for k, v in receipt.items() if k != "digest"}) != receipt.get("digest"):
        refuse("snapshot_receipt_changed")
    permit = receipt.get("permit")
    if not isinstance(permit, dict) or not isinstance(permit.get("authenticated"), bool):
        refuse("snapshot_receipt_changed", "permit")
    if simulated is not True or permit["authenticated"] is not False:
        refuse("snapshot_not_authenticated")
    if receipt["manifest_digest"] != m["digest"] or sha256(data) != receipt["sha256"]:
        refuse("snapshot_changed")
    if [loads(line)["id"] for line in data.splitlines()] != [x["id"] for x in m["items"]]:
        refuse("snapshot_changed", "items")
