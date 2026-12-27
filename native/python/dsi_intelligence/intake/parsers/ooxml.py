"""DOCX and XLSX to inert text.

Formulas are captured as text and never evaluated. Macros and embedded objects refuse the file. External links are counted and
never followed.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from functools import cache
from typing import Any

from ...core.errors import refuse
from ...core.kit import secret_in_part
from ...core.times import iso
from ..jstext import decode_utf8, to_number, trim, whole
from ..xml import XmlHandler, read_xml
from ..zip import read_zip

_ACTIVE = re.compile(r"vbaProject|/activeX/|/embeddings/|\.bin\Z", re.IGNORECASE | re.ASCII)
_PRINTER = re.compile(r"printerSettings\d*\.bin\Z", re.IGNORECASE | re.ASCII)
Limits = Mapping[str, Any] | None


class _Links(XmlHandler):
    def __init__(self) -> None:
        self.external = 0

    def open(self, tag: str, attrs: dict[str, str]) -> None:
        self.external += tag == "Relationship" and attrs.get("TargetMode") == "External"


class _Package:
    """The parts of an Office file. A credential in any part refuses the file, because the stored original has all of them."""

    def __init__(self, data: bytes, limits: Limits) -> None:
        self._members = {m.name: m for m in read_zip(data, limits)}
        if "[Content_Types].xml" not in self._members:
            refuse("ooxml_malformed", "no content types")
        if any(_ACTIVE.search(n) and not _PRINTER.search(n) for n in self._members):
            refuse("ooxml_active_content")
        for m in self._members.values():
            if secret_in_part(m.bytes().decode("latin-1")):
                refuse("secret_like_value")
        links = _Links()
        for n in self._members:
            if n.endswith(".rels"):
                read_xml(self.read(n) or "", links)
        self.external = links.external

    def read(self, name: str) -> str | None:
        """The text of a part, or None. A part that is not UTF-8 ends the parse without a more exact reason."""
        m = self._members.get(name)
        return None if m is None else decode_utf8(m.bytes())

    def need(self, name: str, what: str) -> str:
        text = self.read(name)
        if text is None:
            refuse("ooxml_malformed", what)
        return text


def _is_off(v: str | None) -> bool:
    return v in ("0", "false", "off")


class _Styles(XmlHandler):
    """Whether a style hides text: by itself, through the style it is based on, or through the document defaults."""

    def __init__(self) -> None:
        self.base: dict[str | None, str | None] = {}
        self.hidden: dict[str | None, bool | None] = {}
        self.normal: str | None = None
        self.defaults: bool | None = None
        self._id: str | None = None

    def open(self, tag: str, attrs: dict[str, str]) -> None:
        if tag == "style":
            self._id = attrs.get("w:styleId", "")
            self.base[self._id] = self.hidden[self._id] = None
            if attrs.get("w:type") == "paragraph" and attrs.get("w:default") in ("1", "true", "on"):
                self.normal = self._id
        elif tag == "docDefaults":
            self.defaults = False
        elif self._id is None:
            if self.defaults is not None and tag == "vanish":
                self.defaults = not _is_off(attrs.get("w:val"))
        elif tag == "basedOn":
            self.base[self._id] = attrs.get("w:val")
        elif tag == "vanish":
            self.hidden[self._id] = not _is_off(attrs.get("w:val"))

    def close(self, tag: str) -> None:
        if tag == "style":
            self._id = None

    def text(self, _: str) -> None: ...

    def _hides(self, style: str | None) -> bool:
        seen = set()
        while style in self.hidden and style not in seen:
            hidden = self.hidden[style]
            if hidden is not None:
                return hidden
            seen.add(style)
            style = self.base[style]
        return self.defaults or False

    def lookups(self) -> tuple[Any, Any]:
        """(paragraph style -> hidden, character style -> hidden). A paragraph without a style has the default one."""
        hides = cache(self._hides)
        return lambda s: hides(self.normal if s is None else s), lambda s: s in self.hidden and hides(s)


class _Paragraph:
    __slots__ = ("parts", "style")

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.style: str | None = None


_DROPPED, _NOTES = ("del", "moveFrom", "instrText", "Fallback"), ("footnoteReference", "endnoteReference", "commentReference")
_HEADING = re.compile("Heading|Title", re.IGNORECASE | re.ASCII)


class _Body(XmlHandler):
    def __init__(self, styles: _Styles) -> None:
        self.blocks: list[dict[str, Any]] = []
        self.dropped = self.unread_notes = 0
        self._open: list[_Paragraph] = []
        self._skip = self._in_text = 0
        self._hidden_run = False
        self._paragraph_hides, self._character_hides = styles.lookups()

    def open(self, tag: str, attrs: dict[str, str]) -> None:
        current = self._open[-1] if self._open else None
        if tag == "p":
            self._open.append(_Paragraph())
        elif tag in _DROPPED:
            self._skip += 1
        elif tag == "r":
            self._hidden_run = self._paragraph_hides(current.style if current else None)
        elif tag == "rStyle":
            self._hidden_run = self._hidden_run or self._character_hides(attrs.get("w:val"))
        elif tag == "vanish":
            self._hidden_run = not _is_off(attrs.get("w:val"))
        elif tag in _NOTES:
            self.unread_notes += 1
        elif tag in ("t", "delText"):
            self._in_text += 1
        elif current is None:
            return
        elif tag == "pStyle":
            current.style = attrs.get("w:val")
        elif tag in ("tab", "br", "cr") and not self._skip:
            current.parts.append("\t" if tag == "tab" else "\n")

    def close(self, tag: str) -> None:
        if tag in _DROPPED:
            self._skip -= 1
        elif tag in ("t", "delText"):
            self._in_text -= 1
        elif tag == "p":
            p = self._open.pop()
            text = "".join(p.parts)
            if trim(text):
                self.blocks.append({"text": text, "heading": _HEADING.match(p.style or "") is not None})

    def text(self, s: str) -> None:
        if not self._in_text or not self._open:
            return
        if self._skip or self._hidden_run:
            self.dropped += 1
            return
        self._open[-1].parts.append(s)


def parse_docx(data: bytes, limits: Limits = None) -> dict[str, Any]:
    """Paragraph blocks in reading order. Deleted and hidden text is dropped and counted. References to notes are counted."""
    p = _Package(data, limits)
    xml, style_xml, styles = p.need("word/document.xml", "no document part"), p.read("word/styles.xml"), _Styles()
    if style_xml:
        read_xml(style_xml, styles)
    body = _Body(styles)
    read_xml(xml, body)
    return {"blocks": body.blocks, "dropped_runs": body.dropped, "unread_notes": body.unread_notes, "external_links": p.external}


def _col_num(s: str) -> int:
    n = 0
    for c in s:
        n = n * 26 + ord(c) - 64
    return n


def col_name(n: int) -> str:
    s = ""
    while n > 0:
        n, rest = divmod(n - 1, 26)
        s = chr(65 + rest) + s
    return s


_LITERAL = re.compile("\"[^\"]*\"|\\\\[^\n\r\u2028\u2029]|[_*][^\n\r\u2028\u2029]")
_ELAPSED, _BRACKETS = re.compile(r"\[[hms]+\]", re.IGNORECASE | re.ASCII), re.compile(r"\[[^\]]*\]")
_DATE_CODE = re.compile("[ymdhs]", re.IGNORECASE | re.ASCII)


class _Formats(XmlHandler):
    """For each cell format, whether it shows a number as a date. An elapsed time such as [h]:mm is a number."""

    def __init__(self) -> None:
        self.dates: list[bool] = []
        self._custom: dict[str | None, str] = {}
        self._in_cells = False

    def open(self, tag: str, attrs: dict[str, str]) -> None:
        if tag == "numFmt":
            self._custom[attrs.get("numFmtId")] = attrs.get("formatCode", "")
        elif tag == "cellXfs":
            self._in_cells = True
        elif tag == "xf" and self._in_cells:
            self.dates.append(self._is_date(attrs.get("numFmtId")))

    def close(self, tag: str) -> None:
        if tag == "cellXfs":
            self._in_cells = False

    def text(self, _: str) -> None: ...

    def _is_date(self, id: str | None) -> bool:
        if id in self._custom:
            code = _LITERAL.sub("", self._custom[id])
            if _ELAPSED.search(code):
                return False
            code = _BRACKETS.sub("", code)
            return _DATE_CODE.search(code) is not None and "general" not in code.lower()
        n = to_number("0" if id is None else id)
        return n != 46 and (14 <= n <= 22 or 45 <= n <= 47)


_DAY, _CYCLE_DAYS = 86_400, 146_097


def _serial_date(v: str, date1904: bool) -> str | None:
    """A date serial as ISO text. Serials below 61 lie before a leap day that never existed, so they stay as they are."""
    n = to_number(v)
    if not math.isfinite(n) or n < (0 if date1904 else 61) or n > 2_958_465:
        return None
    seconds = math.floor((n - (24_107 if date1904 else 25_569)) * _DAY + 0.5)
    # The other epoch reaches past the year 9999, which the calendar of this runtime does not have. 400 years later it repeats.
    late = seconds >= 253_402_300_800
    s = iso((seconds - (_CYCLE_DAYS * _DAY if late else 0)) * 1000)
    if late:
        s = f"+{int(s[:4]) + 400:06d}{s[4:]}"
    return s[:10] if n.is_integer() else s.replace(".000Z", "")


class _Workbook(XmlHandler):
    def __init__(self) -> None:
        self.sheets: list[dict[str, str]] = []
        self.date1904 = False

    def open(self, tag: str, attrs: dict[str, str]) -> None:
        if tag == "workbookPr":
            self.date1904 = attrs.get("date1904") in ("1", "true")
        elif tag == "sheet":
            self.sheets.append(attrs)


class _Relations(XmlHandler):
    def __init__(self) -> None:
        self.target: dict[str | None, str | None] = {}

    def open(self, tag: str, attrs: dict[str, str]) -> None:
        if tag == "Relationship" and attrs.get("TargetMode") != "External":
            self.target[attrs.get("Id")] = attrs.get("Target")


class _SharedStrings(XmlHandler):
    """Phonetic text (rPh) repeats a cell in another script and is not part of its value."""

    def __init__(self) -> None:
        self.values: list[str] = []
        self._parts: list[str] | None = None
        self._in_text = self._phonetic = 0

    def open(self, tag: str, attrs: dict[str, str]) -> None:
        if tag == "si":
            self._parts = []
        elif tag == "rPh":
            self._phonetic += 1
        elif tag == "t":
            self._in_text += 1

    def close(self, tag: str) -> None:
        if tag == "si":
            self.values.append("".join(self._parts or ()))
            self._parts = None
        elif tag == "rPh":
            self._phonetic -= 1
        elif tag == "t":
            self._in_text -= 1

    def text(self, s: str) -> None:
        if self._parts is not None and self._in_text and not self._phonetic:
            self._parts.append(s)


_CELL, _DIGITS = re.compile("([A-Z]{1,3})([0-9]+)"), re.compile("[0-9]+")
_CELL_TYPES = {"inlineStr": "text", "str": "text", "b": "boolean", "e": "error", "d": "date"}


def _is_on(v: str | None) -> bool:
    return v in ("1", "true")


class _Sheet(XmlHandler):
    """Rows and cells in file order. References have to grow, so two cells can never claim one place."""

    def __init__(self, shared: list[str], dates: list[bool], date1904: bool) -> None:
        self.rows: list[dict[str, Any]] = []
        self._shared, self._dates, self._date1904 = shared, dates, date1904
        self._hidden_cols: list[tuple[float, float]] = []
        self._row: dict[str, Any] | None = None
        self._cell: dict[str, Any] | None = None
        # Joined when the cell ends. Adding to one string would take very long for a cell that is cut into many pieces.
        self._value: list[str] = []
        self._formula: list[str] | None = None
        self._into: str | None = None
        self._phonetic = 0

    def open(self, tag: str, attrs: dict[str, str]) -> None:
        if tag == "c":
            if self._row is not None:
                self._open_cell(self._row["cells"], attrs)
        elif tag == "row":
            self._open_row(attrs)
        elif tag == "col" and _is_on(attrs.get("hidden")):
            self._hidden_cols.append((to_number(attrs.get("min")), to_number(attrs.get("max"))))
        elif tag == "rPh":
            self._phonetic += 1
        elif tag in ("v", "f", "t") and self._cell is not None and not self._phonetic:
            self._into = tag
            if tag == "f":
                self._formula = []

    def _open_row(self, attrs: dict[str, str]) -> None:
        last = self.rows[-1]["r"] if self.rows else 0
        r = whole(to_number(attrs["r"])) if attrs.get("r") else last + 1
        if r is None or r <= last:
            refuse("ooxml_malformed", "row order")
        self._row = {"r": r, "cells": [], **({"hidden": True} if _is_on(attrs.get("hidden")) else {})}

    def _open_cell(self, cells: list[dict[str, Any]], attrs: dict[str, str]) -> None:
        last, ref = cells[-1]["c"] if cells else 0, attrs.get("r")
        m = _CELL.fullmatch(ref) if ref else None
        c = _col_num(m[1]) if m else last + 1
        if (ref and (not m or float(m[2]) != self._row["r"])) or c <= last:
            refuse("ooxml_malformed", "cell reference")
        t = attrs.get("t", "n")
        if t == "n":
            style = whole(to_number(attrs.get("s", "0")))
            if style is not None and 0 <= style < len(self._dates) and self._dates[style]:
                t = "serial"
        self._cell, self._value, self._formula = {"c": c, "v": "", "f": None, "t": t}, [], None
        if any(x <= c <= y for x, y in self._hidden_cols):
            self._cell["hidden"] = True

    def close(self, tag: str) -> None:
        if tag == "row":
            if self._row["cells"]:
                self.rows.append(self._row)
            self._row = None
        elif tag == "c" and self._cell is not None:
            self._close_cell(self._cell)
            self._cell = None
        elif tag == "rPh":
            self._phonetic -= 1
        elif tag in ("v", "f", "t"):
            self._into = None

    def _close_cell(self, cell: dict[str, Any]) -> None:
        v, t = "".join(self._value), cell["t"]
        cell["v"], cell["f"] = v, None if self._formula is None else "".join(self._formula)
        if t == "s":
            cell["v"], cell["t"] = self._shared_string(v), "text"
        elif t == "serial":
            d = None if v == "" else _serial_date(v, self._date1904)
            cell["v"], cell["t"] = (v, "number") if d is None else (d, "date")
        else:
            cell["t"] = _CELL_TYPES.get(t, "number")
        if cell["v"] != "" or cell["f"] is not None:
            self._row["cells"].append(cell)

    def _shared_string(self, v: str) -> str:
        if v == "":
            return ""
        at = float(v) if _DIGITS.fullmatch(v) else math.inf
        if at >= len(self._shared):
            refuse("ooxml_malformed", "shared string")
        return self._shared[int(at)]

    def text(self, s: str) -> None:
        if self._cell is None or self._into is None:
            return
        (self._formula if self._into == "f" and self._formula is not None else self._value).append(s)


def parse_xlsx(data: bytes, limits: Limits = None) -> dict[str, Any]:
    """tabs: [{tab_id, title, index, hidden, rows: [{r, cells: [{c, v, f, t}]}]}]. A sheet without a name has no title key."""
    p = _Package(data, limits)
    relations, formats, book, strings = _Relations(), _Formats(), _Workbook(), _SharedStrings()
    read_xml(p.need("xl/_rels/workbook.xml.rels", "no workbook relationships"), relations)
    xml = p.read("xl/styles.xml")
    if xml:
        read_xml(xml, formats)
    read_xml(p.need("xl/workbook.xml", "no workbook part"), book)
    xml = p.read("xl/sharedStrings.xml")
    if xml:
        read_xml(xml, strings)
    tabs = []
    for index, sheet in enumerate(book.sheets):
        target = relations.target.get(sheet.get("r:id"))
        xml = p.read(target[1:] if target.startswith("/") else f"xl/{target}") if target else None
        if xml is None:
            refuse("ooxml_malformed", "a sheet part is missing")
        rows = _Sheet(strings.values, formats.dates, book.date1904)
        read_xml(xml, rows)
        named = {"title": sheet["name"]} if "name" in sheet else {}
        tabs.append({
            "tab_id": sheet.get("sheetId", "undefined"), **named, "index": index, "hidden": sheet.get("state", "visible") != "visible", "rows": rows.rows,
        })
    return {"external_links": p.external, "tabs": tabs}
