"""Calls the pinned JavaScript reference, so a port can be compared with it. Test-only, and gone after the cutover.

DSI_LEGACY_REPO names a checkout of the reference revision with its packages installed. Without it these tests are skipped,
and a skipped test is not a pass: the committed vectors in tests/fixtures are what every run checks.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any

import pytest

ROOT = os.environ.get("DSI_LEGACY_REPO")
needs_legacy = pytest.mark.skipif(not ROOT, reason="set DSI_LEGACY_REPO to a checkout of the legacy reference")

# One generic call bridge. No rule of the port is written here.
_BRIDGE = (
    'import { readFileSync } from "node:fs"; const { root, calls } = JSON.parse(readFileSync(0, "utf8")); const out = [];'
    "for (const [file, name, args] of calls) { const m = await import(`${root}/${file}`);"
    "try { const f = m[name]; const v = typeof f === 'function' ? await f(...args) : f; out.push({ ok: v === undefined ? null : v }); }"
    "catch (e) { out.push({ error: e.code ?? e.name }); } } process.stdout.write(JSON.stringify(out));"
)


def legacy(calls: list[tuple[str, str, list[Any]]]) -> list[dict[str, Any]]:
    """[(file, exported name, arguments)] -> [{ok} or {error}]. Arguments and results are JSON."""
    r = subprocess.run(
        ["node", "--no-warnings", "--input-type=module", "-e", _BRIDGE], input=json.dumps({"root": ROOT, "calls": calls}).encode(),
        capture_output=True, check=True,
    )
    return json.loads(r.stdout)
