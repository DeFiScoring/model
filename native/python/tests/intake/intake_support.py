"""Synthetic exports, ZIP and Office files for tests. It can also write broken and hostile ones."""

from __future__ import annotations

import asyncio
import json
import signal
import subprocess
import sys
import zlib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from struct import pack
from typing import Any

import pytest

from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.intake.command import run
from dsi_intelligence.intake.importer import import_export, list_candidates
from dsi_intelligence.intake.parsers.index import parse_member
from dsi_intelligence.intake.parsers.ooxml import col_name


def key(n: str) -> str:
    return f"src_{sha256(n)[:32]}"


def to_bytes(s: str | bytes) -> bytes:
    return s.encode() if isinstance(s, str) else s


def parse(**member: Any) -> dict[str, Any]:
    """Parses in this process, which keeps the suite fast. Tests of the restricted process use the default of the importer."""
    try:
        return {"ok": True, "result": parse_member(**member)}
    except DsiError as e:
        return {"ok": False, "code": e.code}


def _reviewed(tabs: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    """Adds a synthetic reviewer to each imported tab that does not name one."""
    who = {"reviewer": "synthetic-reviewer", "reviewed_at": "2026-01-09T00:00:00Z"}
    return {k: {**who, **t} if t["disposition"] == "import" else t for k, t in tabs.items()}


def make_export(members: list[dict[str, Any]], *, id: str = "syn-1", at: str = "2026-01-10T00:00:00Z") -> dict[str, Any]:
    """members: [{path, data, source?, **overrides}]. The result holds the arguments of import_export, and the manifest."""
    files, listed = {}, []
    for given in members:
        m = dict(given)
        data, source = to_bytes(m.pop("data")), m.pop("source", None)
        files[m["path"]] = data
        if m.get("tabs"):
            m["tabs"] = _reviewed(m["tabs"])
        listed.append({
            "bytes": len(data), "sha256": sha256(data), "source_key": key(source or m["path"]), "revision": f"rev_{sha256(data)[:8]}",
            "modified_at": "2026-01-09T00:00:00Z", "parent_key": None, "access_class": "programme-internal", "disposition": "import",
            "source_state": "proposed", **m,
        })
    manifest = {"schema": "dsi.export-manifest.v1", "version": 1, "export_id": id, "exported_at": at, "exported_by": "synthetic-exporter", "members": listed}
    return {
        "manifest": manifest, "manifest_bytes": json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode(), "files": files,
        "imported_at": max(at, "2026-01-11T00:00:00Z"),
    }


def bundle(members: list[dict[str, Any]], **o: str) -> dict[str, Any]:
    """make_export() without the manifest, so it can be passed on to import_export."""
    return {k: v for k, v in make_export(members, **o).items() if k != "manifest"}


def make_zip(entries: list[dict[str, Any]]) -> bytes:
    """entries: [{name, data, store?, flags?, mode?, lie?: {usize, crc}, local_name?}]"""
    central, parts, off = [], [], 0
    for e in entries:
        name, data = to_bytes(e["name"]), to_bytes(e.get("data", ""))
        local_name = to_bytes(e.get("local_name", name))
        if e.get("store"):
            method, body = 0, data
        else:
            z = zlib.compressobj(wbits=-15)
            method, body = 8, z.compress(data) + z.flush()
        lie, flags = e.get("lie", {}), e.get("flags", 0)
        crc, usize = lie.get("crc", zlib.crc32(data)), lie.get("usize", len(data))
        head = pack("<HHII", flags, method, 0, crc)
        local = pack("<IH", 0x04034B50, 20) + head + pack("<IIHH", len(body), usize, len(local_name), 0) + local_name + body
        central.append(
            pack("<IHH", 0x02014B50, (3 << 8) | 20, 20) + head
            + pack("<IIHHHHHII", len(body), usize, len(name), 0, 0, 0, 0, (e.get("mode", 0o100644) << 16) & 0xFFFFFFFF, off) + name
        )
        parts.append(local)
        off += len(local)
    cen = b"".join(central)
    return b"".join(parts) + cen + pack("<IHHHHIIH", 0x06054B50, 0, 0, len(entries), len(entries), len(cen), off, 0)


def _esc(s: Any) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


CONTENT_TYPES = {"name": "[Content_Types].xml", "data": '<?xml version="1.0"?><Types/>'}


def make_docx(paragraphs: list[Any], extra: list[dict[str, Any]] | None = None) -> bytes:
    """paragraphs: text or {text, heading, deleted, hidden}"""
    out = []
    for x in ({"text": p} if isinstance(p, str) else p for p in paragraphs):
        tag = "w:delText" if x.get("deleted") else "w:t"
        run = f"<w:r>{'<w:rPr><w:vanish/></w:rPr>' if x.get('hidden') else ''}<{tag} xml:space=\"preserve\">{_esc(x['text'])}</{tag}></w:r>"
        style = '<w:pPr><w:pStyle w:val="Heading1"/></w:pPr>' if x.get("heading") else ""
        out.append(f"<w:p>{style}{f'<w:del>{run}</w:del>' if x.get('deleted') else run}</w:p>")
    body = f'<?xml version="1.0"?><w:document xmlns:w="w"><w:body>{"".join(out)}</w:body></w:document>'
    return make_zip([CONTENT_TYPES, {"name": "word/document.xml", "data": body}, *(extra or [])])


def _cell(v: Any, r: int, c: int) -> str:
    ref = f"{col_name(c)}{r}"
    if v is None or v == "":
        return ""
    if isinstance(v, int | float):
        return f'<c r="{ref}"><v>{v}</v></c>'
    if isinstance(v, dict):
        return f'<c r="{ref}" t="str"><f>{_esc(v["f"])}</f><v>{_esc(v["v"])}</v></c>'
    return f'<c r="{ref}" t="inlineStr"><is><t>{_esc(v)}</t></is></c>'


def make_xlsx(tabs: list[dict[str, Any]], parts: Mapping[str, str] | None = None) -> bytes:
    """tabs: [{title, id?, hidden?, rows: [[text | number | {f, v}]]}]. parts replaces or adds package parts by name."""
    parts = parts or {}
    sheets = "".join(
        f'<sheet name="{_esc(t["title"])}" sheetId="{t.get("id", i)}"{" state=" + chr(34) + "hidden" + chr(34) if t.get("hidden") else ""} r:id="rId{i}"/>'
        for i, t in enumerate(tabs, 1)
    )
    links = "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(tabs) + 1))
    made = [
        CONTENT_TYPES, {"name": "xl/workbook.xml", "data": f'<workbook xmlns:r="r"><sheets>{sheets}</sheets></workbook>'},
        {"name": "xl/_rels/workbook.xml.rels", "data": f"<Relationships>{links}</Relationships>"},
    ]
    for i, t in enumerate(tabs, 1):
        rows = "".join(f'<row r="{r}">{"".join(_cell(v, r, c) for c, v in enumerate(row, 1))}</row>' for r, row in enumerate(t["rows"], 1))
        made.append({"name": f"xl/worksheets/sheet{i}.xml", "data": f"<worksheet><sheetData>{rows}</sheetData></worksheet>"})
    return make_zip([*(m for m in made if m["name"] not in parts), *({"name": n, "data": d} for n, d in parts.items())])


def killed_writer(file: Any) -> None:
    """A process that is killed while it holds a store lock."""
    code = "import os, signal, sys\nfrom dsi_intelligence.core.lock import store_lock\nwith store_lock(sys.argv[1]):\n    os.kill(os.getpid(), signal.SIGKILL)\n"
    r = subprocess.run([sys.executable, "-c", code, str(file)], capture_output=True)
    assert r.returncode == -signal.SIGKILL


@contextmanager
def refused(code: str) -> Iterator[None]:
    """The block ends with exactly this refusal."""
    with pytest.raises(DsiError) as e:
        yield
    assert e.value.code == code


def one(name: str, data: str | bytes, **more: Any) -> list[dict[str, Any]]:
    return [{"path": name, "data": data, **more}]


def load(store: Any, members: list[dict[str, Any]], **o: str) -> dict[str, Any]:
    return import_export(store=store, parse=parse, **bundle(members, **o))


def texts(store: Any) -> list[str]:
    return sorted(c["text"] for c in list_candidates(store))


class Out:
    """The two streams of a command. env replaces the environment of this process."""

    def __init__(self, env: Mapping[str, str]) -> None:
        self.env, self.said = env, list[str]()

    def out(self, s: str) -> None:
        self.said.append(s)

    def err(self, _: str) -> None: ...


def command(home: Any, *argv: Any) -> tuple[int, str, dict[str, Any]]:
    """Runs one intake command with a private home. Returns the exit code, the output and the output as JSON."""
    io = Out({"DSI_HOME": str(home)})
    code = asyncio.run(run([str(a) for a in argv], io))
    text = "".join(io.said)
    return code, text, json.loads(text)
