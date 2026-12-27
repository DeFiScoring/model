"""Which addresses count as an https address of a source. The rules are those of the URL standard, as the legacy check used them."""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from urllib.parse import unquote_to_bytes

_EDGES = "".join(map(chr, range(0x21)))
_SCHEME = re.compile(r"https:[/\\]*", re.ASCII | re.IGNORECASE)
_FORBIDDEN = re.compile(r"[\x00-\x20#%/:<>?@\[\\\]^|\x7f]")
_DOTS = re.compile("[\u3002\uff0e\uff61]")
_IGNORED = re.compile("[\u00ad\u034f\u180b-\u180f\u200b\u2060\u2064\ufe00-\ufe0f\ufeff]")
_NEUTRAL = frozenset(("EN", "ES", "CS", "ET", "ON", "BN", "NSM"))
_NUMBER = re.compile(r"(?:0x[0-9a-f]*|[0-9]+)", re.ASCII)


def is_https(url: str) -> bool:
    """True for an absolute https address without a user name. Nothing is resolved or contacted."""
    s = re.sub(r"[\t\n\r]", "", url.strip(_EDGES))
    m = _SCHEME.match(s)
    if not m:
        return False
    authority = re.split(r"[/\\?#]", s[m.end() :], maxsplit=1)[0]
    credentials, _, place = authority.rpartition("@")
    if credentials.partition(":")[0]:
        return False
    host, port = _split_port(place)
    return host != "" and _is_port(port) and _is_host(host)


def _split_port(place: str) -> tuple[str, str]:
    if place.startswith("["):
        host, bracket, rest = place.partition("]")
        return (host + bracket, rest[1:]) if rest == "" or rest.startswith(":") else ("", "")
    host, _, port = place.partition(":")
    return host, port


def _is_port(port: str) -> bool:
    return port == "" or (port.isascii() and port.isdigit() and int(port[-9:]) <= 65535 and not port[:-9].strip("0"))


def _is_host(host: str) -> bool:
    if host.startswith("["):
        return _is_ipv6(host[1:-1]) if host.endswith("]") else False
    try:
        name = unquote_to_bytes(host).decode("utf-8")
    except (UnicodeDecodeError, UnicodeEncodeError):
        return False
    name = _ascii_name(name)
    if not name or _FORBIDDEN.search(name):
        return False
    labels = name.split(".")
    if labels[-1] == "" and len(labels) > 1:
        labels.pop()
    # A name that ends in a number has to be an IPv4 address.
    return _is_ipv4(labels) if labels[-1].isdigit() or _NUMBER.fullmatch(labels[-1]) else True


def _is_ipv6(text: str) -> bool:
    try:
        ipaddress.IPv6Address(text)
    except ValueError:
        return False
    return "%" not in text


def _mapped(name: str) -> str:
    """One form for each character, as names are compared."""
    name = _IGNORED.sub("", _DOTS.sub(".", name))
    return unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", name).casefold())


def _is_international(label: str) -> bool:
    """A label of ordinary letters and signs. What has no assigned meaning is refused."""
    return unicodedata.category(label[0])[0] != "M" and not any(unicodedata.category(c)[0] in "CZ" or c == "\ufffd" for c in label)


def _is_encoded(label: str) -> bool:
    """Is this the one ASCII spelling of an international label?"""
    try:
        text = label[4:].encode("ascii").decode("punycode")
        spelled = text.encode("punycode").decode("ascii")
    except (UnicodeError, ValueError):
        return False
    return not text.isascii() and spelled == label[4:] and _mapped(text) == text and _is_international(text)


def _is_one_direction(label: str, *, mixed_name: bool) -> bool:
    """The rule of RFC 5893 for names with right-to-left letters, so that a name cannot be shown in another order."""
    kinds = [unicodedata.bidirectional(c) for c in label]
    if not kinds or not mixed_name:
        return True
    core = kinds[: max((i for i, k in enumerate(kinds) if k != "NSM"), default=-1) + 1]
    if kinds[0] in ("R", "AL"):
        return {*kinds} <= {"R", "AL", "AN", *_NEUTRAL} and core[-1] in ("R", "AL", "EN", "AN") and not {"EN", "AN"} <= {*kinds}
    return kinds[0] == "L" and {*kinds} <= {"L", *_NEUTRAL} and core[-1] in ("L", "EN")


def _ascii_name(name: str) -> str | None:
    """The name in lower case, or None when one of its labels is not a valid international label."""
    if not name.isascii():
        # Only the four kinds of full stop part a name. A sign such as an ellipsis does not.
        if any(not c.isascii() and "." in unicodedata.normalize("NFKC", c) for c in _DOTS.sub(".", name)):
            return None
        name = _mapped(name)
    labels, shown = name.lower().split("."), []
    for label in labels:
        encoded = label.startswith("xn--")
        if (encoded and not _is_encoded(label)) or (not encoded and not label.isascii() and not _is_international(label)):
            return None
        shown.append(label[4:].encode("ascii").decode("punycode") if encoded else label)
    mixed = any(unicodedata.bidirectional(c) in ("R", "AL", "AN") for label in shown for c in label)
    return ".".join(labels) if all(_is_one_direction(label, mixed_name=mixed) for label in shown) else None


def _is_ipv4(labels: list[str]) -> bool:
    if len(labels) > 4:
        return False
    numbers = []
    for label in labels:
        if not _NUMBER.fullmatch(label):
            return False
        base = 16 if label.startswith("0x") else 8 if len(label) > 1 and label[0] == "0" else 10
        try:
            numbers.append(int(label.removeprefix("0x") or "0", base))
        except ValueError:
            return False
    return all(n < 256 for n in numbers[:-1]) and numbers[-1] < 256 ** (5 - len(numbers))
