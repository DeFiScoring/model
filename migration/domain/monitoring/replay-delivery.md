# Shadow monitoring replay and inert notice ordering

[Monitoring timelines #26](https://github.com/DeFiScoring/model/issues/26) · [Provider attribution #50](https://github.com/DeFiScoring/model/issues/50) · [Availability evaluation #229](https://github.com/DeFiScoring/model/issues/229) · [Specialist handoff #429](https://github.com/DeFiScoring/model/pull/429)

Base `c0b411828a22ca60d443c95c467f772132ca28df`. The inputs are public synthetic tapes and the evaluator emits notices only to `InertSink`. The Rust detector, default policy and specialist handoff use their existing interfaces.

## Replay correction

An alert attempt can be unresolved when a correction for the same event arrives. Replaying only the old entry previously sent the alert after the correction. Reversed batches also sent corrections and alerts in input order. Two regression tests reproduce these behaviors on the base.

The evaluator replays each batch in `known_at` order and uses the latest attempted knowledge time for the same tenant, subject, rule and event in the retained outbox. Older entries retain their existing attempts and state. A lost acknowledgement remains unresolved even after a later correction. A new valid alert after correction has its own notice key and can proceed. Notice keys and sink payloads keep their existing formats. Outbox rows retain subject and knowledge time as in-memory bookkeeping. The evaluator scans the outbox once per call and sorts the incoming batch, avoiding the earlier per-entry suffix scan. The simulation requires the caller to retain the outbox between batches.

From `native/python/eval` with locked dependencies and the pinned legacy and website Git objects used by the evaluator CI job, run `python -m unittest discover -s tests/monitoring -v`. The port checks the old notice-key digest against the legacy oracle. The synthetic incident handoff is an independent integration check on PR #429’s pinned checkout.

## Native controls

The new utilization tape changes the ratio from 0.40 to 0.85 while holding the same pool's reserve balance fixed at 1,000 tokens. The positive case requires two independent upstream groups and exact utilization observation IDs, digests and units known by the verdict time. The quiet tape and the tape with two mirrors of one upstream must produce no legitimate movement. None of the three should produce a chain incident. The release suite also includes the existing reserve-balance, price, provider, late-correction, missing-evidence and verified-reorganization controls.

Run the full frozen release gate from the [monitoring guide](README.md), then run these examples from `native/rust` with locked Rust 1.97.0. Use the same offline network namespace as the release gate.

```bash
cargo build --release --locked --offline -p dsi-anomaly \
  --example availability_study --example availability_shadow --example anomaly_score --example anomaly_load
examples="${CARGO_TARGET_DIR:-target}/release/examples"
"$examples/availability_study" shadow > shadow-study.json
"$examples/availability_shadow" two_outages_and_recovery 70007 50 > ordered.json
"$examples/availability_shadow" two_outages_and_recovery 70007 50 restart-reverse > restarted.json
cmp ordered.json restarted.json
"$examples/anomaly_score" evaluation mad > score-mad.jsonl
"$examples/anomaly_score" evaluation simple > score-simple.jsonl
"$examples/anomaly_score" estimators > estimators.jsonl
"$examples/anomaly_load" bench --events 100000
"$examples/anomaly_load" bench --events 200000
```

The availability study reports detections, misses, false quiet ticks, alarm runs and delays by seeded tape family. A feed outage is an interval of missing provider evidence. In shadow mode, chain-removal reports remain requests for evidence until verified by chain replay. A late reading correction can retract a prior measurement-based explanation while preserving what was known at the earlier cutoff.

### Measured shadow results

The frozen input manifest digest is `9136d8f4ac6a525af8a76c5ba2d6ec81058889bf6b493a635acfd6349d9b26e2`. The complete 20-family study across seeds 81001–81005 reproduced SHA-256 `4506b7dfd9aaeba0272457a116c95c77b6f68a260a1f8a29af0a1fcf57578b9d`. The two-outage replay produced identical output after checkpoint restore and reverse delivery, SHA-256 `d3749a47f06440987bb62fa293b2dedaf1981795c9775b7e663c980041080d40`.

| Availability family | Labelled feed intervals | Classifier misses / false quiet ticks / median delay | Shadow misses / false quiet ticks / median delay |
|---|---:|---|---|
| `all_feeds_dark` | 30 | 0 / 0 / 4 | 0 / 0 / 3 |
| `asynchronous_outage` | 10 | 0 / 0 / 7 | 0 / 0 / 5 |
| `burst_gaps_quiet` | 0 | 0 / 0 / — | 0 / 2 / — |
| `chain_stands_feeds_dark` | 30 | 30 / 0 / — | 0 / 0 / 3 |
| `corrections_while_silent` | 10 | 0 / 0 / 3 | 0 / 0 / 3 |
| `two_outages_and_recovery` | 20 | 0 / 0 / 4 | 0 / 0 / 3 |
| All 20 families | 190 | 30 / 0 / 4 | 0 / 2 / 3 |

Delays are one-minute ticks. Both arms covered 66,418 quiet feed ticks. Excluding `chain_stands_feeds_dark`, both arms detect 160 of 160 intervals. The shadow arm requested evidence on all ten unconfirmed removal tapes and confirmed zero chain incidents from those reports. Five independent report groups also remained pending verified replay. The matched false-alarm gate remains open.

On the 170-tape frozen classifier evaluation, the default median absolute deviation (MAD) classifier found 210 of 230 incidents, with 217 of 225 correct alarm runs, zero false quiet ticks out of 24,169 and a median delay of two ticks. The fixed threshold found 42 of 230 with 42 of 136 correct alarm runs, 55 false quiet ticks and a one-tick median among its detected cases. MAD abstained on 384 of 3,731 incident ticks. Its 20 misses were `every_feed_dark` and `reorg_one_report`. Canonical report digests were `9c0d7ad5024b06c9cc527536f5765eeb0aff302f276cbb389d58e0d0701da533` and `9e5b7f58f450da4e7dca8bf2865fd7d6644b6ce6b9decf90b02f284e00dc888c`, respectively.

The new utilization control first detected the independent increase 60,000 ms after the scheduled onset. The quiet and single-upstream tapes yielded zero legitimate changes. The installed Rust shadow example passed 23 Python specialist uncertainty and integration tests. A separate offline run of [PR #429 at its pinned head](https://github.com/DeFiScoring/model/tree/1696879b2cb0df4a1f437277c9e69f83852500dd), with pinned authority, domain-tool and anomaly binaries, passed all 54 handoff and scenario tests.

## Inert outbox benchmark

Run this script from `native/python/eval` once on the pinned base and once on the change. It replays the same four synthetic alert/correction ledger entries across 200 and 400 independent event IDs. Each sample starts with a fresh sink, then replays the same batch with the existing outbox. The digest covers the sink observations in delivery order.

```python
import json
from statistics import median
from time import process_time

from dsi_eval.core.canonical import digest
from dsi_eval.monitoring.delivery import InertSink, deliver
from tests.monitoring.test_timeline import Delivery, RULE

for count in (200, 400):
    entries = [
        entry | {"event": f"{entry['event']}/{index}"}
        for entry in Delivery.FLIP
        for index in range(count)
    ]
    samples = []
    for _ in range(3):
        sink = InertSink()
        started = process_time()
        box = deliver(RULE, entries, sink)
        deliver(RULE, entries, sink, outbox=box)
        samples.append(process_time() - started)
        assert sink.attempts == len(entries) == len(sink.received())
    print(json.dumps({
        "entries": len(entries),
        "attempts": sink.attempts,
        "sha256": digest(sink.received()),
        "median_cpu_seconds": round(median(samples), 3),
    }))
```

The pinned Python 3.12.14 run on an AMD EPYC 9V74 cloud CPU gave the following three-sample median CPU times. Both revisions had the same notice bytes in delivery order and zero duplicate attempts in this already chronological workload. The partial retry regression separately exercises the case whose behavior changed.

| Entries per batch | Actual attempts across two passes | Base CPU seconds | Candidate CPU seconds | Ordered notice digest |
|---|---:|---:|---:|---|
| 800 | 800 | 0.307 | 0.132 | `8f3e5e3cc147a3bd473e6967f5a77283c1a0aec3d86eaf12a80703617f404d0b` |
| 1,600 | 1,600 | 0.829 | 0.332 | `66dc788a26a7a037b46bff882d23c6d4b14e4ae01b7f634ea1450c972d7ae1d8` |

## Scope and rollback

Revert the evaluator change to restore the prior in-memory simulation behavior. No stored production state is migrated. The website is a read-only reference. A pinned Git comparison found drift in `worker/lib/alert-pipeline.js` between `d740b7258cf955ba16dcd1bbd9726634cf62a8a4` and `cd821fb9096277e89e23ac33828ae7b0aafe2206`. Interoperability with that changed product path remains unverified.

The deterministic and statistical methods are evaluated on known synthetic generators. Live provider history, an independently adjudicated real incident corpus and authorization for real model evaluation were unavailable. The measurements neither establish matched false-alarm performance on real data nor qualify an alerting or ML model.
