"""Writes the shared test vectors. The answers come from the frozen JavaScript version, never from a native program.

    python3 migration/contracts/generate.py --legacy CHECKOUT [--check]

The inputs are in this file. What the JavaScript version cannot answer (the strict reader, exact amounts and the
process protocol are new) has its answer written here by hand.
"""

import argparse
import base64
import copy
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "oracle"))
from legacy import REFERENCE, LegacyError, Oracle, call  # noqa: E402

CANONICAL = "src/lib/canonical.mjs"
CONTRACTS = "src/contracts/index.mjs"
ENVELOPE = "src/authority/envelope.mjs"
TYPE = "application/vnd.dsi.authorization.v1+json"

# name, JSON text, refusal of the strict reader or None
DOCUMENTS: list[tuple[str, str, str | None]] = [
    ("null", "null", None),
    ("true", "true", None),
    ("empty-text", '""', None),
    ("empty-array", "[]", None),
    ("empty-object", "{}", None),
    ("empty-nested", '{"a":[],"b":{},"c":[{}]}', None),
    ("space", ' \t\r\n{ "a" : [ 1 , 2 ] }\n', None),
    ("null-is-not-missing", '{"a":null}', None),
    ("order", '{"b":1,"a":2,"B":3,"_":4,"":5}', None),
    ("order-utf16-units", '{"\\ue000":1,"\\ud83d\\ude00":2,"z":3,"\\uffff":4}', None),
    ("order-array-index", '{"10":1,"9":2,"a":3,"01":4,"-1":5,"4294967295":6,"4294967294":7,"1.5":8}', None),
    ("name-proto", '{"__proto__":{"a":1},"constructor":2}', None),
    ("not-normalized", '["\\u00e9","e\\u0301"]', None),
    ("escapes", '"\\u0000\\u0001\\b\\t\\n\\u000b\\f\\r\\u001f\\u007f\\u0080\\"\\\\\\/"', None),
    ("line-separators", '"\\u2028\\u2029"', None),
    ("emoji", '"\\ud83d\\ude80 \u2764\ufe0f \U0001f680"', None),
    ("integer-safe", "[0,1,-1,9007199254740991,-9007199254740991]", None),
    ("integer-forms", "[1.0,10e-1,1E2,100e-2,-0,-0.0,0e5]", None),
    ("fraction", "[0.1,0.25,1.5,-2.75,123456.789,0.30000000000000004]", None),
    ("fraction-tie", "[2051889818556.2812,844881044507240.2,83917143298907.12,-2051889818556.2812]", None),
    ("small", "[0.000001,0.0000012,1e-7,1.5e-7,5e-324,2.2250738585072014e-308]", None),
    ("nested-wire-identity", r'{"\uffff":{"amount":"9007199254740993"},"\ud83d\ude80":[1e-7,-0,null],"v":"a\/b"}', None),
    ("nested-wire-identity-equivalent", '{"v":"a/b","🚀":[0.00000010,0,null],"\uffff":{"amount":"9007199254740993"}}', None),
    ("distinct-composed-names", r'{"\u00e9":1,"e\u0301":2}', None),
    ("decimal-integer-maximum", "9007199254740991.0", None),
    ("signed-fraction-at-decimal-cutovers", "[-0.000001,-0.0000001,-5e-324]", None),
    ("integer-above-safe", "9007199254740992", "unsafe_integer"),
    ("integer-below-safe", "-9007199254740992", "unsafe_integer"),
    ("integer-loses-digits", "9007199254740993", "unsafe_integer"),
    ("integer-exponent", "1e21", "unsafe_integer"),
    ("integer-large", "[100000000000000000000,123456789012345680000,1e20,1.2e21,1e300]", "unsafe_integer"),
    ("double-largest", "1.7976931348623157e308", "unsafe_integer"),
    ("fraction-loses-digits", "0.1234567890123456789", "inexact_number"),
    ("fraction-lost", "1.00000000000000000000001", "inexact_number"),
    ("underflow", "1e-400", "number_out_of_range"),
    ("overflow", "1e400", "number_out_of_range"),
    ("name-twice", '{"a":1,"a":2}', "duplicate_name"),
    ("name-twice-escaped", '{"a":1,"\\u0061":2}', "duplicate_name"),
    ("nested-supplementary-name-twice", r'{"scope":{"\ud83d\ude80":1,"🚀":2}}', "duplicate_name"),
    ("surrogate-high", '"\\ud800"', "lone_surrogate"),
    ("surrogate-low", '"\\udc00"', "lone_surrogate"),
    ("surrogate-reversed", '"\\ude00\\ud83d"', "lone_surrogate"),
    ("surrogate-in-name", '{"\\ud800":1}', "lone_surrogate"),
    ("depth-64", "[" * 64 + "]" * 64, None),
    ("depth-65", "[" * 65 + "]" * 65, "nested_too_deep"),
]
# name, bytes, refusal. No reader accepts these.
MALFORMED: list[tuple[str, bytes, str]] = [
    ("empty", b"", "malformed_json"),
    ("only-space", b" \n", "malformed_json"),
    ("cut", b'{"a":1', "malformed_json"),
    ("cut-text", b'"a', "malformed_json"),
    ("cut-escape", b'"\\u12"', "malformed_json"),
    ("escape-with-sign", b'"\\u+123"', "malformed_json"),
    ("escape-unknown", b'"\\x41"', "malformed_json"),
    ("control-character", b'"a\nb"', "malformed_json"),
    ("two-values", b"1 2", "malformed_json"),
    ("comma-at-end", b"[1,]", "malformed_json"),
    ("comma-at-end-of-object", b'{"a":1,}', "malformed_json"),
    ("name-without-quotes", b"{a:1}", "malformed_json"),
    ("single-quotes", b"'a'", "malformed_json"),
    ("comment", b"1 // one", "malformed_json"),
    ("leading-zero", b"01", "malformed_json"),
    ("plus", b"+1", "malformed_json"),
    ("no-digit-before-point", b".5", "malformed_json"),
    ("no-digit-after-point", b"1.", "malformed_json"),
    ("no-exponent", b"1e", "malformed_json"),
    ("not-a-number", b"NaN", "malformed_json"),
    ("infinity", b"-Infinity", "malformed_json"),
    ("hexadecimal", b"0x10", "malformed_json"),
    ("wrong-case", b"True", "malformed_json"),
    ("other-space", b"\xc2\xa01", "malformed_json"),
    ("byte-order-mark", b"\xef\xbb\xbf1", "byte_order_mark"),
    ("byte-ff", b'"\xff"', "invalid_utf8"),
    ("overlong", b'"\xc0\xaf"', "invalid_utf8"),
    ("surrogate-bytes", b'"\xed\xa0\x80"', "invalid_utf8"),
    ("cut-character", b'"\xe2\x82', "invalid_utf8"),
    ("beyond-unicode-range", b'"\xf4\x90\x80\x80"', "invalid_utf8"),
    ("null-after-document", b'null\x00', "malformed_json"),
    ("stray-colon", b'{"a"::1}', "malformed_json"),
    ("truncated-signed-exponent", b"1e-", "malformed_json"),
]
TIMES = [
    "1970-01-01T00:00:00Z", "1970-01-01T00:00:00.001Z", "1969-12-31T23:59:59.999Z", "2026-01-01T00:00:00Z", "2024-02-29T12:30:45.678Z",
    "2000-02-29T00:00:00Z", "0000-01-01T00:00:00Z", "0000-02-29T00:00:00Z", "9999-12-31T23:59:59.999Z", "2026-02-29T00:00:00Z", "1900-02-29T00:00:00Z",
    "2026-04-31T00:00:00Z", "2026-00-10T00:00:00Z", "2026-13-01T00:00:00Z", "2026-01-00T00:00:00Z", "2026-01-32T00:00:00Z", "2026-01-01T24:00:00Z",
    "2026-01-01T23:59:60Z", "2026-01-01T23:60:00Z", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00", "2026-01-01 00:00:00Z", "2026-01-01T00:00:00z",
    "2026-01-01T00:00:00.1Z", "2026-01-01T00:00:00.1234Z", "2026-1-1T00:00:00Z", "2026-01-01", "soon", "",
]  # fmt: skip
SCOPES: list[tuple[str, list[str]]] = [
    ("src/a.mjs", ["src/"]), ("src-other/a.mjs", ["src/"]), ("src/a.mjs.bak", ["src/a.mjs"]), ("src/a.mjs", ["src/a.mjs"]), ("src/a", []),
    ("src/app/../../.github/ci.yml", ["src/app/", "/", ""]), ("src/app/..", ["src/app/", "src/app/.."]), ("src/app/./a", ["src/app/"]),
    ("src/app//a", ["src/app/"]), ("src/app/a\\..\\b", ["src/app/"]), ("src/app/a\0", ["src/app/"]), ("/src/app/a", ["src/app/", "/"]), ("", ["", "/"]),
    ("a/\u2028/../../x", ["a/"]), ("a\u2028", ["a\u2028"]), ("src/app/a..b.mjs", ["src/app/"]), ("src/app/.env", ["src/app/"]),
    ("src/app/[id].ts", ["src/app/"]), ("src/app/b/", ["src/app/"]), ("a/Gr\u00f6\u00dfe.md", ["a/"]), ("a/...", ["a/"]), ("src", ["src/"]),
]  # fmt: skip
SHA, OTHER = "a" * 64, {"id": "actor.other", "role": "security-reviewer", "kind": "human"}
MODEL = {"id": "actor.model", "role": "repository-analyst", "kind": "model"}
DELETE = {"$delete": True}


def check(name: str, outcome: str, code: int | None, required: bool = True) -> dict[str, Any]:
    return {"id": name, "argv": None, "required": required, "outcome": outcome, "exit_code": code, "output_digest": None}


def counts(passed: int = 0, failed: int = 0, skipped: int = 0, not_run: int = 0) -> dict[str, int]:
    return {"passed": passed, "failed": failed, "skipped": skipped, "not_run": not_run}


LEASE = {"worktree": "worktree.one", "holder": "actor.one", "fencing_token": 1, "expires_at": "2026-01-02T00:00:00Z"}
# contract, name, changes of the sample as JSON pointer to value
CHANGES: list[tuple[str, str, dict[str, Any]]] = [
    *[(c, "sample", {}) for c in ("task", "evidence", "citation", "permission", "decision", "receipt")],
    *[(c, "unknown-field", {"/surprise": 1}) for c in ("task", "evidence", "citation", "permission", "decision", "receipt")],
    *[(c, "missing-schema", {"/schema": DELETE}) for c in ("task", "evidence", "citation", "permission", "decision", "receipt")],
    *[(c, "next-version", {"/schema": f"dsi.{c}.v2"}) for c in ("task", "evidence", "citation", "permission", "decision", "receipt")],
    *[(c, "whole-value-null", {"": None}) for c in ("task", "evidence", "citation", "permission", "decision", "receipt")],
    ("citation", "path-escapes", {"/path": "a/../../b"}),
    ("citation", "path-of-directory", {"/path": "a/"}),
    ("citation", "path-with-brackets", {"/path": "src/[id].ts"}),
    ("citation", "path-longest", {"/path": "\U0001f680" * 512}),
    ("citation", "path-too-long", {"/path": "\U0001f680" * 513}),
    ("citation", "lines-reversed", {"/start_line": 9}),
    ("citation", "bytes-empty", {"/end_byte": 0}),
    ("citation", "line-is-fraction", {"/start_line": 1.5}),
    ("citation", "line-is-text", {"/start_line": "1"}),
    ("citation", "line-is-zero", {"/start_line": 0}),
    ("evidence", "model-output-trusted", {"/kind": "model-output"}),
    ("evidence", "model-reviews-itself", {"/produced_by": MODEL}),
    ("evidence", "untrusted-admitted", {"/trust": "untrusted"}),
    ("evidence", "no-provenance", {"/citations": []}),
    ("evidence", "own-parent", {"/parents": ["evidence.one"]}),
    ("evidence", "nested-citation", {"/citations/0/end_line": 0}),
    ("evidence", "nested-rule", {"/citations/0/start_line": 5}),
    ("evidence", "parents-repeated", {"/parents": ["evidence.two", "evidence.two"]}),
    ("task", "read-only-writes", {"/mode": "read-only"}),
    ("task", "read-only", {"/mode": "read-only", "/scope/write": []}),
    ("task", "read-only-with-lease", {"/mode": "read-only", "/scope/write": [], "/lease": LEASE}),
    ("task", "write-without-scope", {"/scope/write": []}),
    ("task", "running-without-lease", {"/state": "running"}),
    ("task", "running", {"/state": "running", "/lease": LEASE}),
    ("task", "ended-without-reason", {"/state": "expired"}),
    ("task", "ended-with-lease", {"/state": "expired", "/terminal_reason": "too_late", "/lease": LEASE}),
    ("task", "reason-too-early", {"/terminal_reason": "cancelled"}),
    ("task", "needs-itself", {"/depends_on": ["task.one"]}),
    ("task", "own-parent", {"/parent": "task.one"}),
    ("task", "lease-without-token", {"/lease": {"worktree": "worktree.one"}}),
    ("task", "scope-with-star", {"/scope/read": ["src/**"]}),
    ("task", "budget-negative", {"/budget/max_tokens": -1}),
    ("task", "budget-as-double", {"/budget/max_tokens": 5.0}),
    ("task", "updated-before-created", {"/updated_at": "2025-12-31T23:59:59.999Z"}),
    ("task", "date-of-lease-impossible", {"/state": "running", "/lease": {**LEASE, "expires_at": "2026-02-30T00:00:00Z"}}),
    ("permission", "expires-first", {"/expires_at": "2025-01-01T00:00:00Z"}),
    ("permission", "bad-digest", {"/tool/digest": "A" * 64}),
    ("decision", "date-impossible", {"/decided_at": "2026-02-30T00:00:00Z"}),
    ("decision", "date-malformed", {"/decided_at": "2026-02-01"}),
    ("decision", "expires-first", {"/expires_at": "2025-01-01T00:00:00Z"}),
    ("decision", "approved-by-model", {"/decided_by": MODEL}),
    ("decision", "permission-by-model", {"/decided_by": MODEL, "/kind": "permission", "/policy_digest": SHA}),
    ("decision", "permission-without-policy", {"/kind": "permission", "/decided_by": {"id": "a.b", "role": "capability-broker", "kind": "tool"}}),
    ("decision", "permission-by-broker", {"/kind": "permission", "/policy_digest": SHA, "/decided_by": {"id": "a.b", "role": "capability-broker", "kind": "tool"}}),
    ("decision", "broker-is-human", {"/decided_by": {"id": "a.b", "role": "capability-broker", "kind": "human"}}),
    ("decision", "outcome-unknown", {"/outcome": "maybe"}),
    ("decision", "evidence-repeated", {"/evidence_ids": ["a.b", "a.b"]}),
    ("receipt", "skip-hidden", {"/checks/1": check("check.two", "skipped", None), "/counts": counts(passed=1, skipped=1)}),
    ("receipt", "skip-reported", {"/checks/1": check("check.two", "skipped", None), "/counts": counts(passed=1, skipped=1), "/result": "incomplete"}),
    ("receipt", "optional-skip", {"/checks/1": check("check.two", "skipped", None, False), "/counts": counts(passed=1, skipped=1)}),
    ("receipt", "failure-hidden", {"/checks/1": check("check.two", "failed", 1), "/counts": counts(passed=1, failed=1)}),
    ("receipt", "counts-wrong", {"/counts": counts(passed=9)}),
    ("receipt", "own-verifier", {"/verifier/id": "actor.writer"}),
    ("receipt", "passed-with-exit-1", {"/checks/0/exit_code": 1}),
    ("receipt", "check-repeated", {"/checks/1": check("check.unit", "passed", 0), "/counts": counts(passed=2)}),
    ("receipt", "no-checks", {"/checks": [], "/counts": counts()}),
    ("receipt", "nothing-passed", {"/checks/0/outcome": "not_run", "/counts": counts(not_run=1)}),
]
SUBJECT = {"patch": "synthetic", "files": 1}
ASKS: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
    ("allowed", {}, {}),
    ("first-moment", {}, {"at": "2026-01-01T00:00:00Z"}),
    ("last-moment", {}, {"at": "2026-01-07T23:59:59.999Z"}),
    ("expired", {}, {"at": "2026-01-08T00:00:00Z"}),
    ("too-early", {}, {"at": "2025-12-31T23:59:59.999Z"}),
    ("no-time", {}, {"at": "soon"}),
    ("other-subject", {}, {"subject": {**SUBJECT, "files": 2}}),
    ("other-subject-kind", {}, {"subjectKind": "release"}),
    ("other-kind", {}, {"kind": "review"}),
    ("abstained", {"/outcome": "abstain"}, {}),
    ("denied", {"/outcome": "deny"}, {}),
    ("invalid", {"/decided_by": MODEL}, {}),
    ("missing", {"": None}, {}),
]
MAX = str(2**256 - 1)
# text, integer_string, decimal_string, uint256
AMOUNTS: list[tuple[str, bool, bool, bool]] = [
    ("0", True, True, True), ("1", True, True, True), ("-1", True, True, False), ("9007199254740993", True, True, True), (MAX, True, True, True),
    (str(2**256), True, True, False), ("9" * 78, True, True, False), ("9" * 79, False, False, False), ("0.1", False, True, False), ("-0.000000000000000001", False, True, False),
    ("1234567.89", False, True, False), ("0." + "0" * 77 + "1", False, True, False), ("0." + "0" * 78 + "1", False, False, False), ("1.0", False, False, False),
    ("0.0", False, False, False), ("-0", False, False, False), ("-0.0", False, False, False), ("00", False, False, False), ("01", False, False, False),
    ("+1", False, False, False), ("1e3", False, False, False), ("1,000", False, False, False), (" 1", False, False, False), ("1\n", False, False, False),
    ("", False, False, False), ("-", False, False, False), (".5", False, False, False), ("5.", False, False, False), ("1.2.3", False, False, False),
    ("\u0661", False, False, False), ("NaN", False, False, False), ("0x10", False, False, False),
]  # fmt: skip


def change(value: Any, changes: dict[str, Any]) -> Any:
    """Applies the changes of a vector. The last part of a pointer may be one past the end of an array."""
    value = copy.deepcopy(value)
    for pointer, new in changes.items():
        if not pointer:
            value = new
            continue
        *path, last = pointer[1:].split("/")
        at = value
        for part in path:
            at = at[int(part)] if isinstance(at, list) else at[part]
        if new == DELETE:
            del at[last]
        elif isinstance(at, list):
            at[int(last) :] = [new]
        else:
            at[last] = new
    return value


def canonical_ascii(value: Any) -> str:
    """Enough for the hand-written messages below: names in ASCII, no fraction."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha(value: Any) -> str:
    return hashlib.sha256(canonical_ascii(value).encode()).hexdigest()


def documents(oracle: Oracle) -> dict[str, Any]:
    asks = [call(CANONICAL, f, {"$json": text}) for _, text, _ in DOCUMENTS for f in ("canonical", "digest", "pretty")]
    answers = oracle.ask(asks)
    accepted = []
    for i, (name, text, strict) in enumerate(DOCUMENTS):
        old = [None if isinstance(a, LegacyError) else a for a in answers[3 * i : 3 * i + 3]]
        accepted.append({"name": name, "text": text, "strict": strict, "canonical": old[0], "digest": old[1], "pretty": old[2]})
    if any(c["canonical"] is None and c["strict"] is None for c in accepted):
        raise SystemExit("a document that the strict reader accepts has no legacy answer")
    refused = [{"name": n, "base64": base64.b64encode(b).decode(), "strict": code} for n, b, code in MALFORMED]
    return {"accepted": accepted, "refused": refused}


def contracts(oracle: Oracle) -> dict[str, Any]:
    samples = oracle.ask([{"module": "test/support/samples.mjs", "export": "samples"}])[0]
    values = [change(samples[contract], changes) for contract, _, changes in CHANGES]
    found = oracle.ask([call(CONTRACTS, "problems", c[0], v) for c, v in zip(CHANGES, values, strict=True)])
    cases = [{"contract": c, "name": n, "changes": ch, "problems": p} for (c, n, ch), p in zip(CHANGES, found, strict=True)]
    base = {**samples["decision"], "subject": {"kind": "patch", "digest": sha(SUBJECT)}}
    ask = {"kind": "human-approval", "subjectKind": "patch", "subject": SUBJECT, "at": "2026-01-02T00:00:00Z"}
    rows = [(n, change(base, changes), {**ask, **other}) for n, changes, other in ASKS]
    said = oracle.ask([call(CONTRACTS, "decisionAllows", d, a) for _, d, a in rows])
    decisions = [{"name": n, "decision": d, "ask": a, "reason": s["reason"]} for (n, d, a), s in zip(rows, said, strict=True)]
    inside = oracle.ask([call(CONTRACTS, "inScope", p, s) for p, s in SCOPES])
    scopes = [{"path": p, "scopes": s, "inside": i} for (p, s), i in zip(SCOPES, inside, strict=True)]
    return {"samples": samples, "cases": cases, "decisions": decisions, "scopes": scopes}


def times(oracle: Oracle) -> dict[str, Any]:
    # JSON has no NaN, so the oracle returns null for a time that is not valid.
    answers = oracle.ask([call(CONTRACTS, "utcMillis", t) for t in TIMES])
    return {"cases": [{"text": t, "millis": m} for t, m in zip(TIMES, answers, strict=True)]}


def signatures(oracle: Oracle) -> dict[str, Any]:
    """Ed25519 is deterministic, so the legacy code gives one answer for a key. The key is made from a public sentence."""
    seed = hashlib.sha256(b"dsi test vector key, not a secret").digest()
    der = base64.b64encode(bytes.fromhex("302e020100300506032b657004220420") + seed).decode()
    private = {"$call": call("node:crypto", "createPrivateKey", {"key": {"$bytes": der}, "format": "der", "type": "pkcs8"})}
    public = {"$call": call("node:crypto", "createPublicKey", private)}
    statements = [
        {"schema": "dsi.authorization.v1", "note": "synthetic"},
        {"item": None, "values": {"a": "\u00e9", "b": "e\u0301", "exact": "-0.000000000000000001"}},
        {"\U0001f600": 1, "\ue000": 2, "amount": MAX},
    ]
    sealed = oracle.ask([call(ENVELOPE, "sealStatement", s, {"keyid": "key.vector", "privateKey": private}) for s in statements])
    opened = oracle.ask([call(ENVELOPE, "openEnvelope", e, public) for e in sealed])
    if opened != statements:
        raise SystemExit("the legacy code does not open its own envelope")
    cases = []
    for s, e in zip(statements, sealed, strict=True):
        body = base64.b64decode(e["payload"])
        pae = f"DSSEv1 {len(TYPE)} {TYPE} {len(body)} ".encode() + body
        cases.append({"statement": s, "envelope": e, "pae_base64": base64.b64encode(pae).decode()})
    other_type = "application/vnd.dsi.other.v1+json"
    other = f"DSSEv1 {len(other_type)} {other_type} {len(body)} ".encode() + body
    return {"seed_hex": seed.hex(), "payload_type": TYPE, "cases": cases, "other_type": {"payload_type": other_type, "pae_base64": base64.b64encode(other).decode()}}


def messages() -> dict[str, Any]:
    text = {"text": "[1, 2]"}
    fields = {"input": text, "input_digest": sha(text), "deadline_ms": 5000}
    request = {"schema": "dsi.process-request.v1", "id": "request.one", "command": "canonical.digest", "revision": None, **fields}
    answer = {"schema": "dsi.process-response.v1", "id": "request.one", "input_digest": sha(text), "output": [1, 2], "output_digest": sha([1, 2]), "error": None}
    failure = {**answer, "output": None, "output_digest": None, "error": {"kind": "refused", "code": "not_allowed"}}
    q, r = "process-request", "process-response"
    rows: list[tuple[str, str, Any, list[str]]] = [
        (q, "request", request, []),
        (q, "request-with-revision", {**request, "revision": "a" * 40}, []),
        (q, "longest-id-and-command", {**request, "id": "a" * 128, "command": "t" * 128}, []),
        (q, "identifier-separators", {**request, "id": "job.part_1:Ab-2"}, []),
        (q, "id-too-long", {**request, "id": "a" * 129}, ["schema:/id:maxLength"]),
        (q, "id-empty-segment", {**request, "id": "a..b"}, ["schema:/id:pattern"]),
        (q, "command-too-long", {**request, "command": "t" * 129}, ["schema:/command:maxLength"]),
        (q, "input-null", {**request, "input": None, "input_digest": sha(None)}, []),
        (q, "input-missing", {k: v for k, v in request.items() if k != "input"}, ["schema:/:required"]),
        (q, "revision-missing", {k: v for k, v in request.items() if k != "revision"}, ["schema:/:required"]),
        (q, "next-version", {**request, "schema": "dsi.process-request.v2"}, ["schema:/schema:const"]),
        (q, "unknown-field", {**request, "authorized": True}, ["schema:/:additionalProperties"]),
        (q, "input-changed", {**request, "input": {"text": "[1, 3]"}}, ["rule:input_digest_mismatch"]),
        (q, "no-deadline", {**request, "deadline_ms": 0}, ["schema:/deadline_ms:minimum"]),
        (q, "shortest-deadline", {**request, "deadline_ms": 1}, []),
        (q, "longest-deadline", {**request, "deadline_ms": 3_600_000}, []),
        (q, "fractional-deadline", {**request, "deadline_ms": 1.5}, ["schema:/deadline_ms:type"]),
        (q, "boolean-deadline", {**request, "deadline_ms": True}, ["schema:/deadline_ms:type"]),
        (q, "deadline-too-long", {**request, "deadline_ms": 3_600_001}, ["schema:/deadline_ms:maximum"]),
        (q, "short-revision", {**request, "revision": "a" * 7}, ["schema:/revision:anyOf", "schema:/revision:pattern", "schema:/revision:type"]),
        (q, "bad-command", {**request, "command": "../sh"}, ["schema:/command:pattern"]),
        (r, "answer", answer, []),
        (r, "uppercase-input-digest", {**answer, "input_digest": "A" * 64}, ["schema:/input_digest:pattern"]),
        (r, "error-missing", {k: v for k, v in answer.items() if k != "error"}, ["schema:/:required"]),
        (r, "answer-null", {**answer, "output": None, "output_digest": sha(None)}, []),
        (r, "answer-changed", {**answer, "output": [1, 3]}, ["rule:output_digest_mismatch"]),
        (r, "answer-without-digest", {**answer, "output_digest": None}, ["rule:output_digest_mismatch"]),
        (r, "failure", failure, []),
        (r, "failure-with-output", {**failure, "output": 1}, ["rule:error_with_output"]),
        (r, "failure-with-output-digest", {**failure, "output_digest": sha(None)}, ["rule:error_with_output"]),
        (r, "failure-of-unknown-kind", {**failure, "error": {"kind": "retry", "code": "a"}}, ["schema:/error/kind:enum", "schema:/error:anyOf", "schema:/error:type"]),
        # The error fits none of the two alternatives, an object or null, so both are named.
        (r, "failure-with-text", {**failure, "error": {"kind": "failed", "code": "a", "message": "x"}}, [f"schema:/error:{k}" for k in ("additionalProperties", "anyOf", "type")]),
        (r, "next-version", {**answer, "schema": "dsi.process-response.v2"}, ["schema:/schema:const"]),
    ]
    return {"cases": [{"message": m, "name": n, "value": v, "problems": p} for m, n, v, p in rows]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    oracle = Oracle(args.legacy.resolve())
    exact = [{"text": t, "integer_string": i, "decimal_string": d, "uint256": u} for t, i, d, u in AMOUNTS]
    files = {
        "documents": documents(oracle), "contracts": contracts(oracle), "times": times(oracle), "signatures": signatures(oracle),
        "messages": messages(), "exact": {"cases": exact},
    }  # fmt: skip
    different = []
    for name, body in files.items():
        path = HERE / "vectors" / f"{name}.v1.json"
        text = json.dumps({"schema": f"dsi.vectors.{name}.v1", "oracle": REFERENCE, **body}, indent=1, ensure_ascii=True) + "\n"
        if args.check and (not path.exists() or path.read_text() != text):
            different.append(path.name)
        if not args.check:
            path.write_text(text)
    print("differs: " + ", ".join(different) if different else "vectors ok")
    return 4 if different else 0


if __name__ == "__main__":
    sys.exit(main())
