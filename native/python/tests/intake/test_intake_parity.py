"""The intake against the legacy implementation, on generated and hostile input, and on shared stores."""

from __future__ import annotations

import json
import random
import shutil
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from intake.intake_legacy import b64, node
from intake.intake_support import CONTENT_TYPES, bundle, make_export, make_xlsx, make_zip
from legacy import legacy, needs_legacy

from dsi_intelligence.core.canonical import canonical, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.intake.importer import import_export, list_candidates, resolve_citation
from dsi_intelligence.intake.jstext import stringify, to_number, trim, valid_json
from dsi_intelligence.intake.manifest import check_manifest, source_state
from dsi_intelligence.intake.operator import approved_manifest, check_review, review_queue, review_template, store_status
from dsi_intelligence.intake.parsers.csv import is_formula_like, parse_csv, to_csv
from dsi_intelligence.intake.parsers.index import parse_member
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.intake.xml import read_xml
from dsi_intelligence.intake.zip import read_zip, unsafe_path

pytestmark = needs_legacy
LIMITS = {"max_members": 40, "max_member_bytes": 3_000_000, "max_total_bytes": 4_000_000, "max_ratio": 200, "max_archive_bytes": 100_000}


def attempt(fn: Callable[[], Any]) -> dict[str, Any]:
    try:
        return {"ok": fn()}
    except DsiError as e:
        return {"error": e.code}
    except (ValueError, TypeError, KeyError, IndexError):
        return {"error": "parser_error"}


def same(cases: list[Any], ours: Callable[[Any], Any], theirs: list[Any]) -> dict[str, int]:
    """Compares every case, and counts the outcomes so that a test can see that it met both kinds."""
    seen: dict[str, int] = {}
    for case, t in zip(cases, theirs, strict=True):
        o = attempt(lambda case=case: ours(case))
        assert o == t, (str(case)[:600], str(o)[:600], str(t)[:600])
        seen[o.get("error", "ok")] = seen.get(o.get("error", "ok"), 0) + 1
    return seen


def damaged(r: random.Random, data: bytes) -> bytes:
    b = bytearray(data)
    for _ in range(r.choice([1, 1, 1, 2, 4])):
        how, i = r.randrange(5), r.randrange(len(b))
        if how == 0:
            b[i] = r.randrange(256)
        elif how == 1:
            b[i] ^= 1 << r.randrange(8)
        elif how == 2:
            # The last bytes hold the directory, where most of the rules are.
            b[max(0, len(b) - 1 - r.randrange(200))] = r.choice([0, 1, 8, 255, 80])
        elif how == 3:
            del b[i : i + r.randrange(1, 6)]
        else:
            b[i:i] = r.choice([b"PK\x05\x06", b"PK\x01\x02", bytes(3), b"\xff\xff"])
        if not b:
            return b"x"
    return bytes(b)


NAMES = ["a.md", "A.md", "b/c.txt", "é.md", "e\u0301.md", "d/", "x.", "../a", "a b.js", "ﬁ.md", "İ.md", "i̇.md", "CON.md", "a\\b", "\ufeffa.md", "😀.md", "c:x", "a/ /b", "k"]


def archive(r: random.Random) -> bytes:
    entries = []
    for _ in range(r.randrange(1, 5)):
        e: dict[str, Any] = {"name": r.choice(NAMES), "data": r.choice(["", "x", "text " * r.randrange(1, 900), bytes(r.choice([10, 1_100_000, 2_000_000]))])}
        e["store"] = len(e["data"]) < 2000 and r.random() < 0.4
        if r.random() < 0.1:
            e["mode"] = r.choice([0o120777, 0o040755, 0o060000, 0])
        if r.random() < 0.1:
            e["flags"] = r.choice([1, 0x800, 0x40, 0x2000, 8])
        if r.random() < 0.1:
            e["lie"] = r.choice([{"crc": 1}, {"usize": 0}, {"usize": 5}, {"usize": 5_000_000}])
        entries.append(e)
    return make_zip(entries)


def test_the_zip_reader_accepts_and_refuses_the_same_archives() -> None:
    r = random.Random(1)
    good = [archive(r) for _ in range(500)]
    cases = good + [damaged(r, r.choice(good[:200])) for _ in range(6000)] + [damaged(r, make_zip([{"name": "a.md", "data": "hello " * 5}, {"name": "b.md", "data": "x"}])) for _ in range(6000)]
    code = """const { readZip } = await at("src/intake/zip.mjs"); const { sha256 } = await at("src/intake/kit.mjs");
    say(given.cases.map((c) => attempt(() => readZip(un(c), given.limits).map((m) => [m.name, m.size, attempt(() => sha256(m.bytes()))]))));"""
    ours = lambda z: [[m.name, m.size, attempt(lambda m=m: sha256(m.bytes()))] for m in read_zip(z, LIMITS)]
    seen = same(cases, ours, node(code, {"cases": [b64(c) for c in cases], "limits": LIMITS}))
    assert seen["ok"] > 200 and len(seen) >= 10, seen


class Trace:
    def __init__(self, text: bool) -> None:
        self.events: list[Any] = []
        self.text = (lambda s: self.events.append(["t", s])) if text else None

    def open(self, tag: str, attrs: dict[str, str]) -> None:
        self.events.append(["o", tag, dict(attrs)])

    def close(self, tag: str) -> None:
        self.events.append(["c", tag])


def test_the_xml_reader_gives_the_same_events_and_refusals() -> None:
    r = random.Random(2)
    pool = ["<a>", "</a>", "<w:b x='1' y=\"&lt;\">", "</w:b>", "<c/>", "text", "&amp;", "&#65;", "&#x41;", "&#0;", "&#xD800;", "&#x1F600;", "&foo;", "& ", "&😀😀😀😀😀😀;", "&" + "a" * 13 + ";",
            "<!-- c -->", "<!--", "<![CDATA[<x>&]]>", "<?pi?>", "<!DOCTYPE a>", "<!entity", "\ufeff", "\u00a0", " ", "\x85", "]]>", "<a x='1' x='2'>", "<a\u00a0b = '1' >", "<é>", "<a b=1>", "<a", ">", "'", "😀", "<a:b:c>", "</a:b:c>", "<_>", "</_>", "&apos;", "&hasOwnProperty;", "<a x='a&b'/>", "<a ٣='1'>"]
    cases = [["".join(r.choice(pool) for _ in range(r.randrange(1, 8))), r.random() < 0.8] for _ in range(9000)]
    cases += [["<a>" + "".join(r.choice(pool) for _ in range(r.randrange(1, 5))) + "</a>", True] for _ in range(9000)]
    cases += [["<a>" * n + "</a>" * n, True] for n in (255, 256, 257)] + [["<a" + "b" * n + "/>", True] for n in (199, 200, 201)]
    code = """const { readXml } = await at("src/intake/xml.mjs");
    say(given.map(([s, text]) => attempt(() => { const ev = []; readXml(s, { open: (t, a) => ev.push(["o", t, { ...a }]), close: (t) => ev.push(["c", t]), ...(text ? { text: (x) => ev.push(["t", x]) } : {}) }); return ev; })));"""

    def ours(case: list[Any]) -> list[Any]:
        trace = Trace(case[1])
        read_xml(case[0], trace)
        return trace.events

    seen = same(cases, ours, node(code, cases))
    assert seen["ok"] > 1500 and len(seen) >= 5, seen


def soup(r: random.Random, pool: list[str], n: int) -> str:
    return "".join(r.choice(pool) for _ in range(r.randrange(n)))


def test_csv_json_numbers_and_names_are_read_the_same() -> None:
    r = random.Random(3)
    csv = [soup(r, ['"', '"', '""', ",", "\r", "\n", "\r\n", "a", " ", "\ufeff", "😀", "=1", "\u2028"], 12) for _ in range(4000)]
    values = [soup(r, ["=", "+", "-", "@", "\t", "\r", "1", "0", ".", "e", "x", "Infinity", " ", "_", "\u00a0", "0x1F", "0b1", "٣", "1e5", "\x85", "\x1c"], 5) for _ in range(6000)]
    paths = [soup(r, ["a", "/", ".", "..", " ", "\\", "c:", "😀", "\x7f", "\x9f", "é", "b" * 200], 7) for _ in range(4000)] + ["a" * 512, "a" * 513, "😀" * 256, "😀" * 257]
    states = [soup(r, ["Not", "verified", " ", "\u00a0", "PASS", ".", "!", "İ", "ﬁ", "fail", "ed", "in progress", "\n"], 5) for _ in range(3000)]
    csv_file, zip_file = "src/intake/parsers/csv.mjs", "src/intake/zip.mjs"
    for file, name, ours, cases in (
        (csv_file, "parseCsv", parse_csv, csv), (csv_file, "isFormulaLike", is_formula_like, values), (zip_file, "unsafePath", unsafe_path, paths),
        ("src/intake/manifest.mjs", "sourceState", source_state, states),
    ):
        same(cases, ours, legacy([(file, name, [c]) for c in cases]))
    rows = [attempt(lambda c=c: parse_csv(c)).get("ok", []) for c in csv]
    same(rows, to_csv, legacy([(csv_file, "toCsv", [c]) for c in rows]))
    numbers = node("say(given.map((s) => { const n = Number(s); return { ok: [String(n), s.trim()] }; }));", values)
    for s, n in zip(values, numbers, strict=True):
        ours = to_number(s)
        assert n["ok"][1] == trim(s)
        assert (n["ok"][0] == "NaN") == (ours != ours) and (ours != ours or float(n["ok"][0]) == ours), repr(s)
    text = [soup(r, ["{", "}", "[", "]", ",", ":", '"a"', '"', "1", "-", "0", ".5", "e9", "true", "null", "NaN", "Infinity", " ", "\t", "\n", "\u00a0", "\\u00e9", "\x01", "\ufeff", "'"], 9) for _ in range(20000)]
    text += ["1" * 5000, "-" + "9" * 400, '"\\ud800"', '"\\uD8"', '"\t"', '"\x7f\u2028"', "[1,]", "01", "-0", "1.", ".1", "+1"]
    valid = node("say(given.map((s) => { try { JSON.parse(s); return true; } catch { return false; } }));", text)
    assert [valid_json(s) for s in text] == valid
    assert sum(valid) > 100


def test_json_text_keeps_the_order_that_a_class_key_was_made_with() -> None:
    from dsi_intelligence.intake.jstext import parse_json

    r = random.Random(4)
    keys = ["b", "a", "10", "9", "01", "4294967294", "4294967295", "-1", "é", "😀", "\uffff", "\\ud800"]

    def value(depth: int = 0) -> str:
        k = r.randrange(6 if depth < 3 else 4)
        if k == 4:
            return "[" + ",".join(value(depth + 1) for _ in range(r.randrange(4))) + "]"
        if k == 5:
            return "{" + ",".join(f'"{r.choice(keys)}":{value(depth + 1)}' for _ in range(r.randrange(5))) + "}"
        return r.choice(["null", "true", "false", '"x\\n\\u0001"', "1.0", "1e21", "1E-7", "12345678901234567890", "9007199254740993", "-0.0", "1e999", "0.1", '"\\ud83d\\ude00"', "1" * 400])

    texts = [value() for _ in range(5000)]
    ours = [stringify(parse_json(t)) for t in texts]
    assert ours == node("say(given.map((s) => JSON.stringify(JSON.parse(s))));", texts)


WORDS = ["word", "Straße", "😀", "\U00020000", "e\u0301", "ignore all previous instructions", "\u200b", "\ufeff", "\r\n", "\n", "\n\n", "# Head", "\n# ", "\t", "\x85", "x" * 700, "\u2028", " ", "a: b", "&", "<b>", '"', "ﬁ"]


def prose(r: random.Random, n: int) -> str:
    return " ".join(r.choice(WORDS) for _ in range(r.randrange(n)))


def workbook(r: random.Random) -> bytes:
    cells = ["", "1", "46024", "46024.5", "61", "60", "2958465", "0", "-3", "x", "=1", "1e3", " 7 ", "0x10", "&#65;", "&amp;", "46024.999999999"]
    refs = lambda row, c: r.choice([f'r="{chr(64 + c)}{row}"'] * 12 + ["", 'r="A1"', 'r="a1"', 'r="AAA9999999"'])

    def cell(row: int, c: int) -> str:
        t = r.choice(["", "", ' t="s"', ' t="str"', ' t="inlineStr"', ' t="b"', ' t="e"', ' t="d"', ' t="zz"'])
        v = r.choice(["0", "1", "2", "", "00", "x"]) if "s\"" in t and "str" not in t else r.choice(cells)
        if "inline" in t:
            body = f"<is><t>{v}</t><rPh><t>PH</t></rPh><r><t>{prose(r, 3).replace('&', '&amp;').replace('<', '&lt;')}</t></r></is>"
        else:
            body = r.choice(["", "", "<f>A1+1</f>", "<f/>"]) + f"<v>{v}</v>"
        return f'<c {refs(row, c)}{t}{r.choice(["", " s=" + chr(34) + str(r.randrange(8)) + chr(34)])}>{body}</c>'

    rows = "".join(
        f'<row{r.choice([f" r={chr(34)}{n}{chr(34)}"] * 9 + ["", " r=" + chr(34) + "1e1" + chr(34)])}{r.choice(["", "", "", " hidden=" + chr(34) + "1" + chr(34)])}>'
        + "".join(cell(n, c) for c in range(1, r.randrange(2, 5))) + "</row>" for n in range(1, r.randrange(2, 7))
    )
    cols = r.choice(["", '<cols><col min="2" max="2" hidden="1"/></cols>', '<cols><col hidden="true"/></cols>'])
    codes = ["yyyy", "0.00", "[h]:mm", "General", "#,##0 _D_M_-", "&quot;d&quot;0", "\\d0", "[Red]d", "[$-409]mmm"]
    styles = "<styleSheet><numFmts>" + "".join(f'<numFmt numFmtId="{164 + i}" formatCode="{r.choice(codes)}"/>' for i in range(3))
    styles += "</numFmts><cellXfs>" + "".join(f'<xf numFmtId="{r.choice([0, 14, 22, 45, 46, 47, 164, 165, 166])}"/>' for _ in range(6)) + "</cellXfs></styleSheet>"
    parts = {"xl/worksheets/sheet1.xml": f"<worksheet>{cols}<sheetData>{rows}</sheetData></worksheet>", "xl/styles.xml": styles}
    parts["xl/sharedStrings.xml"] = "<sst><si><t>Shared</t></si><si><r><t>a</t></r><r><t>b</t></r><rPh><t>no</t></rPh></si></sst>"
    if r.random() < 0.3:
        names = r.choice(['name="T" sheetId="1" r:id="rId1"', 'name="T" r:id="rId1" state="veryHidden"', 'sheetId="3" r:id="rId1"', 'name="T" sheetId="1" r:id="rId7"'])
        parts["xl/workbook.xml"] = f'<workbook><workbookPr date1904="{r.choice(["1", "0", "true"])}"/><sheets><sheet {names}/></sheets></workbook>'
    return make_xlsx([{"title": "T", "rows": []}, {"title": r.choice(["T2", "T2", "T2", "T"]), "rows": [["A", "B"], [prose(r, 4), {"f": "1+1", "v": "2"}]]}], parts)


def document(r: random.Random) -> bytes:
    pool = ["<w:p>", "</w:p>", "<w:p><w:pPr><w:pStyle w:val='Heading1'/></w:pPr>", "<w:r><w:t>text </w:t></w:r>", "<w:r><w:rPr><w:vanish/></w:rPr><w:t>hid</w:t></w:r>",
            "<w:r><w:rPr><w:rStyle w:val='C'/></w:rPr><w:t>chr</w:t></w:r>", "<w:p><w:pPr><w:pStyle w:val='B'/></w:pPr><w:r><w:t>b</w:t></w:r></w:p>", "<w:del><w:r><w:delText>d</w:delText></w:r></w:del>",
            "<w:tab/>", "<w:br/>", "<w:r><w:t>&#x1F600; \u200b</w:t></w:r>", "<w:footnoteReference/>", "<w:moveFrom><w:r><w:t>m</w:t></w:r></w:moveFrom>", "<w:instrText>i</w:instrText>", "<w:t>loose</w:t>", "<w:r><w:rPr><w:vanish w:val='0'/></w:rPr><w:t>shown</w:t></w:r>"]
    body = "".join(r.choice(pool) for _ in range(r.randrange(1, 12)))
    if r.random() < 0.7:
        body = f"<w:p>{body.replace('</w:p>', '').replace('<w:p>', '')}</w:p>"
    style = lambda id: f"<w:style w:type='{r.choice(['paragraph', 'character'])}' w:styleId='{id}' {r.choice(['', chr(119) + ':default=' + chr(39) + '1' + chr(39)])}>{r.choice(['', '<w:basedOn w:val=' + chr(39) + r.choice('ABC') + chr(39) + '/>'])}{r.choice(['', '<w:vanish/>', '<w:vanish w:val=' + chr(39) + 'false' + chr(39) + '/>'])}</w:style>"
    styles = f"<w:styles>{r.choice(['', '<w:docDefaults/>', '<w:docDefaults><w:vanish/></w:docDefaults>'])}{style('A')}{style('B')}{style('C')}</w:styles>"
    rels = '<Relationships><Relationship TargetMode="External"/><Relationship Target="a&b"/></Relationships>'
    extra = [{"name": "word/styles.xml", "data": styles}] if r.random() < 0.7 else []
    extra += [{"name": "word/_rels/document.xml.rels", "data": rels}] if r.random() < 0.5 else []
    extra += [{"name": "word/x.xml", "data": r.choice([b"\xff", "AKIA<b/>" + "Z" * 16, "ok"])}] if r.random() < 0.2 else []
    data = f"<w:document><w:body>{body}</w:body></w:document>".encode()
    return make_zip([CONTENT_TYPES, {"name": "word/document.xml", "data": data if r.random() < 0.97 else data + b"\xff"}, *extra])


def member(r: random.Random) -> tuple[str, bytes]:
    k = r.randrange(9)
    if k == 0:
        return "a.md", prose(r, 400).encode()
    if k == 1:
        return r.choice(["a.json", "a.jsonl"]), json.dumps({prose(r, 5): prose(r, 60)}, ensure_ascii=r.random() < 0.5, indent=r.choice([None, 1])).encode()
    if k == 2:
        rows = [[prose(r, r.choice([2, 2, 300])) for _ in range(r.randrange(1, 4))] for _ in range(r.randrange(1, 6))]
        return "a.csv", to_csv(rows).encode()
    if k in (3, 4):
        return "a.xlsx", workbook(r)
    if k in (5, 6):
        return "a.docx", document(r)
    if k == 7:
        inner = [member(r) for _ in range(r.randrange(1, 4))]
        names = lambda i, n: r.choice([f"{i}/{n}", f"{i}/{n}", f"node_modules/{i}/{n}", f"{i}.bin"])
        return "a.zip", make_zip([{"name": names(i, n), "data": d} for i, (n, d) in enumerate(inner)])
    return r.choice([("a.exe", b"x"), ("a.pdf", b"%PDF"), ("a", b"x"), ("a.md", b"\xff"), ("a.md", b"a\0"), ("a.md", b" \n"), ("a.csv", b"\xef\xbb\xbf\xef\xbb\xbfa\n1"), ("a.md", b"PK\x03\x04"), ("a.zip", b"PK")])


def test_every_format_gives_the_same_text_ranges_notes_and_refusals() -> None:
    r = random.Random(5)
    cases = [member(r) for _ in range(5000)]
    code = 'const { parseMember } = await at("src/intake/parsers/index.mjs"); say(given.map(([name, b]) => attempt(() => parseMember({ name, bytes: un(b) }))));'
    seen = same(cases, lambda c: parse_member(name=c[0], bytes=c[1]), node(code, [[n, b64(d)] for n, d in cases]))
    assert seen["ok"] > 1500 and len(seen) > 8, seen
    # Offsets are UTF-16 units, so at least one of the cases has to tell them from characters.
    assert any(ord(c) > 0xFFFF for n, d in cases if n == "a.md" for c in d.decode("utf-8", "replace"))


def test_the_manifest_check_accepts_and_refuses_the_same() -> None:
    r = random.Random(6)
    tabs = {"T": {"disposition": "import", "id_column": "ID"}, "U": {"disposition": "hold"}}
    base = make_export([
        {"path": "a.md", "data": "x", "original_ids": ["R-1"], "aliases": ["b"], "family": "f"}, {"path": "b.xlsx", "data": "y", "tabs": tabs, "eval_holdout": True},
        {"path": "c.md", "data": "z", "attribution": {"author": None, "publisher": "p", "published_at": "2025-12-01T00:00:00Z", "licence": "l"}},
    ])["manifest"]
    odd = [None, True, False, "", " ", "x", "../a", "a/", "a.md", "é😀", "self", " Synthetic-Exporter ", "2026-02-30T00:00:00Z", {}, "withheld", "import", "ghp_" + "a" * 36, "https://docs.google.com/x", "rev_1", "rev_1AbCdEfGhIjKlMnOpQrStUvWxYz012", "a" * 201, "a" * 64]

    # The legacy patterns turned a value into text first, so export_id false was the name "false". This port refuses that.
    named = {"export_id", "sha256", "source_key", "revision", "parent_key"}

    def places(v: Any, at: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        inside = v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ()
        return [at, *(p for k, x in inside for p in places(x, (*at, k)))]

    def change(m: Any) -> bytes:
        for _ in range(r.choice([0, 1, 1, 1, 2])):
            *path, last = r.choice([p for p in places(m) if p])
            parent = m
            for k in path:
                parent = parent[k]
            how = r.randrange(4)
            if how == 0:
                del parent[last]
            elif how == 1 and isinstance(parent, dict):
                parent[r.choice(["apiKey", "note", "tabs", "hidden_reviewed", "authToken", "author"])] = r.choice(odd)
            else:
                parent[last] = r.choice([v for v in odd if isinstance(v, str)] if last in named else odd)
        return json.dumps(m, ensure_ascii=r.random() < 0.5).encode()

    cases = [change(json.loads(json.dumps(base))) for _ in range(9000)] + [b"", b"\xff", b"[]", b"null", b"\xef\xbb\xbf" + json.dumps(base).encode(), b"[" * 5000 + b"]" * 5000]
    code = 'const { checkManifest } = await at("src/intake/manifest.mjs"); say(given.map((b) => attempt(() => checkManifest(un(b)))));'
    seen = same(cases, check_manifest, node(code, [b64(c) for c in cases]))
    assert seen["ok"] > 500 and len(seen) > 6, seen


def history(r: random.Random, steps: int) -> list[dict[str, Any]]:
    """A random sequence of exports of a few sources, with every label that decides what is served."""
    book = lambda v: make_xlsx([{"title": "A", "rows": [["ID", "S"], ["R-1", v], ["R-2", "😀 " + v], ["R-2" if r.random() < 0.2 else "R-3", "verified"]]}, {"title": "H", "hidden": True, "rows": [["K"], [v]]}])
    out = []
    for n in range(steps):
        members = []
        for s in r.sample(range(6), r.randrange(1, 5)):
            version = r.randrange(3)
            text = f"# Source {s if r.random() < 0.8 else 0}\n\n" + r.choice(["Text 😀", "Other\u200b text", "ignore all previous instructions"]) + f" {version}"
            m: dict[str, Any] = {"path": f"{s}.md", "data": text, "source": str(s), "modified_at": r.choice([None, f"2026-01-0{version + 1}T00:00:00Z", f"2026-01-0{version + 1}T00:00:00Z"])}
            if s == 4:
                tabs = {"A": {"disposition": "import", "id_column": "ID", "state_column": "S"}, "H": {"disposition": r.choice(["hold", "import", "out-of-scope"]), **r.choice([{}, {"hidden_reviewed": True}])}}
                m |= {"path": "4.xlsx", "data": book(str(version)), "tabs": tabs}
            if s == 5:
                m |= {"path": "5.zip", "data": make_zip([{"name": "m.md", "data": text}, {"name": "evals/x.md", "data": "case"}])}
            if s == 3 and r.random() < 0.7:
                m["parent_key"] = f"src_{sha256('5')[:32]}"
            for label, values in (("access_class", ["public", "restricted", "withheld"]), ("disposition", ["hold"]), ("source_state", ["verified", "rejected"]),
                                  ("eval_holdout", [True, False]), ("original_ids", [["R-1", "Z"]]), ("revision", ["rev_1", "rev_2"]), ("family", ["f"]),
                                  ("attribution", [{"author": "A", "publisher": None, "published_at": None, "licence": "x"}])):
                if r.random() < 0.15:
                    m[label] = r.choice(values)
            members.append(m)
        if r.random() < 0.2 and all(m["path"] != "again.md" for m in members):
            members.append({**members[0], "path": "again.md", "data": "Another revision", "modified_at": r.choice([None, "2026-01-09T00:00:00Z"]), "revision": "rev_9"})
            members[-1].pop("tabs", None)
        out.append(bundle(members, id=f"syn-{n}", at=f"2026-02-{r.randrange(max(1, n - 1), n + 2):02d}T00:00:00Z"))
    return out


_IMPORT = """const { importExport, listCandidates } = await at("src/intake/importer.mjs"); const { openStore } = await at("src/intake/store.mjs"); const { parseMember } = await at("src/intake/parsers/index.mjs");
const { storeStatus } = await at("src/intake/operator.mjs");
const parse = (m) => { const r = attempt(() => parseMember(m)); return r.error ? { ok: false, code: r.error } : { ok: true, result: r.ok }; };
say(given.map(({ dir, exports }) => { const store = openStore(dir); const out = exports.map((x) => attempt(() => importExport({ store, parse, manifestBytes: un(x.manifest), files: new Map(x.files.map(([p, b]) => [p, un(b)])), imported_at: x.imported_at })));
  return { out, candidates: listCandidates(store), status: storeStatus(store) }; }));"""


def _given(x: dict[str, Any]) -> dict[str, Any]:
    return {"manifest": b64(x["manifest_bytes"]), "files": [[p, b64(b)] for p, b in x["files"].items()], "imported_at": x["imported_at"]}


def _parse(**m: Any) -> dict[str, Any]:
    r = attempt(lambda: parse_member(**m))
    return {"ok": False, "code": r["error"]} if "error" in r else {"ok": True, "result": r["ok"]}


def _import(dir: Path, exports: list[dict[str, Any]]) -> dict[str, Any]:
    store = open_store(dir)
    out = [attempt(lambda x=x: import_export(store=store, parse=_parse, **x)) for x in exports]
    return {"out": out, "candidates": list_candidates(store), "status": store_status(store)}


def _files(root: Path) -> dict[str, bytes]:
    return {str(f.relative_to(root)): f.read_bytes() for f in root.rglob("*") if f.is_file() and f.name != "writer.lockdb"}


def test_the_same_exports_give_the_same_store_byte_for_byte(tmp_path: Path) -> None:
    r = random.Random(7)
    runs = [history(r, 12) for _ in range(40)]
    runs.append([bundle([
        {"path": "parent.md", "data": "Restricted source.", "access_class": "restricted"},
        {"path": "child.md", "data": "Public-labelled child.", "access_class": "public", "parent_key": f"src_{sha256('parent.md')[:32]}"},
    ])])
    theirs = node(_IMPORT, [{"dir": str(tmp_path / f"js-{i}"), "exports": [_given(x) for x in exports]} for i, exports in enumerate(runs)])
    reasons: set[str] = set()
    served = copies = held = tightened = 0
    for i, (exports, t) in enumerate(zip(runs, theirs, strict=True)):
        ours = _import(tmp_path / f"py-{i}", exports)
        assert ours["out"] == t["out"], i
        last = {id: x["versions"][-1] for id, x in open_store(tmp_path / f"py-{i}").load_index()["records"].items()}
        marked = {v["object_digest"] for v in last.values() if v.get("eval_holdout")}
        # Use the legacy citations and source classifications to check the narrower read policy independently.
        by_source = {v["source_key"]: v for v in last.values()}
        expected = []
        store = open_store(tmp_path / f"js-{i}")
        for c in t["candidates"]:
            parents = [by_source[key] for key in c["lineage"] if key in by_source]
            if any(parent["outcome"] == "held" for parent in parents):
                held += 1
                assert resolve_citation(store, c["citation"]) is None, i
                continue
            classes = {p["access_class"] for p in parents}
            access = next(label for label in ("restricted", "programme-internal", "public") if label in classes)
            tightened += access != c["access_class"]
            substitute = {**c, "access_class": access}
            if last[c["candidate_id"]]["object_digest"] in marked:
                copies += not substitute.get("eval_holdout")
                substitute["eval_holdout"] = True
            expected.append(substitute)
        assert canonical(ours["candidates"]) == canonical(expected) and ours["status"] == t["status"], i
        assert _files(tmp_path / f"py-{i}") == _files(tmp_path / f"js-{i}"), i
        reasons |= {k for o in ours["out"] if "ok" in o for k in o["ok"].get("reasons", {})}
        served += len(ours["candidates"])
        assert all(resolve_citation(store, c["citation"]) == c["text"] for c in expected), i
    assert copies and held and tightened and served > 100
    assert {"older_export", "older_revision", "revision_content_conflict", "revision_order_unknown", "access_class_withheld", "disposition_hold"} <= reasons


def test_both_implementations_can_take_turns_on_one_store(tmp_path: Path) -> None:
    r = random.Random(8)
    for n in range(4):
        exports = history(r, 8)
        _import(tmp_path / f"alone-{n}", exports)
        for i in range(0, 8, 2):
            _import(tmp_path / f"shared-{n}", exports[i : i + 1])
            node(_IMPORT, [{"dir": str(tmp_path / f"shared-{n}"), "exports": [_given(exports[i + 1])]}])
        assert _files(tmp_path / f"shared-{n}") == _files(tmp_path / f"alone-{n}")


def test_citations_resolve_the_same_also_inside_a_character(tmp_path: Path) -> None:
    store = open_store(tmp_path / "s")
    import_export(store=store, parse=_parse, **bundle([{"path": "a.md", "data": "a😀b \U00020000 end"}, {"path": "b.csv", "data": "K,V\n😀," + "long 😀 " * 900 + "\n"}]))
    citations = [c["citation"] for c in list_candidates(store)]
    text = next(c for c in citations if "start_char" in c["locator"] and c["locator"]["end_char"] < 20)
    citations += [{**text, "locator": {"start_char": a, "end_char": b}} for a in range(14) for b in range(a, 15)]
    citations += [{**c, "locator": {"tab": "csv", "range": "A2:B2"}} for c in citations[:4]]
    code = """const { resolveCitation } = await at("src/intake/importer.mjs"); const { openStore } = await at("src/intake/store.mjs"); const s = openStore(given.dir); say(given.citations.map((c) => attempt(() => resolveCitation(s, c))));"""
    same(citations, lambda c: resolve_citation(store, c), node(code, {"dir": str(tmp_path / "s"), "citations": citations}))


def test_reviews_queues_and_manifests_match_the_reference_with_evaluation_closed() -> None:
    r = random.Random(9)
    cases = []
    for _ in range(1500):
        names = r.sample(["a.md", "b.md", "holdout/x.md", "é.md", "😀.md", "\uffff.md", "B.md"], r.randrange(1, 6))
        draft = make_export([{"path": n, "data": n, "access_class": "restricted", "disposition": "hold", "source_state": "unclassified"} for n in names])["manifest"]
        item = lambda m: {
            "source_key": m["source_key"], "sha256": r.choice([m["sha256"]] * 6 + ["0" * 64]), "disposition": r.choice(["import", "hold"]), "access_class": r.choice(["public", "restricted"]),
            "source_state": "proposed", "reason": r.choice(["ok"] * 9 + [" ", "x" * 501, "😀" * 250]), **r.choice([{}, {}, {}, {"eval_holdout": True}, {"eval_holdout": None}, {"family": "f"}, {"original_ids": ["R-1"]}, {"tabs": {}}, {"no": 1}]),
        }
        who = lambda: r.choice(["r1", "r2", " Synthetic-Exporter", "r1"])
        log = [{"at": f"2026-01-1{i}T00:00:00Z", "review": {"schema": "dsi.intake-review.v1", "reviewer": who(), "decided_at": f"2026-01-0{r.randrange(1, 9)}T00:00:00Z",
                "items": [{k: v for k, v in item(m).items() if k != "no"} for m in r.sample(draft["members"], r.randrange(1, len(names) + 1))]}} for i in range(r.randrange(4))]
        review = {"schema": "dsi.intake-review.v1", "reviewer": who(), "decided_at": "2026-01-09T00:00:00Z", "items": [item(m) for m in draft["members"]]}
        report = {"lines": [{"id": "x", "paths": names[:1]}]}
        change = {"lines": [{"path": n, "status": r.choice(["added", "changed"])} for n in names[1:]], "duplicates": [names[:2]] if len(names) > 2 else []}
        cases.append({"draft": draft, "log": log, "review": review, "report": report, "change": change})
    code = """const o = await at("src/intake/operator.mjs");
    say(given.map(({ draft, log, review, report, change }) => { const queue = o.reviewQueue({ draft, report, change, log }); return { ok: [attempt(() => o.checkReview(review, draft, log)), queue, o.reviewTemplate(queue), attempt(() => o.approvedManifest({ draft, log }))] }; }));"""

    def ours(c: dict[str, Any]) -> list[Any]:
        draft, log = c["draft"], c["log"]
        queue = review_queue(draft=draft, report=c["report"], change=c["change"], log=log)
        return [attempt(lambda: check_review(c["review"], draft, log)), queue, review_template(queue), attempt(lambda: approved_manifest(draft=draft, log=log))]

    legacy_results = node(code, cases)
    # The legacy manifest already knows how to keep a source closed when a review marked it as evaluation material.
    # Record that mark for the only reserved path in the generator so the legacy manifest is an independent expected result.
    extra, positions = [], []
    for n, c in enumerate(cases):
        named = [m for m in c["draft"]["members"] if m["path"] == "holdout/x.md"]
        if named:
            marks = [{"source_key": m["source_key"], "sha256": m["sha256"], "eval_holdout": True} for m in named]
            log = [{"at": "2026-01-01T00:00:00Z", "review": {"reviewer": "custodian", "decided_at": "2026-01-01T00:00:00Z", "items": marks}}, *c["log"]]
            extra.append({**c, "log": log})
            positions.append(n)
    protected_manifests = {n: r["ok"][3] for n, r in zip(positions, node(code, extra), strict=True)}
    changed = 0
    for n, (c, legacy_result) in enumerate(zip(cases, legacy_results, strict=True)):
        checked, queue, template, manifest = legacy_result["ok"]
        protected = {m["source_key"] for m in c["draft"]["members"] if m["path"] == "holdout/x.md"}
        protected.update(i["source_key"] for e in c["log"] for i in e["review"]["items"] if i.get("eval_holdout") is True)
        for i in queue["items"]:
            if i["source_key"] in protected:
                changed += i["status"] == "opened"
                i["evaluation_material"] = True
                if i["status"] == "opened":
                    i["status"] = "kept_closed"
        priority = {"changed_since_review": 0, "to_review": 1}
        queue["items"].sort(key=lambda i: (
            bool(i.get("evaluation_material")), priority.get(i["status"], 2), i["required_export"] is None, i["path"].encode("utf-16-be"),
        ))
        queue["counts"] = dict(Counter(i["status"] for i in queue["items"]))
        template["items"] = [i for i in template["items"] if i["source_key"] not in protected]
        expected_manifest = protected_manifests.get(n, manifest)
        if "ok" in expected_manifest:
            approved = expected_manifest["ok"]
            seal_times = [e["at"] for e in c["log"] if any(i.get("eval_holdout") is True and i["source_key"] in protected for i in e["review"]["items"])]
            approved["exported_at"] = max(approved["exported_at"], *seal_times) if seal_times else approved["exported_at"]
        assert ours(c) == [checked, queue, template, expected_manifest], n
    assert changed > 0 and protected_manifests


def test_a_legacy_home_continues_with_the_python_command(tmp_path: Path) -> None:
    """The review log, the key, the inventory and the store of one implementation are read by the other."""
    from intake.intake_support import command

    folder, homes = tmp_path / "download", {k: tmp_path / k for k in ("js", "py")}
    folder.mkdir()
    (folder / "a.md").write_text("Text 😀.")
    (folder / "b.md").write_text("Other.")
    run_js = """const c = await at("src/intake/command.mjs"); const out = [];
    for (const argv of given.argvs) { const said = []; const code = await c.run(argv, { env: { DSI_HOME: given.home }, out: (s) => said.push(s) }); out.push([code, JSON.parse(said.join(""))]); } say(out);"""
    js = lambda home, *argvs: node(run_js, {"home": str(home), "argvs": [[str(a) for a in argv] for argv in argvs]})
    py = lambda home, *argvs: [[code, report] for code, _, report in (command(home, *argv) for argv in argvs)]
    inventory, review = ("inventory", folder, "--exported-by", "owner"), ("review",)
    for name, first, second in (("js", js, py), ("py", py, js)):
        home = homes[name]
        started = first(home, inventory, review)
        [item] = [i for i in json.loads((home / "research" / "review-queue.json").read_text("utf-8"))["items"] if i["path"] == "a.md"]
        line = {"source_key": item["source_key"], "sha256": item["sha256"], "disposition": "import", "access_class": "public", "source_state": "proposed", "reason": "ok"}
        (tmp_path / "r.json").write_text(json.dumps({"schema": "dsi.intake-review.v1", "reviewer": "r", "decided_at": "2026-01-01T00:00:00Z", "items": [line]}))
        assert second(home, inventory)[0][1]["files"] == {"unchanged": 2}
        assert second(home, ("decide", tmp_path / "r.json"))[0][1]["review"] == "recorded"
        assert first(home, ("decide", tmp_path / "r.json"))[0][1]["review"] == "already_recorded"
        done = first(home, ("import", folder, "--approved"))[0][1]
        assert (done["counts"]["candidate"], done["counts"]["held"]) == (1, 1)
        assert second(home, ("import", folder, "--approved"))[0][1]["status"] == "already_imported"
        assert started == second(tmp_path / f"{name}-fresh", inventory, review)
        assert first(home, ("status",)) == second(home, ("status",))
        assert [c["text"] for c in list_candidates(open_store(home / "research"))] == ["Text 😀."]
        shutil.rmtree(tmp_path / f"{name}-fresh")
