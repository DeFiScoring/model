"""Damaged signed data gets the same refusal as in the legacy reference. Also run without it: nothing may crash."""

from __future__ import annotations

import base64
import json
import random
from collections.abc import Callable
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from knowledge.damage import NASTY, damaged
from knowledge.knowledge_support import (
    HOUR,
    T0,
    THREE,
    Channel,
    b64,
    code,
    framing_for,
    grant_for,
    iso,
    key,
    node,
)
from knowledge.release_scenarios import decode_payload, private_key
from legacy import needs_legacy

from dsi_intelligence.core.canonical import canonical, digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.knowledge.release._values import parse_json
from dsi_intelligence.knowledge.release.corpus import _sealed
from dsi_intelligence.knowledge.release.envelope import TYPES, open_envelope
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.knowledge.release.record import admission_subject, check_grant, check_record, subject_of_record
from dsi_intelligence.knowledge.release.wire import build_notice, check_manifest, check_notice

WINDOW = {"channel": "synthetic", "at": T0 + 1}
CASES = 1500


@pytest.fixture(scope="module")
def signed(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    ch = Channel(tmp_path_factory.mktemp("damage"), private=private_key())
    _, records = ch.ready(THREE)
    envelope = ch.release(records, keep=False)["envelope"]
    add = {"records": [{"record_id": records[0]["record_id"], "reason_code": "incorrect"}], "generations": [{"generation": 1, "reason_code": "other"}]}
    ch.notice(add, rollback_to={"generation": 2, "manifest_sha256": "b" * 64})
    assert ch.last_notice
    return {
        "record": records[0], "manifest": json.loads(decode_payload(json.loads(envelope))), "notice": ch.last_notice["notice"], "envelope": envelope,
        "grant": grant_for(key("a.md")), "keyring": ch.keyring,
    }


def compare(cases: list[tuple[str, Any]], check: Callable[[Any], Any], script: str) -> None:
    """script: a JavaScript expression that runs the legacy check on x."""
    theirs = node(f"{script}; out(given.map((x) => code(() => f(x))));", [x for _, x in cases])
    assert any(t is None for t in theirs) and any(t is not None for t in theirs)
    for (name, x), legacy in zip(cases, theirs, strict=True):
        assert code(lambda x=x: check(parse_json(json.dumps(x)))) == legacy, name


def _inside(record: dict[str, Any]) -> list[tuple[str, Any]]:
    """Damage inside the JSON that a record holds as text, and in its canonical form."""
    out = []
    for field in ("citation", "grant", "lineage", "original_ids", "supersedes"):
        for name, x in damaged({"x": parse_json(record["data"][field])}, 150, 3):
            if "x" in x:
                try:
                    text = canonical(x["x"])
                except TypeError:  # a number without a canonical form
                    continue
                out.append((f"{field}: {name}", {**record, "data": {**record["data"], field: text}}))
        for text in (json.dumps(parse_json(record["data"][field])), record["data"][field] + " ", "{", "[1.0]", '{"a":1,"a":1}', '["\\ud800"]', "NaN"):
            out.append((f"{field}: {text[:12]}", {**record, "data": {**record["data"], field: text}}))
    return out


@needs_legacy
def test_damaged_records_grants_manifests_and_notices_are_refused_alike(signed: dict[str, Any]) -> None:
    record, wire = "const f = (await load('src/knowledge/release/record'))", "const m = await load('src/knowledge/release/wire')"
    options = f"{{ channel: 'synthetic', at: {WINDOW['at']} }}"
    compare(damaged(signed["record"], CASES, 1), check_record, f"{record}.checkRecord")
    compare(_inside(signed["record"]), check_record, f"{record}.checkRecord")
    compare(damaged(signed["record"], CASES, 2), subject_of_record, f"{record}.subjectOfRecord")
    compare(damaged(signed["grant"], CASES, 1), check_grant, f"{record}.checkGrant")
    compare(damaged(signed["manifest"], CASES, 1), lambda x: check_manifest(x, **WINDOW), f"{wire}, f = (x) => m.checkManifest(x, {options})")
    compare(damaged(signed["notice"], CASES, 1), lambda x: check_notice(x, **WINDOW), f"{wire}, f = (x) => m.checkNotice(x, {options})")


def test_no_damage_makes_a_check_fail_in_another_way_than_with_a_refusal(signed: dict[str, Any]) -> None:
    checks: dict[str, Callable[[Any], Any]] = {
        "record": subject_of_record, "grant": check_grant, "manifest": lambda x: check_manifest(x, **WINDOW), "notice": lambda x: check_notice(x, **WINDOW),
    }
    for name, check in checks.items():
        for _, x in [*damaged(signed[name], 800, 9), *(("whole", x) for x in NASTY)]:
            code(lambda x=x, check=check: check(x))  # anything but a DsiError ends the test
    for x in NASTY:
        assert code(lambda x=x: create_impact_map().register(id="a", kind="chunk", parents=x)) == "artifact_malformed"


def _envelopes(signed: dict[str, Any]) -> list[tuple[str, bytes, Any]]:
    """(what was done, envelope, keyring): changed bytes, fields, payloads, signatures and keys."""
    r, good, ring = random.Random(5), signed["envelope"], signed["keyring"]
    e, out = json.loads(good), [("nothing", good, ring), ("spaces", json.dumps(json.loads(good)).encode(), ring), ("mark", b"\xef\xbb\xbf" + good, ring)]
    for _ in range(300):
        b = bytearray(good)
        b[r.randrange(len(b))] = r.randrange(256)
        out.append(("byte", bytes(b), ring))
    out += [(name, json.dumps(x).encode(), ring) for name, x in damaged(e, 500, 4)]
    sig, order = bytearray(base64.urlsafe_b64decode(e["signature"]["sig"] + "==")), 2**252 + 27742317777372353535851937790883648493

    def with_sig(raw: bytes) -> bytes:
        return json.dumps({**e, "signature": {**e["signature"], "sig": base64.urlsafe_b64encode(raw).rstrip(b"=").decode()}}).encode()

    # The same signature with S + L, which a careless verifier accepts as a second valid signature.
    malleable = bytes(sig[:32]) + (int.from_bytes(sig[32:], "little") + order).to_bytes(32, "little")
    out += [("S+L", with_sig(malleable), ring), ("zero", with_sig(bytes(64)), ring), ("short", with_sig(bytes(sig[:63])), ring)]
    out += [("identity R", with_sig(b"\x01" + bytes(63)), ring)]
    p = 2**255 - 19
    encodings = [*range(0, 4), *range(p - 2, p + 6), 2**255 - 1, *(r.randrange(2**255) for _ in range(40))]
    for y in encodings:
        for sign in (0, 1):
            raw = (y | sign << 255).to_bytes(32, "little")
            for signature in (good, with_sig(b"\x01" + bytes(63)), with_sig(raw + bytes(32))):
                k = {**ring["test-key"], "public_key": base64.urlsafe_b64encode(raw).rstrip(b"=").decode()}
                out.append((f"key {y:x} {sign}", signature, {"test-key": k}))
    out += [(f"keyring {name}", good, x) for name, x in damaged(ring, 300, 6)]
    jwk = {"kty": "OKP", "crv": "Ed25519", "x": ring["test-key"]["public_key"]}
    for name, x in [("jwk", jwk), ("private jwk", {**jwk, "d": "AAAA"}), *damaged({"k": jwk}, 60, 7)]:
        out.append((f"key as {name}", good, {"test-key": {**ring["test-key"], "public_key": x.get("k", x)}}))
    return out


def test_only_the_exact_signed_bytes_under_a_good_key_open(signed: dict[str, Any]) -> None:
    payloads = []
    for name, data, ring in _envelopes(signed):
        try:
            payloads.append((name, open_envelope(data, keyring=ring, type=TYPES["manifest"], at=WINDOW["at"])["payload"]))
        except DsiError:
            continue
    assert len(payloads) > 2
    assert all(p == signed["manifest"] for _, p in payloads), "a damaged envelope gave another payload"
    assert not [name for name, _ in payloads if name.startswith("key ") and not name.startswith("key as")]
    assert not [name for name, _ in payloads if name in ("S+L", "zero", "short", "identity R", "key as private jwk")]


@needs_legacy
def test_every_forged_envelope_and_key_is_refused_with_the_code_of_the_legacy(signed: dict[str, Any]) -> None:
    cases = _envelopes(signed)
    script = (
        "const { openEnvelope, TYPES } = await load('src/knowledge/release/envelope');"
        f"out(given.map(([d, keyring]) => code(() => openEnvelope(new Uint8Array(Buffer.from(d, 'base64')), {{ keyring, type: TYPES.manifest, at: {WINDOW['at']} }}))));"
    )
    theirs = node(script, [[b64(d), ring] for _, d, ring in cases])
    for (name, data, ring), legacy in zip(cases, theirs, strict=True):
        assert code(lambda d=data, k=ring: open_envelope(d, keyring=k, type=TYPES["manifest"], at=WINDOW["at"])) == legacy, name


def test_a_second_signer_cannot_sign_for_the_channel(signed: dict[str, Any]) -> None:
    other = Ed25519PrivateKey.generate()
    e = json.loads(signed["envelope"])
    e["signature"]["sig"] = base64.urlsafe_b64encode(other.sign(f"intel-envelope-v1\n{TYPES['manifest']}\n{e['payload']}".encode())).rstrip(b"=").decode()
    assert code(lambda: open_envelope(json.dumps(e).encode(), keyring=signed["keyring"], type=TYPES["manifest"], at=WINDOW["at"])) == "signature_invalid"


@needs_legacy
def test_framings_and_additions_to_a_notice_give_the_same_digest_or_refusal() -> None:
    candidate = {"candidate_id": "cnd_x", "citation": {}, "passage_digest": "", "source_state": "", "access_class": "", "lineage": []}
    framings = damaged(framing_for(claim="claim.a", stance="supports", depends_on=["doc.b", "doc.a"]), 600, 8)
    head = "const { digest } = await load('src/lib/canonical'), d = (fn) => { try { return digest(fn()); } catch (e) { return e.code ?? e.name; } };"
    theirs = node(
        f"{head} const m = await load('src/knowledge/release/record');"
        "out(given.framings.map((framing) => d(() => m.admissionSubject({ candidate: given.candidate, grant: {}, framing }))));",
        {"candidate": candidate, "framings": [x for _, x in framings]},
    )

    def mine(run: Callable[[], Any]) -> str:
        try:
            return digest(run())
        except DsiError as e:
            return e.code

    for (name, x), legacy in zip(framings, theirs, strict=True):
        got = mine(lambda x=x: admission_subject(candidate=candidate, grant={}, framing=parse_json(json.dumps(x))))
        # The legacy throws a TypeError for a missing field, or digests something that every record check refuses later.
        assert got == legacy or got == "framing_malformed", (name, got, legacy)
    adds = damaged({
        "records": [{"record_id": "doc.x", "reason_code": "incorrect"}, {"record_id": "doc.y", "reason_code": "other", "digest": f"sha256:{'a' * 64}"}],
        "generations": [{"generation": 3, "reason_code": "poisoned"}, {"generation": 2, "reason_code": "other"}],
    }, 800, 9)
    window = {"channel": "synthetic", "issued_at": iso(T0), "expires_at": iso(T0 + HOUR)}
    theirs = node(
        f"{head} const m = await load('src/knowledge/release/wire'); out(given.adds.map((add) => d(() => m.buildNotice({{ ...given.window, add }}))));",
        {"window": window, "adds": [x for _, x in adds]},
    )
    for (name, x), legacy in zip(adds, theirs, strict=True):
        assert mine(lambda x=x: build_notice(**window, add=parse_json(json.dumps(x)))) == legacy, name


@needs_legacy
def test_a_seal_is_judged_as_by_the_legacy_helper() -> None:
    script = """
        const { seal, sealed } = await load("src/validation/kernel/canonical");
        out(given.map(([body, change]) => { const s = { ...seal(body), ...change }; return [s, sealed(s)]; }));
    """
    values = [x for x in NASTY if x is not None]
    bodies = [{"schema": "x", "v": v, "\U0001f600": 1, "\uffff": 2} for v in values]
    jobs = [[b, c] for b in bodies for c in ({}, {"v": "other"}, {"digest": "0" * 64}, {"digest": None}, {"digest": ["a" * 64]}, {"digest": "A" * 64})]
    theirs = node(script, json.loads(json.dumps(jobs)))
    assert {x[1] for x in theirs} == {True, False}
    for i, (value, want) in enumerate(theirs):
        assert _sealed(parse_json(json.dumps(value))) is want, i
    assert not any(_sealed(x) for x in (None, "x", [], 1, True))
