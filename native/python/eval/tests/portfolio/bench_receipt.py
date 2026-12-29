"""Time issuance from a prepared aggregate, excluding evaluation and raw run parsing."""

import json
import statistics
import time

from dsi_eval.portfolio.evaluate import evaluate
from dsi_eval.portfolio.receipt import receipts
from dsi_eval.portfolio.verdict import judge

from . import support
from .test_receipt_lineage import experiment


def main():
    plan, register, runs, scan, development, _ = experiment("a")
    report = evaluate(plan, runs, register)
    verdict = judge(plan, runs, register, ledger=support.sealed_ledger(plan), now=support.NOW, scan=scan, development_digest=development)
    del runs
    results = []
    for count in (1, 100, 1000):
        requests = ["one"] * count
        samples = []
        for _ in range(7):
            start = time.perf_counter()
            assert len(receipts(plan, report, verdict, requests, register=register, scan=scan)) == count
            samples.append(1000 * (time.perf_counter() - start))
        results.append({"rows": count, "median_ms": round(statistics.median(samples), 3), "max_ms": round(max(samples), 3)})
    print(json.dumps(results))


if __name__ == "__main__":
    main()
