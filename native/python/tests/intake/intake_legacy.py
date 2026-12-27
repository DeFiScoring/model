"""Runs the legacy intake on the same input. Bytes go over as base64. Test-only, and gone after the cutover."""

from __future__ import annotations

import base64
import json
import subprocess
from typing import Any

from legacy import ROOT

# Codes are reported as the legacy parse process reported them: anything without a stable name is a parser error.
_COMMON = r"""
import { readFileSync } from "node:fs";
const { root, given } = JSON.parse(readFileSync(0, "utf8"));
const un = (s) => new Uint8Array(Buffer.from(s, "base64"));
const at = (f) => import(`${root}/${f}`);
const attempt = (fn) => { try { return { ok: fn() ?? null }; } catch (e) { return { error: typeof e.code === "string" && /^[a-z][a-z0-9_]*$/.test(e.code) ? e.code : "parser_error" }; } };
const say = (v) => process.stdout.write(JSON.stringify(v));
"""


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def node(code: str, given: Any) -> Any:
    """code reads `given` and calls say(result). un() decodes bytes, and attempt() catches a refusal."""
    r = subprocess.run(
        ["node", "--no-warnings", "--input-type=module", "-e", _COMMON + code], input=json.dumps({"root": ROOT, "given": given}).encode(), capture_output=True,
    )
    assert r.returncode == 0, r.stderr.decode()[-2000:]
    return json.loads(r.stdout)
