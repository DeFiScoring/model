"""Measure copied synthetic adaptation reviews at two fixed loads."""

import json
import resource
import statistics
import time

from .test_state import Rollback


def run():
    fixture = Rollback()
    fixture.setUp()
    try:
        fixture.assertIsNone(fixture.qualify(fixture.old, "baseline"))
        before = fixture.path.read_bytes()
        rows = []
        for count in (10, 20):
            elapsed = []
            for _ in range(5):
                start = time.perf_counter()
                for _ in range(count):
                    packet = fixture.package()
                    assert packet["status"] == "ready_for_signature" and packet["qualified"] is False
                elapsed.append((time.perf_counter() - start) * 1000)
            rows.append({"packets": count, "median_ms": round(statistics.median(elapsed), 3), "max_ms": round(max(elapsed), 3), "packet": packet["digest"]})
        assert fixture.path.read_bytes() == before
        return {"evidence": "synthetic_rehearsal", "loads": rows, "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
