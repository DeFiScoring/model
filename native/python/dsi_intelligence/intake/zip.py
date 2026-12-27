"""Bounded ZIP reader. It reads only the central directory, refuses anything ambiguous and inflates under a hard limit.

zipfile of the standard library is not used: it accepts overlapping members, two names for one member and duplicate names.
"""

from __future__ import annotations

import re
import struct
import unicodedata
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from ..core.errors import refuse
from .jstext import decode_utf8, units

_MB = 1024 * 1024
ZIP_LIMITS: dict[str, int] = {
    "max_members": 5000, "max_member_bytes": 32 * _MB, "max_total_bytes": 128 * _MB, "max_ratio": 200, "max_archive_bytes": 64 * _MB,
}
_END, _CENTRAL, _LOCAL = b"PK\x05\x06", b"PK\x01\x02", b"PK\x03\x04"
_CONTROL, _DRIVE = re.compile(r"[\x00-\x1f\x7f-\x9f]"), re.compile("[A-Za-z]:")
_ENCRYPTED, _FILE, _FOLDER = 0x2041, 0x8000, 0x4000


def unsafe_path(p: object) -> bool:
    """A member name must be a plain relative path on every system: no root, drive, backslash, control or dot segment."""
    if not isinstance(p, str) or p == "" or units(p) > 512 or "\\" in p or _CONTROL.search(p) or _DRIVE.match(p):
        return True
    parts = p.split("/")
    if parts[-1] == "":  # a directory entry
        parts.pop()
    # Windows drops a trailing dot or space, which would also turn "x." into "x".
    return not parts or any(s == "" or s.endswith((".", " ")) for s in parts)


@dataclass(frozen=True)
class ZipMember:
    name: str
    size: int
    _raw: memoryview = field(repr=False)
    _stored: bool
    _crc: int

    def bytes(self) -> bytes:
        data = bytes(self._raw) if self._stored else self._inflate()
        if len(data) != self.size or zlib.crc32(data) != self._crc:
            refuse("archive_corrupt_member")
        return data

    def _inflate(self) -> bytes:
        stream = zlib.decompressobj(-zlib.MAX_WBITS)
        try:
            # One byte more than declared shows a member that is larger, without inflating the rest.
            data = stream.decompress(self._raw, self.size + 1)
        except zlib.error:
            refuse("archive_corrupt_member")
        if not stream.eof:
            refuse("archive_corrupt_member")
        return data


def _end_record(buf: bytes) -> int:
    """The last end record whose comment reaches exactly to the end of the file."""
    lowest = max(0, len(buf) - 22 - 65535)
    at = buf.rfind(_END, lowest, len(buf) - 18)
    while at >= 0:
        if at + 22 + struct.unpack_from("<H", buf, at + 20)[0] == len(buf):
            return at
        at = buf.rfind(_END, lowest, at + 3)
    refuse("archive_malformed", "no end record")


def _member_name(raw: bytes) -> str:
    try:
        return decode_utf8(raw)
    except UnicodeDecodeError:
        refuse("archive_unsafe_path", "name is not UTF-8")


def read_zip(data: bytes, limits: Mapping[str, Any] | None = None) -> list[ZipMember]:
    """The files in archive order. Every size and offset is checked before any inflation."""
    lim, buf = {**ZIP_LIMITS, **(limits or {})}, bytes(data)
    if len(buf) > lim["max_archive_bytes"]:
        refuse("archive_too_large")
    if len(buf) < 22:
        refuse("archive_malformed", "too short")
    end = _end_record(buf)
    disk, start_disk, here, count, cen_size, cen_off = struct.unpack_from("<4H2I", buf, end + 4)
    if disk or start_disk or here != count:
        refuse("archive_unsupported", "multi-disk")
    if count == 0xFFFF or 0xFFFFFFFF in (cen_off, cen_size):
        refuse("archive_unsupported", "zip64")
    if cen_off + cen_size != end:
        refuse("archive_malformed", "directory bounds")
    if count > lim["max_members"]:
        refuse("archive_too_many_members")

    view, out, seen, spans, p, total = memoryview(buf), [], set(), [], cen_off, 0
    for _ in range(count):
        if p + 46 > end or buf[p : p + 4] != _CENTRAL:
            refuse("archive_malformed", "directory entry")
        made_by, _, flags, method, _, crc, csize, usize, nlen, xlen, clen, _, _, attributes, off = struct.unpack_from("<4HI3I5H2I", buf, p + 4)
        if p + 46 + nlen + xlen + clen > end:
            refuse("archive_malformed", "directory entry bounds")
        raw_name = buf[p + 46 : p + 46 + nlen]
        name = _member_name(raw_name)
        p += 46 + nlen + xlen + clen
        if flags & _ENCRYPTED:
            refuse("archive_encrypted")
        if unsafe_path(name):
            refuse("archive_unsafe_path")
        kind = (attributes >> 16) & 0xF000
        if made_by >> 8 == 3 and kind not in (0, _FILE, _FOLDER):
            refuse("archive_special_file", "symlink or device")
        key = unicodedata.normalize("NFC", name).lower().removesuffix("/")
        if key in seen:
            refuse("archive_duplicate_name")
        seen.add(key)
        if method not in (0, 8):
            refuse("archive_unsupported", "compression method")
        if method == 0 and csize != usize:
            refuse("archive_malformed", "stored size")
        if usize > lim["max_member_bytes"]:
            refuse("archive_member_too_large")
        if usize > _MB and usize > csize * lim["max_ratio"]:
            refuse("archive_expansion_ratio")
        total += usize
        if total > lim["max_total_bytes"]:
            refuse("archive_expansion_total")
        if off + 30 > cen_off or buf[off : off + 4] != _LOCAL:
            refuse("archive_malformed", "local header")
        local_method, (local_nlen, local_xlen) = struct.unpack_from("<H", buf, off + 8)[0], struct.unpack_from("<2H", buf, off + 26)
        start = off + 30 + local_nlen + local_xlen
        # Two parsers must not see two names for one member.
        if buf[off + 30 : off + 30 + local_nlen] != raw_name or local_method != method:
            refuse("archive_malformed", "local and central headers differ")
        if start + csize > cen_off:
            refuse("archive_malformed", "member bounds")
        spans.append((off, start + csize))
        if name.endswith("/"):
            if usize:
                refuse("archive_malformed", "directory with data")
            continue
        out.append(ZipMember(name, usize, view[start : start + csize], method == 0, crc))
    if p != end:
        refuse("archive_malformed", "directory size")
    spans.sort(key=lambda s: s[0])
    if any(later[0] < earlier[1] for earlier, later in pairwise(spans)):
        refuse("archive_overlapping_members")
    return out
