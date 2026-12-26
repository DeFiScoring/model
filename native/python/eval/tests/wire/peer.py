"""A native process that misbehaves in one named way. Only for tests."""

import json
import sys
import time

MODE = sys.argv[1]
for text in sys.stdin:
    m = json.loads(text)
    if m["schema"].startswith("dsi.process-cancel"):
        if MODE == "slow_but_polite":
            print(json.dumps({"schema": "dsi.process-answer.v0", **last, "error": {"kind": "abstained", "code": "cancelled"}}), flush=True)  # noqa: F821
        continue
    out = {"echo": m["input"]}
    last = {k: m[k] for k in ("id", "input_digest")}
    a = {"schema": "dsi.process-answer.v0", **last, "result": out}
    match MODE:
        case "silent" | "slow_but_polite":
            if m["method"] == "slow":
                continue
        case "exits":
            sys.exit(3)
        case "version":
            a["schema"] = "dsi.process-answer.v1"
        case "extra_field":
            a["note"] = "SECRET"
        case "other_id":
            a["id"] = "request.999"
        case "other_input":
            a["input_digest"] = "0" * 64
        case "bad_error":
            a = {"schema": a["schema"], **last, "error": {"kind": "ok", "code": "SECRET"}}
        case "text":
            print("SECRET hello", flush=True)
            continue
        case "endless":
            while True:
                sys.stdout.write("x" * 65536)
        case "twice":
            print(json.dumps(a), flush=True)
        case "stderr":
            print("SECRET", file=sys.stderr, flush=True)
        case "sleeps":
            time.sleep(60)
    print(json.dumps(a), flush=True)
