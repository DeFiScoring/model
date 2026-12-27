"""Stands in for `dsi-anomaly replay FILE`. It decides nothing: the category comes from the test. It shows how the workflow asks,
and nothing about the calculation. The file `mode` beside the program says how it misbehaves."""

import json
import os
import sys
import time
from pathlib import Path

from dsi_intelligence.core.canonical import canonical, digest

mode = Path(sys.argv[1]).read_text()
assert sys.argv[2] == "replay" and len(sys.argv) == 4 and "HOME" not in os.environ
tape = json.loads(Path(sys.argv[3]).read_text())
if mode == "hang":
    Path(sys.argv[1]).with_name("pid").write_text(str(os.getpid()))
    time.sleep(600)
if mode == "refuse":
    sys.stderr.write("usage: bad_tape: secret marker\n")
    sys.exit(2)
if mode == "crash":
    sys.stderr.write("secret marker")
    sys.exit(101)
subject = "|".join(tape["records"][0][k] for k in ("network", "subject", "metric"))
if mode == "other_network":
    subject = "net.other|market.one|metric.level"
base = {"kind": "verdict", "subject": subject, "provisional": True, "last_valid": None, "direction": None}
events = [
    {**base, "at": tape["start"], "category": "none", "cause": None, "providers": [], "certainty": None},
    {**base, "at": tape["end"], "category": "provider_incident", "cause": "diverging", "providers": ["feed.c"], "certainty": "high"},
]
if mode == "later":
    events[1]["at"] = "2027-01-01T00:00:00Z"
if mode == "odd_fields":
    del events[1]["category"]
if mode == "corrected":
    after = {"category": "unknown", "cause": "conflicting_sources", "providers": []}
    events.append({"kind": "restatement", "subject": subject, "at": tape["end"], "after": after, "reason": None})
    events.append({"kind": "restatement", "subject": subject, "at": None, "after": None, "reason": "too_old"})
chain = digest(None)
for e in events:
    chain = digest([chain, digest(e)])
kinds = [e["kind"] for e in events]
lines = [canonical(e) for e in events]
if mode == "changed_line":
    lines[1] = lines[1].replace("feed.c", "feed.b")
if mode == "missing_line":
    lines.pop()
out = "" if mode == "empty" else "\n".join(lines) + ("" if mode == "cut" else "\n")
sys.stdout.write("not json\n" if mode == "garbage" else out)
sys.stderr.write(json.dumps({"digest": chain, "stats": {"verdicts": kinds.count("verdict"), "restatements": kinds.count("restatement")}}) + "\n")
