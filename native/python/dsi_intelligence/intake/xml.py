"""Minimal event reader for OOXML parts. No DTD, no entities beyond the five predefined ones and character references, no
external resolution, and a bounded depth.

The XML modules of the standard library are not used: they read a DTD and expand the entities that a file declares.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from ..core.errors import refuse
from .jstext import SPACE_CLASS as S
from .jstext import trim, units

_NAMED = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}
_REFERENCE = re.compile(f"&([^;&{S}]{{0,12}});?")
_HEX, _DECIMAL = re.compile("#x([0-9a-fA-F]{1,6})"), re.compile("#([0-9]{1,7})")
_DTD = re.compile("<!DOCTYPE|<!ENTITY", re.IGNORECASE | re.ASCII)
_NAME = r"[A-Za-z_][\w.:-]"
_TAG = re.compile(
    rf"""<(/?)({_NAME}{{0,200}})((?:[{S}]+{_NAME}*[{S}]*=[{S}]*(?:"[^"<]*"|'[^'<]*'))*)[{S}]*(/?)>""", re.ASCII,
)
_ATTRIBUTE = re.compile(rf"""({_NAME}*)[{S}]*=[{S}]*(?:"([^"]*)"|'([^']*)')""", re.ASCII)


class XmlHandler:
    """Gets local element names, and attributes by their full name. Without a text method, text is not even decoded."""

    text: Callable[[str], None] | None = None

    def open(self, tag: str, attrs: dict[str, str]) -> None: ...

    def close(self, tag: str) -> None: ...


def _dereference(m: re.Match[str]) -> str:
    name = m[1]
    # The limit of 12 counts UTF-16 units.
    if not m[0].endswith(";") or units(name) > 12:
        refuse("xml_malformed", "bare ampersand")
    if name in _NAMED:
        return _NAMED[name]
    x, d = _HEX.fullmatch(name), _DECIMAL.fullmatch(name)
    code = int(x[1], 16) if x else int(d[1]) if d else 0
    if not 0 < code <= 0x10FFFF or 0xD800 <= code <= 0xDFFF:
        refuse("xml_entity_refused")
    return chr(code)


def unescape_xml(s: str) -> str:
    return _REFERENCE.sub(_dereference, s) if "&" in s else s


def _attributes(source: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for a in _ATTRIBUTE.finditer(source):
        if a[1] in attrs:
            refuse("xml_malformed", "duplicate attribute")
        attrs[a[1]] = unescape_xml(a[2] if a[2] is not None else a[3])
    return attrs


def _end_of(text: str, mark: str, at: int) -> int:
    end = text.find(mark, at)
    if end < 0:
        refuse("xml_malformed")
    return end


def _local(name: str) -> str:
    return name[name.find(":") + 1 :]


def read_xml(text: str, on: Any, *, max_depth: int = 256, max_events: int = 5_000_000) -> None:
    """Calls on.open(local_name, attrs), on.close(local_name) and on.text(string)."""
    if _DTD.search(text):
        refuse("xml_doctype_refused")
    stack: list[str] = []
    i, events, size = 0, 0, len(text)
    while i < size:
        events += 1
        if events > max_events:
            refuse("xml_too_large")
        lt = text.find("<", i)
        if lt != i:
            chunk = text[i:] if lt < 0 else text[i:lt]
            if not stack:
                if trim(chunk):
                    refuse("xml_malformed", "text outside root")
            elif on.text is not None:
                on.text(unescape_xml(chunk))
            if lt < 0:
                break
            i = lt
            continue
        if text.startswith("<!--", i):
            i = _end_of(text, "-->", i + 4) + 3
            continue
        if text.startswith("<![CDATA[", i):
            end = _end_of(text, "]]>", i + 9)
            if not stack:
                refuse("xml_malformed")
            if on.text is not None:
                on.text(text[i + 9 : end])
            i = end + 3
            continue
        if text.startswith("<?", i):
            i = _end_of(text, "?>", i + 2) + 2
            continue
        m = _TAG.match(text, i)
        if not m:
            refuse("xml_malformed", "tag")
        i = m.end()
        closing, name, attributes, empty = m.groups()
        if closing:
            if attributes or empty or not stack or stack.pop() != name:
                refuse("xml_malformed", "close tag")
            on.close(_local(name))
            continue
        on.open(_local(name), _attributes(attributes) if attributes else {})
        if empty:
            on.close(_local(name))
            continue
        stack.append(name)
        if len(stack) > max_depth:
            refuse("xml_too_deep")
    if stack:
        refuse("xml_malformed", "unclosed element")
