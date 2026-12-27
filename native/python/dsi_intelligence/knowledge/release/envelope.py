"""Signed envelopes, wire-compatible with the website's intel.signed-envelope v1.

Written from the published format. Nothing is imported from the website.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from ...core.canonical import canonical, sha256
from ...core.errors import DsiError, refuse
from ...core.jsre import js
from ...core.kit import has_exactly
from ._values import ms, one, parse_json

TYPES: Mapping[str, str] = MappingProxyType({"manifest": "intel.release-manifest.v1", "notice": "intel.revocation-notice.v1"})
MAX_BYTES = 4 * 1024 * 1024
_P = 2**255 - 19
# y coordinates of the points of small order. A key there accepts forged signatures.
_SMALL_ORDER = frozenset({
    0, 1, _P - 1,
    0x05FC536D880238B13933C6D305ACDFD5F098EFF289F4C345B027B2C28F95E826,
    0x7A03AC9277FDC74EC6CC392CFA53202A0F67100D760B3CBA4FD84D3D706A17C7,
})
# read_pinned() has a parameter with the name of the function.
_digest = sha256
_BASE64URL = js(r"^[A-Za-z0-9_-]+$")
# An escaped surrogate with an odd number of backslashes. After an even number, the text only talks about one.
_LONE_SURROGATE = js(r"(?<!\\)(?:\\\\)*\\u[dD][89a-fA-F]")


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode(s: object) -> bytes:
    """One byte string has one spelling. Loose trailing bits are refused."""
    if isinstance(s, str) and _BASE64URL.search(s):
        try:
            data = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
        except binascii.Error:
            data = b""
        if data and _encode(data) == s:
            return data
    refuse("envelope_malformed", "base64url")


def _message(type: str, payload: str) -> bytes:
    return f"intel-envelope-v1\n{type}\n{payload}".encode()


def parse_canonical(data: bytes, code: str) -> Any:
    """Parses canonical JSON bytes, or refuses: two parsers must never read one object differently."""
    try:
        text = bytes(data).decode("utf-8")
        value = parse_json(text)
        same = canonical(value) == text and not _LONE_SURROGATE.search(text)
    except (ValueError, TypeError, RecursionError):
        same = False
    if not same:
        refuse(code, "not canonical JSON")
    return value


def _public_key(keyring: Any, key_id: Any, at: float) -> Ed25519PublicKey:
    k = keyring.get(key_id) if isinstance(keyring, Mapping) and isinstance(key_id, str) else None
    if not isinstance(k, Mapping):
        refuse("key_unknown")
    if k.get("identity") != "release":
        refuse("key_wrong_identity")
    if k.get("status") not in ("active", "retiring"):
        refuse("key_not_usable")
    if not ms(k.get("not_before")) <= at < ms(k.get("not_after")):
        refuse("key_outside_window")
    x = k.get("public_key")
    if isinstance(x, Mapping):
        # A key with "d" is a private key. It must not lie in a keyring.
        x = x.get("x") if x.get("kty") == "OKP" and x.get("crv") == "Ed25519" and "d" not in x else None
    raw = _decode(x)
    y = int.from_bytes(raw, "little") & (2**255 - 1)
    if len(raw) != 32 or y >= _P or y in _SMALL_ORDER:
        refuse("key_weak")
    return Ed25519PublicKey.from_public_bytes(raw)


def _json(data: Any) -> Any:
    """The outer JSON. It needs no canonical form, because only the payload is signed."""
    try:
        return parse_json(bytes(data).decode("utf-8").removeprefix("\ufeff"))
    except (ValueError, TypeError, RecursionError):
        refuse("envelope_malformed", "not JSON")


def open_envelope(data: bytes, *, keyring: Any, type: str, at: float) -> dict[str, Any]:
    """Verified payload and its digest. The payload is parsed only after the signature holds. at is in ms."""
    if not isinstance(data, bytes | bytearray) or len(data) > MAX_BYTES:
        refuse("envelope_malformed", "size")
    e = _json(data)
    if (
        not has_exactly(e, ["schema", "version", "payload_type", "payload", "signature"])
        or e["schema"] != "intel.signed-envelope" or not one(e["version"]) or not has_exactly(e["signature"], ["key_id", "sig"])
    ):
        refuse("envelope_malformed", "fields")
    if e["payload_type"] != type:
        refuse("envelope_wrong_type")
    key = _public_key(keyring, e["signature"]["key_id"], at)
    signature, payload = _decode(e["signature"]["sig"]), _decode(e["payload"])
    if len(signature) != 64:
        refuse("signature_invalid")
    try:
        key.verify(signature, _message(type, e["payload"]))
    except InvalidSignature:
        refuse("signature_invalid")
    return {"payload": parse_canonical(payload, "payload_non_canonical"), "sha256": sha256(payload), "key_id": e["signature"]["key_id"]}


def _payload_of(data: bytes, type: str) -> bytes:
    e = _json(data)
    if not isinstance(e, dict) or e.get("payload_type") != type:
        refuse("envelope_wrong_type")
    return _decode(e.get("payload"))


def payload_digest(data: bytes, *, type: str) -> str | None:
    """Digest of the payload of an envelope that nobody verified, to look it up among pinned ones. None: not an envelope of this type."""
    try:
        return sha256(_payload_of(data, type))
    except DsiError:
        return None


def read_pinned(data: bytes, *, type: str, sha256: str) -> Any:
    """Payload of an envelope that was verified when it was accepted and whose digest is pinned outside the store.

    The key may have been revoked since. Use it to compare with earlier state, and never to serve text.
    """
    payload = _payload_of(data, type)
    if _digest(payload) != sha256:
        refuse("envelope_changed")
    return parse_canonical(payload, "payload_non_canonical")


def seal_envelope(*, type: str, payload: Any, key_id: str, sign: Callable[[bytes], bytes]) -> bytes:
    """sign(message) -> 64 bytes comes from an offline ceremony. DSI never holds a release key."""
    body = _encode(canonical(payload).encode())
    signature = {"key_id": key_id, "sig": _encode(sign(_message(type, body)))}
    return canonical({"schema": "intel.signed-envelope", "version": 1, "payload_type": type, "payload": body, "signature": signature}).encode()
