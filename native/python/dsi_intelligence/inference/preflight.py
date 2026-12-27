"""Checks a local backend against its manifest before use.

Matching digests show which model ran, not how well it works, so the qualification is always "unqualified".
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..core.cancel import CancelToken
from ..core.canonical import digest, sha256
from ..core.contracts import assert_contract
from ..core.kit import is_digest, is_int
from .errors import InferenceError
from .providers.loopback import check_health, get_json

PREFLIGHT_SCHEMA = "dsi.backend-preflight.v1"
_NOT_REPORTED = "not reported by this server"
_OUTCOME = {"pass": "passed", "fail": "failed", "unknown": "not_run"}


def _hash(file: str) -> str:
    with open(file, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


async def sha256_file(file: str | Path) -> str:
    """In a thread, because weights have many gigabytes and the event loop has to stay responsive."""
    return await asyncio.to_thread(_hash, str(file))


async def matches(file: object, wanted: object) -> bool:
    """True when the file exists and has this digest."""
    if not isinstance(file, str | os.PathLike) or not is_digest(wanted):
        return False
    try:
        return await sha256_file(file) == wanted
    except (OSError, ValueError):
        return False


def resolve_inside(root: str | Path, rel: object) -> str | None:
    """A model file must be a regular file inside its root, with no link out of it."""
    if not isinstance(rel, str) or os.path.isabs(rel) or ".." in rel.replace("\\", "/").split("/"):
        return None
    try:
        base = os.path.realpath(root, strict=True)
        file = os.path.realpath(os.path.join(base, rel), strict=True)
        return file if file.startswith(base + os.sep) and os.path.isfile(file) else None
    except (OSError, ValueError):
        return None


class _Checks:
    def __init__(self) -> None:
        self.rows: list[dict[str, str]] = []

    def add(self, name: str, state: str, detail: str | None = None) -> None:
        """state: pass, fail or unknown."""
        self.rows.append({"name": name, "state": state, **({"detail": detail} if detail else {})})

    def compare(self, name: str, known: bool, equal: bool) -> None:
        """Nothing expected is unknown, never a match."""
        self.add(name, "unknown" if not known else "pass" if equal else "fail")

    def names(self, state: str) -> list[str]:
        return list(dict.fromkeys(c["name"] for c in self.rows if c["state"] == state))


async def _weights(checks: _Checks, model_root: str | Path, files: list[Any]) -> list[str]:
    """Checks each file and returns the real paths of those that exist."""
    real = []
    for f in files:
        file = resolve_inside(model_root, f.get("path"))
        if file is None:
            checks.add("weights_path", "fail")
            continue
        real.append(file)
        if not is_int(f.get("size_bytes")) or not is_digest(f.get("sha256")):
            checks.add("weights_digest", "unknown", "manifest has no digest")
        elif os.stat(file).st_size != f["size_bytes"]:
            checks.add("weights_digest", "fail", "size")
        else:
            checks.add("weights_digest", "pass" if await matches(file, f["sha256"]) else "fail")
    if not files:
        checks.add("weights_path", "unknown", "no files listed")
    return real


def _served(checks: _Checks, props: Any, expected: Mapping[str, Any], real: list[str]) -> None:
    """Compares what llama-server says about itself with the manifest."""
    p = props if isinstance(props, dict) else {}
    build = (expected.get("runtime") or {}).get("build")
    checks.compare("runtime_build", bool(build), p.get("build_info") == build)
    try:
        served = os.path.realpath(p["model_path"], strict=True)
    except (KeyError, TypeError, OSError, ValueError):
        served = None  # not a local path
    checks.add("served_weights", "pass" if served is not None and served in real else "fail")
    template = sha256(p["chat_template"]) if isinstance(p.get("chat_template"), str) else None
    checks.compare("chat_template", is_digest(expected.get("template_sha256")), template == expected.get("template_sha256"))
    # llama-server --fit can shrink the context to make a model load.
    settings = p.get("default_generation_settings")
    context = settings.get("n_ctx") if isinstance(settings, dict) else None
    checks.compare("context_size", is_int(expected.get("context_tokens")), context == expected.get("context_tokens"))
    checks.compare("parallel_slots", is_int(expected.get("parallel")), p.get("total_slots") == expected.get("parallel"))


async def preflight(
    *, dialect: str, endpoint: str, model_root: str | Path, expected: Mapping[str, Any], budget_bytes: int | None = None, signal: CancelToken | None = None
) -> dict[str, Any]:
    """expected: {model_id, files: [{path, size_bytes, sha256}], runtime: {name, build}, runtime_binary?: {path, sha256},
    template_sha256, context_tokens, parallel, required_bytes}

    budget_bytes: what this machine may use.
    """
    checks = _Checks()
    real = await _weights(checks, model_root, expected.get("files") or [])
    binary = expected.get("runtime_binary") or {}
    checks.compare("runtime_binary", is_digest(binary.get("sha256")), await matches(binary.get("path"), binary.get("sha256")))
    needed = expected.get("required_bytes")
    known = is_int(needed) and is_int(budget_bytes)
    checks.compare("memory_budget", known, known and needed <= budget_bytes)

    try:
        props = await get_json(endpoint, "/props", signal=signal) if dialect == "llama.cpp" else await check_health(endpoint, signal=signal)
        checks.add("backend_reachable", "pass")
        if dialect == "llama.cpp":
            _served(checks, props, expected, real)
    except InferenceError as e:
        checks.add("backend_reachable", "fail", e.code)
    if dialect != "llama.cpp":
        # mlx_lm.server and vLLM report neither build, template nor context size.
        for name in ("parallel_slots", "runtime_build", "served_weights", "chat_template", "context_size"):
            checks.add(name, "unknown", _NOT_REPORTED)
    failed, unknown = checks.names("fail"), checks.names("unknown")
    return {
        "schema": PREFLIGHT_SCHEMA, "model_id": expected.get("model_id"), "dialect": dialect, "checks": checks.rows,
        "usable": not failed and "backend_reachable" in checks.names("pass"),
        "identity": "mismatch" if failed else "incomplete" if unknown else "verified", "failed": failed, "unknown": unknown, "qualification": "unqualified",
    }


def smoke_receipt(
    result: dict[str, Any], *, id: str, task_id: str, repo: str, base_sha: str, author: dict[str, Any], verifier: dict[str, Any], environment: dict[str, Any],
    started_at: str, finished_at: str,
) -> dict[str, Any]:
    """The preflight as a shared Receipt v1. An unknown check is "not_run", so the result cannot be "passed"."""
    rank, worst = {"pass": 0, "unknown": 1, "fail": 2}, {}
    for c in result["checks"]:
        if c["name"] not in worst or rank[c["state"]] > rank[worst[c["name"]]]:
            worst[c["name"]] = c["state"]
    checks = [
        {"id": f"check.{name.replace('_', '-')}", "argv": None, "required": True, "outcome": _OUTCOME[state], "exit_code": None, "output_digest": None}
        for name, state in worst.items()
    ]
    counts = {k: sum(1 for c in checks if c["outcome"] == k) for k in ("passed", "failed", "skipped", "not_run")}
    return assert_contract("receipt", {
        "schema": "dsi.receipt.v1", "id": id, "task_id": task_id,
        "subject": {"kind": "task", "digest": digest({"model_id": result["model_id"], "dialect": result["dialect"]})}, "repo": repo, "base_sha": base_sha,
        "author": author, "verifier": verifier, "independent": False, "checks": checks, "counts": counts,
        "result": "failed" if counts["failed"] else "incomplete" if counts["not_run"] else "passed", "input_digests": [], "output_digests": [digest(result)],
        "environment": environment, "limitations": ["Identity and capacity checks only. The model is unqualified."], "started_at": started_at,
        "finished_at": finished_at,
    })
