"""Identity of a passage vector versus identity of a retrieval operation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..core.canonical import digest
from ..core.errors import fail


def port_pin(port: Any) -> dict[str, Any]:
    pin = {"name": port.name, "version": port.version}
    if (model := getattr(port, "model_digest", None)) is not None:
        pin["model_digest"] = model
    if hasattr(port, "dim"):
        pin["dim"] = port.dim
    return pin


def profile_of(port: Any) -> Mapping[str, Any] | None:
    profile = getattr(port, "retrieval_profile", None)
    if profile is not None and (
        port_pin(port) != profile["pin"] or getattr(port, "query_prefix", "") != (profile["settings"].get("query_prefix") or "")
    ):
        fail("drift", "retrieval_profile_mismatch")
    return profile


def passage_identity(embedder: Any) -> Any:
    profile = profile_of(embedder)
    return profile["index_digest"] if profile is not None else {
        **port_pin(embedder), "preprocessing": getattr(embedder, "preprocessing", None),
    }


def query_identity(embedder: Any) -> str:
    return digest({
        "pin": port_pin(embedder), "query_prefix": getattr(embedder, "query_prefix", "") or "",
        "preprocessing": getattr(embedder, "preprocessing", None), "profile": getattr(embedder, "retrieval_profile", None),
    })


def release_scope(release: Any) -> Any:
    if isinstance(release, Mapping) and "generation" in release and "manifest_sha256" in release:
        return {k: release[k] for k in ("generation", "manifest_sha256")}
    return release


def view_rights(view: Mapping[str, Any] | None, exclusion: str | None = None) -> Any:
    """The signed release port names the audience and purpose. Synthetic ports can omit them."""
    if view is None or not all(isinstance(view.get(k), str) and view[k] for k in ("audience", "purpose")):
        return None
    return {
        "audience": view["audience"], "purpose": view["purpose"], "notice": view.get("notice"),
        "channel": view["release"].get("channel"), "exclusion": exclusion,
    }


def vector_rights(view: Mapping[str, Any] | None, exclusion: str | None) -> Any:
    scope = view_rights(view, exclusion)
    if scope is None and exclusion is not None:
        return {"exclusion": exclusion}
    return scope
