"""Retrieval against the legacy implementation, on generated and nasty input. Numbers have to be equal to the last digit."""

from __future__ import annotations

import base64
import json
import random
import subprocess
import unicodedata
from types import SimpleNamespace
from typing import Any

import pytest
from legacy import ROOT, needs_legacy
from retrieval.retrieval_support import index_job, legacy_jobs, run, search_job

from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.retrieval import command
from dsi_intelligence.retrieval.bench.corpus import DEV, chunk_of, document_of
from dsi_intelligence.retrieval.code_pool import code_pool
from dsi_intelligence.retrieval.contradictions import possible_conflicts
from dsi_intelligence.retrieval.filters import filter_problem
from dsi_intelligence.retrieval.interface import result_problems
from dsi_intelligence.retrieval.numbers import fixed, log
from dsi_intelligence.retrieval.pack import estimate_tokens, format_citation
from dsi_intelligence.retrieval.question import answer_form, names_in, parts_of_question, with_subject
from dsi_intelligence.retrieval.rank import bounded, literals, words

pytestmark = needs_legacy

VOCABULARY = (
    "the a of Marlow Pay Seagrass reserve factor reserveFactorBps supplyRate rayMul supply rate ray multiplication oracle price stale feed bridge bridges wrapped lease worker "
    "fee fees percent 3 30 5 1,000 1000 7.5% 3600s audit 1 2 V2 V3 v3 council holds upgrade key Key can cannot can't never not pause paused withdrawals pools pool HTTPServer "
    "reorganizations reorganization ties policies process addresses classes used SYN-E1 SYN-E10 page timeout seconds team who first second fourth twice thirteen validators sign "
    "March January 2026 when by Example Labs `page` \"reserve factor\" x_y $id a1 foo_bar_baz <<END >> Größe naïve STRASSE ΟΔΟΣ ǅ ﬁnance ①② Ⅷ \U0001f600 \U0001d400 \U00010400\U00010428 "
    "İstanbul ſign Kelvin e\u0301te\u0301 数据 価格 \u202e \u2028 \ufeff \"\U0001f600\" \"ab"
).split(" ")
JOINTS = [" ", " ", " ", " ", " ", ". ", ", ", "? ", "; ", "\n", " and ", ", and who ", " and how much ", "-", "", "'", '"', "`", "\u00a0"]
STARTS = ["", "", "What is ", "Who ", "How many ", "When was ", "Which team ", "How long ", "What does ", "how much ", "On what date ", "Which exchange "]


def text(r: random.Random, n: int) -> str:
    return "".join(r.choice(VOCABULARY) + r.choice(JOINTS) for _ in range(r.randrange(n) + 1))


def question(r: random.Random) -> str:
    return r.choice(STARTS) + text(r, 9) + r.choice(["", "?", " it?", " did they do?"])


def same(ours: Any, theirs: Any, at: str = "") -> None:
    """Equal values, where a whole float and an integer are one number and a tuple is a list. Names the first place that differs."""
    if isinstance(theirs, dict):
        assert isinstance(ours, dict) and set(ours) == set(theirs), (at, sorted(set(ours) ^ set(theirs)))
        for k, v in theirs.items():
            same(ours[k], v, f"{at}/{k}")
    elif isinstance(theirs, list):
        assert isinstance(ours, list | tuple) and len(ours) == len(theirs), (at, ours, theirs)
        for i, (a, b) in enumerate(zip(ours, theirs, strict=True)):
            same(a, b, f"{at}/{i}")
    else:
        assert ours == theirs and isinstance(ours, bool) == isinstance(theirs, bool), (at, ours, theirs)


def compare(cases: list[tuple[str, str, list[Any]]], ours: list[Any]) -> None:
    theirs = legacy_jobs([("call", {"file": f, "name": n, "args": a}) for f, n, a in cases])
    for (_, name, args), a, b in zip(cases, ours, theirs, strict=True):
        assert "ok" in b, (name, args, b)
        same(a, b["ok"], f"{name} {args!r}")


def test_text_functions_agree() -> None:
    r = random.Random(1)
    texts = [text(r, 12) for _ in range(2500)] + [question(r) for _ in range(2500)]
    for file, name, f in (("rank", "words", words), ("rank", "literals", literals), ("pack", "estimateTokens", estimate_tokens),
                          ("question", "partsOfQuestion", parts_of_question), ("question", "namesIn", names_in)):
        compare([(file, name, [s]) for s in texts], [f(s) for s in texts])
    parts = [parts_of_question(s) for s in texts]
    compare([("question", "withSubject", [p]) for p in parts], [with_subject(p) for p in parts])
    pairs = [(s, r.choice(VOCABULARY)) for s in texts]
    compare([("rank", "bounded", [a, b]) for a, b in pairs if b], [bounded(a, b) for a, b in pairs if b])


def test_quoted_texts_are_counted_in_utf16_units() -> None:
    cases = [q + c * n + q2 + rest for q in '"`' for q2 in '"`' for c in ("a", "\U0001f600", "é") for n in (0, 1, 2, 99, 100, 101, 199, 200, 201) for rest in ("", "ab1`", 'x"yz"')]
    compare([("rank", "literals", [s]) for s in cases], [literals(s) for s in cases])


def test_answer_forms_agree() -> None:
    r = random.Random(2)
    queries, texts = [question(r) for _ in range(700)], [text(r, 14) for _ in range(60)]
    queries += [f"Which {w} did it?" for w in ("firm", "Team", "bank")] + ["What did the FOURTH audit find?", "when \U0001f600" + "x" * 36 + " it?", "when " + "x" * 38 + " it?", "whoſe"]
    [theirs] = legacy_jobs([("forms", {"queries": queries, "texts": texts})])
    forms = [answer_form(q) for q in queries]
    assert sum(f is not None for f in forms) > 200
    for q, f, t in zip(queries, forms, theirs["ok"], strict=True):
        assert (None if f is None else [f(s) for s in texts]) == t, q


def test_conflict_hints_agree() -> None:
    r = random.Random(3)
    frames = ["The {0} pool owner {1} pause withdrawals after {2} blocks", "Example pools charge {2} for each {0} trade and {1} wait", "{0} validators {1} sign {2} messages every day"]
    change = [["Marlow", "Größe", "\U0001f600", "bridges"], ["can", "cannot", "can't", "CAN\u2019T", "never", "no", "do not"], ["30", "5", "1,000", "1000", "7.5 %", "7.5%", "3600s", "x30", "v2", "-3", "3\u00a0%"]]

    def passage(frame: str) -> str:
        end = lambda: r.choice([". ", "\n", "? ", "! ", ".\u2028", "; "])
        return "".join((frame if r.random() < 0.7 else r.choice(frames)).format(*map(r.choice, change)) + end() for _ in range(r.randrange(1, 4)))

    cases = [[{"id": f"p{i}", "text": r.choice(["", text(r, 6)]) + passage(frame)} for i in range(r.randrange(2, 5))] for frame in frames for _ in range(300)]
    ours = [possible_conflicts(c) for c in cases]
    assert sum(map(bool, ours)) > 300
    compare([("contradictions", "possibleConflicts", [c]) for c in cases], ours)


def test_indexes_rank_with_the_same_numbers() -> None:
    r = random.Random(4)
    jobs = []
    for n in range(40):
        docs = [{"id": r.choice(["d\U0001f600", "d\uffff", "d", "é"]) + str(i), "text": text(r, 40), "title": r.choice([None, text(r, 3)]), "topic": r.choice([None, "fees"]),
                 "original_ids": r.choice([[], ["SYN-E1"], ["SYN-E10", "x"]]), "symbols": r.choice([[], ["supplyRate", "rayMul"], ["Marlow"]]),
                 "citation": r.choice([{}, {"path": "src/rayMul.mjs"}])} for i in range(r.randrange(0, 30))]
        jobs.append({"docs": docs, "queries": [question(r) for _ in range(8)] + ["", "supplyRate rayMul"], "names": r.choice([[], [["marlow"]], [["audit", "1"], ["v3"]], [["the"]]]), "dim": [1024, 64][n % 2]})
    for j, t in zip(jobs, legacy_jobs([("index", j) for j in jobs]), strict=True):
        same(index_job(**j), t["ok"])


def documents(r: random.Random) -> list[dict[str, Any]]:
    out = []
    shared = text(r, 12)
    for i in range(r.randrange(1, 25)):
        d: dict[str, Any] = {"id": f"doc.{i}", "title": r.choice(["note", "Marlow Pay fee", None]), "topic": r.choice(["fees", "audits"]), "text": shared if r.random() < 0.2 else text(r, 25)}
        for k, v in (("state", ["verified", "proposed", "rejected", "unclassified"]), ("confidence", ["high", "low"]), ("supersedes", [["doc.0"], ["doc.1", "doc.2"]]),
                     ("valid_from", ["2026-01-10T00:00:00Z", "2026-05-01T00:00:00Z", "bad"]), ("review_expires_at", ["2026-03-01T00:00:00Z", "bad"]), ("original_ids", [["SYN-E1"], ["SYN-E10"]]),
                     ("source_id", ["src_" + "1" * 32, "src_" + "2" * 32]), ("injection_suspect", [True])):
            if r.random() < 0.15:
                d[k] = r.choice(v)
        if r.random() < 0.3:
            d |= {"claim": r.choice(["claim.a", "claim.b"]), "stance": r.choice(["supports", "disputes", "unclear"])}
        if r.random() < 0.3:
            d["extra"] = r.choice([{"access_class": "public", "decision_checked": True}, {"lineage": ["src_1", "src_2"]}, {"lineage": ["src_2"], "access_class": "restricted"}])
        out.append(d)
    return out


def test_whole_searches_and_packs_agree() -> None:
    r = random.Random(5)
    jobs = []
    for _ in range(120):
        code = [{"id": f"code.{i}", "title": r.choice(["src/a.mjs supplyRate", "x"]), "path": r.choice(["src/a.mjs", "src/lib/b.mjs", "evals/c.mjs"]), "start_line": 1 + i,
                 "text": text(r, 15), "symbols": r.choice([None, ["supplyRate"], ["rayMul"]])} for i in range(r.randrange(8))]
        docs, model, rerank = documents(r), r.random() < 0.3, r.random() < 0.3
        arms = ["exact", "lexical", *(["hashed"] if r.random() < 0.2 else []), *(["symbol"] if r.random() < 0.2 else []), *(["learned"] if model else [])]
        config = {"arms": arms, **({"min_rerank": 0.5} if rerank and r.random() < 0.5 else {}), **r.choice([{}, {}, {"depth": 3}, {"cache_size": 1}, {"names": False}, {"answer_form": False}, {"parts": False}, {"max_per_source": 1}, {"max_opposing": 1}, {"rerank_depth": 2}, {"min_coverage": 0.1}])}
        asks = []
        for _ in range(6):
            a = {"query": question(r), "as_of": r.choice(["2026-06-01T00:00:00Z", "2026-02-01T00:00:00Z"]), "revision": "a" * 40, "k": r.choice([1, 2, 5, 8]), "budget": r.choice([60, 300, 900, 4000])}
            if r.random() < 0.3:
                a["filters"] = r.choice([{"topics": ["fees"]}, {"pool": "code"}, {"paths": ["src/"]}, {"confidence": ["high"], "states": ["verified", "superseded"]}, {"valid_from_after": "2026-01-05T00:00:00Z"},
                                         {"valid_from_before": "2026-01-05T00:00:00Z"}, {"source_ids": ["src_2"]}, {"access_classes": ["public"]}, {"revisions": ["rev_1"]}, {}, {"nope": 1}])
            if r.random() < 0.1:
                a["withdraw"] = ["doc.1", "doc.2"]
            asks += [a, {**a}] if r.random() < 0.2 else [a]
        jobs.append({"docs": docs, "code": code, "exclude": r.choice([[], ["doc.3"]]), "hide": {"noEmbedding": ["doc.4"], "otherAudience": r.choice([[], ["doc.0", "doc.5"]])}, "model": model, "rerank": rerank, "config": config, "asks": asks})
    answered = packed = compound = cached = 0
    for j, t in zip(jobs, legacy_jobs([("search", j) for j in jobs]), strict=True):
        ours = search_job(**j)
        reference = t["ok"]
        if j["model"]:
            # The legacy builder embeds these rows, although its search also excludes them. Compare all remaining vectors
            # and the full result, and require the protected rows to be absent from the native index.
            withheld_docs = set(j["exclude"])
            withheld_code = {c["id"] for c in j["code"] if c["path"].startswith("evals/")}
            vectors = [[row for row in rows if row[0] not in withheld]
                       for rows, withheld in zip(reference["vectors"], (withheld_docs, withheld_code), strict=True)]
            reference = {**reference, "vectors": vectors}
        same(ours, reference)
        for o in ours["out"]:
            answered += o["x"]["status"] == "ok"
            packed += o["pack"]["ok"]
            compound += "parts" in o["x"]
            cached += o["x"].get("cached") is True
    assert min(answered, packed) > 100 and compound > 50 and cached > 10, (answered, packed, compound, cached)


def test_code_pools_agree() -> None:
    r = random.Random(6)
    lines = ["const a = 1;", "// Größe", "", "  ", "export function f() {", "}", "\ufeff", "\U0001f600 x", "x" * 700, "\r", "/** note */"]
    jobs, inputs = [], []
    for n in range(300):
        files: dict[str, bytes] = {}
        for i in range(r.randrange(1, 5)):
            files[r.choice(["src/a", "b/é", "b/\U0001f600", "z"]) + f"{i}.mjs"] = r.choice(["\n", "\n", "\r\n"]).join(r.choice(lines) for _ in range(r.randrange(40))).encode() + r.choice([b"", b"\n", b"\n\n", b"\xff", b"\0"] if r.random() < 0.3 else [b""])
        symbols = []
        for p, b in files.items():
            for k in range(r.randrange(6)):
                start = r.randrange(len(b) + 1)
                symbols.append({"path": p, "name": f"s{k % 4}", "span": {"start": start, "end": r.randrange(start, len(b) + 1)}})
        index = {"schema": "dsi.code-index.v1", "repo": "example/synthetic", "commit": "a" * 40, "files": {p: {"blob": sha256(b)[:40], "bytes": len(b)} for p, b in files.items()}, "symbols": symbols}
        if n % 50 == 7:
            index["repo"] = "not a repo"
        size = r.choice([60, 300, 4000])
        inputs.append((index, files, size))
        jobs.append(("pool", {"index": index, "files": {p: base64.b64encode(b).decode() for p, b in files.items()}, "max_bytes": size}))
    total = 0
    for (index, files, size), t in zip(inputs, legacy_jobs(jobs), strict=True):
        if "error" in t:
            with pytest.raises(DsiError) as e:
                code_pool(index=index, read=lambda ps, f=files: {p: f[p] for p in ps}, max_bytes=size)
            assert e.value.code == t["error"]
            continue
        p = code_pool(index=index, read=lambda ps, f=files: {p: f[p] for p in ps}, max_bytes=size)
        same({"chunks": p.chunks(), "skipped": p.skipped, "digest": p.index_digest, "revision": p.revision}, t["ok"])
        total += len(p.chunks())
    assert total > 500


def test_filters_and_the_interface_check_refuse_the_same() -> None:
    odd = [None, True, 0, "", "x", "documents", "code", [], ["a"], ["a" * 200], ["a" * 201], ["\U0001f600" * 100], ["\U0001f600" * 101], [1], ["a"] * 64, ["a"] * 65, {}, "2026-01-01T00:00:00Z", "2026-02-30T00:00:00Z"]
    names = ["pool", "topics", "states", "source_ids", "paths", "valid_from_after", "entities", "nope", "constructor", "__proto__x"]
    filters = [{n: v} for n in names for v in odd] + [*odd, {"pool": "code", "topics": ["x"]}, {"pool": "code", "topics": []}]
    compare([("filters", "filterProblem", [f]) for f in filters], [filter_problem(f) for f in filters])

    d = document_of(DEV["documents"][0])
    p = {"id": "doc.x", "kind": "doc", "source": d["citation"], "digest": d["digest"], "text": d["text"], "supported": True, "trust": "simulated", "state": "verified", "access_class": None, "injection_suspect": False}
    good = {"status": "ok", "revision": "a" * 40, "release": {"generation": 1, "manifest_sha256": "b" * 64}, "passages": [p], "excluded": [{"id": "x", "reason": "y"}], "degraded": [], "possible_conflicts": [], "evidence": {"origins": 1, "passages": 1}}
    results: list[Any] = [None, [], "x", good, {**good, "status": "refused", "code": "x", "passages": []}]
    values = [None, True, 0, 1, "", "ok", "refused", "a" * 40, [], [None], [{}], {}, {"generation": 1}, {"origins": 0, "passages": 1}, {"generation": 1.5, "manifest_sha256": "b" * 64}]
    for k in good:
        results += [{**good, k: v} for v in values if not (k == "excluded" and v == [None])] + [{x: v for x, v in good.items() if x != k}]
    for k in [*p, "copies", "claim", "stance", "disputed"]:
        results += [{**good, "passages": [{**p, k: v}]} for v in [*values, [{"id": "c", "source": d["citation"]}], "claim.x"]] + [{**good, "passages": [{x: v for x, v in p.items() if x != k}]}]
        results += [{**good, "passages": [{**p, "claim": "claim.x", "stance": "supports", "disputed": True, k: v}]} for v in values]
    ours = [result_problems(x) for x in results]
    assert ours[3] == [] and sum(map(bool, ours)) > 300
    compare([("interface", "resultProblems", [x]) for x in results], ours)


def test_citations_read_the_same() -> None:
    d, c = document_of(DEV["documents"][0])["citation"], chunk_of(DEV["code"][0])["citation"]
    cases = [d, c, {**d, "locator": {"page": 3}}, {**d, "locator": {"tab": "Gaps", "range": "A2:B2"}}]
    compare([("pack", "formatCitation", [x]) for x in cases], [format_citation(x) for x in cases])


def node(source: str, value: Any) -> Any:
    code = f'const v = JSON.parse(require("fs").readFileSync(0, "utf8")); process.stdout.write(JSON.stringify(({source})(v)));'
    return json.loads(subprocess.run(["node", "-e", code], input=json.dumps(value).encode(), capture_output=True, check=True).stdout)


def test_logarithms_and_roundings_have_the_same_last_digit() -> None:
    r = random.Random(8)
    xs = [1 + (n - d + 0.5) / (d + 0.5) for n in (1, 2, 3, 10, 51, 1000, 4001, 39000) for d in range(0, n + 1, max(1, n // 900))]
    xs += [r.uniform(1, 1 + 10.0 ** r.randrange(-8, 9)) for _ in range(40000)] + [1.0, 2.0, 4.0, 1 + 2**-52, 2 - 2**-52, 1 + 2**-21]
    assert [log(x) for x in xs] == node("(v) => v.map(Math.log)", xs)
    ys = [*(k / 2**9 for k in range(-600, 600)), *(r.uniform(0, 3) for _ in range(5000)), 1e-9, 0]
    for digits in (0, 1, 2, 4, 6):
        assert [fixed(y, digits) for y in ys] == node(f"(v) => v.map((x) => Number(x.toFixed({digits})))", ys)


def test_every_character_is_split_the_same_way() -> None:
    """Python 3.13 knows Unicode 15.1 and Node 22 knows 17. Only characters that are newer than Python's tables may differ."""
    chars = [chr(c) for c in range(0x110000) if not 0xD800 <= c <= 0xDFFF]
    lines = ["".join(f" a{c}b B{c}c1 {c}" for c in chars[i : i + 16]) for i in range(0, len(chars), 16)]
    theirs = legacy_jobs([("many", {"file": "rank", "name": "words", "each": lines})])[0]["ok"]
    different = [i for i, (line, t) in enumerate(zip(lines, theirs, strict=True)) if words(line) != t]
    for i in different:
        assert any(unicodedata.category(c) == "Cn" for c in chars[i * 16 : i * 16 + 16]), hex(ord(chars[i * 16]))
    assert len(different) < 12


@pytest.mark.parametrize("action", ["bench", "scenarios", "independent", "scale"])
def test_the_command_reports_the_same_quality(action: str) -> None:
    argv, out = [action, *(["--passages", "150"] if action == "scale" else ["--rows"])], []
    assert run(command.run(argv, SimpleNamespace(out=out.append))) == 0
    r = subprocess.run(["node", "--no-warnings", f"{ROOT}/src/cli/dsi.mjs", "retrieval", *argv], capture_output=True, check=True)
    measured = {"latency_ms", "index_ms", "query_ms", "index_mib", "node", "python"}

    def judged(x: Any) -> Any:
        return {k: judged(v) for k, v in x.items() if k not in measured} if isinstance(x, dict) else [judged(v) for v in x] if isinstance(x, list) else x

    assert judged(json.loads(out[0])) == judged(json.loads(r.stdout))
