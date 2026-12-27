"""Equal work for the Python evaluator and the old code: canonical digests, and checks of the shared contracts.

    python3 -m tests.benchmarks.legacy_workload [RUNS]

It needs Node and `npm ci` in the root of the checkout. Temporary, like `tests/legacy.py`: it goes at cutover (#110).
"""

import json
import sys

from dsi_eval.benchmarks.measure import Work, call_of, compare, measure
from dsi_eval.core.canonical import digest, loads, pretty, sha256
from dsi_eval.core.contracts import problems
from dsi_eval.core.errors import ROOT, DsiError
from tests import legacy

VECTORS = ROOT / "native/python/eval/tests/vectors/contract-samples.v1.json"
REPEATS = {"start": 0, "digest": 400, "contract": 400}

_OLD = """
let text='';for await(const c of process.stdin)text+=c;const w=JSON.parse(text);
const{digest,sha256}=await import(new URL('src/lib/canonical.mjs','file://'+process.cwd()+'/').href);
const{problems}=await import(new URL('src/contracts/index.mjs','file://'+process.cwd()+'/').href);
let last=[];for(let i=0;i<w.repeat;i++)last=w.items.map(([name,value])=>w.task==='digest'?digest(value):problems(name,value).join());
process.stdout.write(sha256(last.join('\\n')));
"""


def items():
    """Each contract sample as it is, and once without its first field, so that refusals are measured too."""
    samples = loads(VECTORS.read_bytes())
    broken = {name: {k: v for k, v in value.items() if k != min(value)} for name, value in samples.items()}
    return [[name, value] for group in (samples, broken) for name, value in group.items()]


def given(task):
    return json.dumps({"task": task, "repeat": REPEATS[task], "items": items()}, sort_keys=True).encode()


def new(data):
    work = loads(data)
    last = []
    for _ in range(work["repeat"]):
        last = [digest(value) if work["task"] == "digest" else ",".join(problems(name, value)) for name, value in work["items"]]
    return sha256("\n".join(last))


def works(task):
    # `python -m` calls this module __main__, and the new process needs its real name.
    from tests.benchmarks import legacy_workload as here

    data = given(task)
    old = Work(f"old {task}", ("node", "--no-warnings", "--input-type=module", "-e", _OLD), data, cwd=legacy.REPO)
    return old, call_of(here.new, data, label=f"new {task}")


def main(runs):
    if not legacy.available():
        raise DsiError("unavailable", "node_not_available")
    out = {}
    for task in REPEATS:
        old, fresh = (measure(work, runs=runs, timeout_s=120) for work in works(task))
        out[task] = {"old": old, "new": fresh, "new_divided_by_old": compare(old, fresh)}
    return out


if __name__ == "__main__":
    sys.stdout.write(pretty(main(int(sys.argv[1]) if len(sys.argv) > 1 else 20)))
