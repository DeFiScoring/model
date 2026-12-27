"""One answer of one local model for the engineering program in Go: `inference.propose_patch` of `dsi-intelligence serve`.

It starts a model, so a message alone is never enough. The operator names the model and a session of the Rust authority in a private
file, and the authority decides about each request. The answer is text. Nothing here applies it, and the caller runs its own checks,
tests and reviews. A text that a model wrote is no evidence, and no model is qualified.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Mapping
from typing import Any

from ..approvals.worker import open_sessions, read_private
from ..core.canonical import digest, loads, sha256
from ..core.errors import fail
from ..core.kit import has_exactly, is_digest, is_int
from ..core.state import state_root, store_dir
from ..telemetry.command import switch_file
from .backend import create_backend
from .sources import read_json

Json = dict[str, Any]
#: In the private state directory: {backend, authority, role}. Two absolute paths, as for `ask --backend FILE --authority FILE`.
SETTINGS = "engineering.v1.json"
_FIELDS = (
    "purpose", "risk", "classification", "actor", "task_id", "attempt", "model_id", "model_digest", "allow_unqualified", "messages", "schema",
    "max_output_tokens", "timeout_ms", "temperature",
)
_MOST_MS = 600_000


def _checked(v: Any) -> Json:
    ok = (
        has_exactly(v, _FIELDS) and v["purpose"] == "patch_proposal" and v["risk"] == "low" and v["allow_unqualified"] is True
        and all(isinstance(v[k], str) and v[k] for k in ("classification", "actor", "task_id", "model_id")) and is_digest(v["model_digest"])
        and is_int(v["attempt"], 1) and isinstance(v["schema"], dict) and is_int(v["max_output_tokens"], 1) and is_int(v["timeout_ms"], 1)
        and v["timeout_ms"] <= _MOST_MS and is_int(v["temperature"], 0) and v["temperature"] == 0 and isinstance(v["messages"], list)
        and len(v["messages"]) > 0 and all(has_exactly(m, ["role", "content"]) and all(isinstance(x, str) for x in m.values()) for m in v["messages"])
    )
    return v if ok else fail("usage", "invalid_question")


def _settings(env: Mapping[str, str]) -> Json:
    file = state_root(env) / SETTINGS
    if not file.exists():
        fail("refused", "model_not_configured")
    try:
        given = loads(read_private(file))
    except (ValueError, RecursionError):
        given = None
    if not has_exactly(given, ["backend", "authority", "role"]) or not all(isinstance(x, str) for x in given.values()):
        fail("usage", "bad_engineering_file")
    if not all(os.path.isabs(given[k]) for k in ("backend", "authority")):
        fail("usage", "bad_engineering_file")
    return given


def _failed(code: str) -> Json:
    return {"ok": False, "error": {"code": code}, "text": None, "tool_proposals": [], "run": None, "tokens_in": None, "tokens_out": None}


def propose(value: Any, *, env: Mapping[str, str], provider: Any = None) -> Json:
    """provider is for tests. A failed run is an answer with the code of the gateway."""
    v, settings = _checked(value), _settings(env)
    config, sessions = read_json(settings["backend"], "bad_backend_file"), open_sessions(settings["authority"])
    if not isinstance(config, dict):
        fail("usage", "bad_backend_file")
    if [config.get("model_id"), config.get("model_digest")] != [v["model_id"], v["model_digest"]]:
        return _failed("backend_identity_mismatch")
    backend = create_backend(
        config, switch_file=switch_file(env), state_dir=store_dir("attempts", env), provider=provider, timeout_ms=v["timeout_ms"], max_steps=1,
        sessions=sessions)
    if backend is None:
        fail("refused", "no_model_is_qualified")
    try:
        r = asyncio.run(backend.infer(
            messages=v["messages"], schema=v["schema"], classification=v["classification"], role=settings["role"], max_output_tokens=v["max_output_tokens"]))
    finally:
        backend.close()
        for code in dict.fromkeys(sessions.refusals):
            sys.stderr.write(f"authority: {code}\n")
    if not r["ok"]:
        return _failed(r["error"]["code"])
    # The digest of the request is that of the message as the caller sent it, so the answer belongs to this question only.
    run = {
        "request_digest": digest(v), "output_digest": sha256(r["text"]), "model_id": backend.model_id, "model_digest": backend.model_digest,
        "synthetic": backend.synthetic,
    }
    return {
        "ok": True, "error": None, "text": r["text"], "tool_proposals": r["tool_proposals"], "run": run, "tokens_in": r["tokens_in"],
        "tokens_out": r["tokens_out"],
    }
