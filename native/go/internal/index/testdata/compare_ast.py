"""Compares the Python definitions and imports of a stored index with the ast module of CPython.

    python3 compare_ast.py REPOSITORY INDEX_FILE

It reads the same Git blobs and never imports them. It prints counts and the first differences, and exits with 1 on a difference
other than a comment at the end of the last line of a definition.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from typing import Any


def definitions(body: list[ast.stmt], prefix: str) -> Iterator[tuple[str, Any]]:
    for s in body:
        if isinstance(s, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            yield prefix + s.name, s
            if isinstance(s, ast.ClassDef):
                yield from definitions(s.body, f"{prefix}{s.name}.")
        elif isinstance(s, ast.If | ast.Try | ast.TryStar | ast.With):
            for part in ("body", "orelse", "finalbody"):
                yield from definitions(getattr(s, part, []), prefix)
            for h in getattr(s, "handlers", []):
                yield from definitions(h.body, prefix)


def imports(tree: ast.Module) -> Iterator[tuple[str, str, str]]:
    for s in ast.walk(tree):
        if isinstance(s, ast.Import):
            yield from ((a.name, "*", a.asname or a.name) for a in s.names)
        elif isinstance(s, ast.ImportFrom) and s.module != "__future__":
            yield from (("." * s.level + (s.module or ""), a.name, a.asname or a.name) for a in s.names)


def main(repo: str, file: str) -> int:
    with open(file, "rb") as f:
        built = json.loads(f.read().split(b"\n", 1)[1])
    total, wrong, comments = Counter[str](), [], 0
    for path, entry in built["index"]["files"].items():
        if entry["language"] != "python":
            continue
        data = subprocess.run(["git", "-C", repo, "cat-file", "blob", entry["blob"]], capture_output=True, check=True).stdout
        tree, facts, starts = ast.parse(data), built["facts"][path], [0]
        for line in data.split(b"\n"):
            starts.append(starts[-1] + len(line) + 1)
        want = Counter[tuple[str, int, int]]()
        for name, s in definitions(tree.body, ""):
            first = min((d.lineno, d.col_offset - 1) for d in s.decorator_list) if s.decorator_list else (s.lineno, s.col_offset)
            want[name, starts[first[0] - 1] + first[1], starts[s.end_lineno - 1] + s.end_col_offset] += 1
        got = Counter((s["name"], s["span"]["start"], s["span"]["end"]) for s in facts["symbols"] if s["kind"] not in ("variable", "type"))
        for name, start, end in got - want:
            before = [w for w in want - got if w[:2] == (name, start) and data[w[2] : end].strip().startswith(b"#")]
            comments += len(before)
            wrong += [] if before else [("extra", path, name)]
            want.subtract({w: 1 for w in before})
        wrong += [("missing", path, w[0]) for w in want - got]
        names = Counter(imports(tree))
        static = [i for i in facts["imports"] if i["kind"] == "static"]
        found = Counter((i["specifier"], b["imported"], b["local"].split(".<locals>.")[-1]) for i in static for b in i["bindings"])
        wrong += [("import", path, n) for n in (names - found) + (found - names)]
        total.update(files=1, definitions=sum(got.values()), imported_names=sum(names.values()))
    print(json.dumps({**total, "differences": len(wrong), "ranges_with_a_comment_at_the_end": comments}))
    print(*wrong[:10], sep="\n")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
