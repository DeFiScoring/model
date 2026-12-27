"""Text the way the stored records count and read it: UTF-16 units, the blanks and the numbers of JavaScript."""

from __future__ import annotations

import contextlib
import math
import time

import pytest

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.intake.jstext import narrow, stringify, to_number, trim, units, valid_json, wide
from dsi_intelligence.intake.parsers.index import parse_member


def test_wide_text_has_one_item_for_each_utf_16_unit() -> None:
    for s in ("", "abc", "é\uffff", "a😀b\U0010ffff", "\ud800x"):
        assert len(wide(s)) == units(s) and narrow(wide(s)) == s
    assert narrow(wide("a😀b")[3:]) == "b"


def test_blanks_and_numbers_are_those_of_javascript() -> None:
    assert trim("\ufeff\u00a0 a \u2028") == "a" and trim("\x85a\x1c") == "\x85a\x1c"
    assert [to_number(s) for s in ("", " 7 ", "0x10", "0b11", "-Infinity", "1e3", ".5")] == [0, 7, 16, 3, -math.inf, 1000, 0.5]
    assert all(math.isnan(to_number(s)) for s in ("1_0", "٣", "nan", "inf", "-0x1", "1 2"))
    assert stringify({"b": 1, "10": 2.0, "9": 1e21, "a": "😀\u2028"}) == '{"9":1e+21,"10":2,"b":1,"a":"😀\u2028"}'
    assert not valid_json("NaN") and not valid_json("\u00a01") and valid_json(" 1\r\n")


def test_every_passage_is_the_text_between_its_offsets_also_beyond_the_basic_plane() -> None:
    text = "\n\n".join(f"# Part {i} 😀\n\n" + "Wort 𝔘 " * 700 for i in range(4))
    [d] = parse_member(name="a.md", bytes=text.encode())["documents"]
    w = wide(d["text"])
    ends = [narrow(w[s["start"] : s["end"]]) for s in d["segments"]]
    assert len(ends) > 4 and max(s["end"] for s in d["segments"]) == units(d["text"]) > len(d["text"])
    assert not any("\ud800" <= c <= "\udfff" for e in ends for c in e), "no character is cut in two"
    assert "".join("".join(ends).split()) == "".join(d["text"].split())


@pytest.mark.parametrize(("name", "text"), [
    ("a.md", " " * 2_000_000 + "x"), ("a.md", "\n" * 1_000_000 + "x"), ("a.md", "#" * 1_000_000), ("a.md", "word " * 300_000), ("a.md", "x" * 2_000_000),
    ("a.csv", "a,b\n" + "\n" * 300_000), ("a.json", '"' + "\\u0020" * 200_000 + 'x"'), ("a.json", "[" * 500_000 + "]" * 500_000),
], ids=["blanks", "lines", "marks", "words", "one-word", "csv-lines", "escapes", "nesting"])
def test_hostile_repetition_takes_linear_time(name: str, text: str) -> None:
    start = time.monotonic()
    with contextlib.suppress(DsiError):
        parse_member(name=name, bytes=text.encode())
    assert time.monotonic() - start < 8
