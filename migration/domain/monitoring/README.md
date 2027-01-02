# Assurance and anomalies: port record

Issue: #113. Epic: #107. Legacy revision: `6e18a8c988e2a4f3e82999c4239e382057e52034`. The domain code did not change between that revision and `main` at `315d506`.

The JavaScript files stay in place until people approve the removal gate. This page maps each one and records every known difference.

An assurance answer says whether dated evidence still covers the code in force. It never says that a protocol is safe. An anomaly says that observations disagree, that a source failed or that a chain changed. It is no price forecast and no score.

## Vectors

| File | What it holds | Where the answers come from |
|---|---|---|
| `vectors/assurance.v1.jsonl` | Register jobs and their answers. `legacy` is the old answer where this port differs on purpose | The legacy code |
| `vectors/completeness.v1.jsonl` | 27 named situations and their projection (#230) | This port, `examples/completeness_vectors.rs`. The statement of each was written by hand in `tests/completeness.rs` |
| `vectors/outputs.v1.json` | Digests of 862 whole outputs, of 16 reports and of the finality study | The legacy code |
| `vectors/sets/*.v1.json` | Manifests of the four frozen evaluation sets | The legacy files, unchanged |
| `vectors/alerts.v1.jsonl` | Alert rules and readings of three scenarios. Observations of four more, with the one that was the newest at eight moments | This port, `examples/alert_readings.rs`. The legacy code gives the same |
| `family-scores.v1.json` | Recall, precision, false alarms, abstentions and delays of each of the 171 families | This port. The digest of each whole report equals the legacy one |

All data is synthetic, and the answers of the evaluation sets are public. A result here is not a blind test. No setting was changed for the port.

## Source files

| Legacy file in `src/domain/` | Rust |
|---|---|
| `assurance/checklist.mjs`, `evaluate.mjs`, `records.mjs` | `dsi-assurance`, a module of the same name each |
| none | `dsi-assurance` `completeness`: how far a sentence about a claim may go (#230) |
| none | `dsi-assurance` `adapter`: reads the dossier views of the Python port of #117 |
| none | `dsi-anomaly` `availability`: whether a source is there at all (#229). Nothing reads it yet. See [availability.md](availability.md) |
| `anomalies/adapters.mjs`, `bench.mjs`, `calibrate.mjs`, `classify.mjs`, `command.mjs`, `config.mjs`, `engine.mjs`, `evaluate.mjs`, `observation.mjs`, `robust.mjs`, `state.mjs`, `synthetic.mjs` | `dsi-anomaly`, a module of the same name each |

`dsi-anomaly` is also a program, with the arguments of `dsi anomalies`: `families`, `run`, `replay` and `bench`. It needs no word before them and no input. The library reads nothing by itself. The program lends it one file, a clock and the two outputs. For `run outlier_feed --seed dev-1` its output is the same as that of the old command, byte for byte.

## Test files

| Legacy file in `test/domain/` | Rust |
|---|---|
| `assurance/assurance.test.mjs` | `dsi-assurance/tests/applies.rs`, `register.rs` |
| `anomalies/adapters.test.mjs`, `integration/neighbours.test.mjs` | `dsi-anomaly/tests/neighbours.rs` |
| `anomalies/boundaries.test.mjs`, `classify.test.mjs`, `command.test.mjs`, `engine.test.mjs`, `guards.test.mjs`, `observation.test.mjs`, `order.test.mjs`, `review.test.mjs`, `waits.test.mjs` | `dsi-anomaly/tests/`, a file of the same name each |
| `anomalies/finality.test.mjs`, `finality/*.mjs` | `dsi-anomaly/tests/classify.rs`, `tests/common/finality.rs`, `examples/finality_study.rs` |
| `anomalies/leakage.test.mjs`, `estimators.mjs`, `score.mjs`, `evaluation/*` | `dsi-anomaly/tests/evaluation.rs`, `tests/sets/`, `examples/anomaly_score.rs` |
| `anomalies/receipt.mjs`, `receipts/*` | Not translated. They are records of the old code. This page takes their place |
| `anomalies/mutation/mutate.mjs` | Replaced by `cargo-mutants` |
| none | `dsi-anomaly/tests/random.rs`: random damage and restarts, with an account of every record |

**`anomalies/integration/neighbours.test.mjs` is in two languages.** Three of its eight tests are in `tests/neighbours.rs`. The other five also need the alert timeline, the delivery and the reads at a past time in `src/validation/`, which #125 has ported to Python. They are in `native/python/eval/tests/monitoring/test_alert_vectors.py` of that issue. `vectors/alerts.v1.jsonl` holds what they take from the classifier, and `tests/alert_vectors.rs` fails when it changes. The old JavaScript gives the same readings, observations and reads for all seven lines. The ledger accepts the claim only where the branch of #125 is merged too.

## Differences from the legacy code

### Assurance

| Input | Legacy | Rust |
|---|---|---|
| Two revisions of one record, learned at the same moment, the higher one first | Refused | Accepted in any order |
| News that became known after the question | The check for late news could see it, and the answer changed from `applies` to `review_required` | Only what was known at that moment counts. The old behaviour was a leak from the future |
| A beacon and a dependency that swap their roles | Compared as one set, so nothing changed | Compared apart, so the swap is found |
| A part of the scope that is missing | A code for each part | `scope_incomplete`, and the detail names the part |
| Unknown fields in a finding or an assumption, a finding without an ID, an empty name | Accepted | Refused |
| An unknown kind of evidence in the gap report | Ignored | Refused (`unknown_evidence`) |
| `chain_id` in a deployment record | Refused as an unknown field | Accepted when it has the form `eip155:1` (`bad_chain` otherwise). It is optional, and a record without it keeps its digest (#230) |
| A chain of 6,400 reviewers | About 1 s | Linear in its length |

### Anomalies

| Input | Legacy | Rust |
|---|---|---|
| An integer setting above 2^30 | Accepted | Refused |
| A tape whose calibration ends at another moment than its start | Accepted | Refused (`bad_tape`) |
| A record that is malformed | Could reach the calibration | Cannot be written. The library takes checked records only |
| The text of a snapshot | 8.0 MB in the load test | 9.8 MB for the same state |

## Completeness of an assurance answer (#230)

`applies` means that nothing recorded speaks against a claim. It is also the answer when nobody recorded the source or the compiler of the deployed code. When the comparison ends early, for example because the code is unknown, `not_compared` is even empty. So neither `applies`, `may_show_as_verified` nor an empty `not_compared` allows a full sentence.

`dsi_assurance::completeness::project` gives that sentence its limit. Its answer has the schema `dsi.assurance-completeness.v1`. It holds the state, the reasons, the raw `not_compared` and the digest of the unchanged answer, one row for each compared part, everything that is missing, and the citations. The chain is part of the question. The first statement that fits is given:

| `statement` | When | What a reader may say |
|---|---|---|
| `unavailable` | The register does not hold the claim | Nothing |
| `withheld` | The claim is not in force, withdrawn, invalidated or disputed, a used record cites a withdrawn source, or a recorded part differs | Only why |
| `unverified` | The contract, its code, or the scope or period of the report is not recorded | That it is not verified, and what is missing |
| `review_required` | An open finding, a rollback, an own review, an incident or another reason for a person | The reasons |
| `incomplete` | Nothing speaks against it, and something in `missing` was not compared | The claim together with every missing part |
| `complete_within_scope` | Every part was compared and is equal | The claim for its scope and period, with `limitation` |

No statement says that a protocol is safe. Parts that can be missing: `chain_id`, `component`, `code_hash`, `source_revision`, the four `compiler.` settings, `valid_until`, `independence` (a proof does not say who made it) and `dependencies` (a subject without a record, so nobody can follow what lies behind it).

**Older readers.** `evaluate` and its answer did not change: the 47 recorded jobs and both load digests are the same. A reader of the old answer has to treat `applies` as `incomplete`, whatever `not_compared` says, because that answer has no row for the chain, the dependencies, the independence or a withdrawn source. A reader that does not know the schema of the projection has to refuse it. An older version of this crate refuses a record with `chain_id`.

**Withdrawn sources.** The caller names each withdrawn source and the moment it became known. A withdrawal counts from that moment, for every record that was used: the claim, the contract, everything it relies on, and the changes and incidents about them. Another source in the same record does not help, because a record does not say which fact came from which source. A reason stays a reason when its own source is withdrawn.

| Check | Result on 2026-12-27 |
|---|---|
| Truth table: 25,920 combinations of chain, component, code, source, compiler, finding, kind of review, period and dependency against a rule written apart from the code | All equal. One combination is `complete_within_scope` |
| Every contract of the recorded dossier views | `unverified`, with the missing parts |
| `assurance_load graph`: one claim with 1,000, 2,000 and 4,000 dependencies, p50 of 200 calls on 4 cores | Answer 0.41, 1.03 and 2.15 ms. Projection 0.81, 1.97 and 4.57 ms |

Run it in `native/rust`:

```bash
cargo test --locked -p dsi-assurance
```

Roll back by removing the module, its tests and vectors, and the optional field `chain_id`. `assurance.claim` version 2 of the domain tools (#214) returns the projection, and the specialist profiles (#216) read it there, so roll those back first.

## Checks

| Check | Result on 2026-12-26 and 27 |
|---|---|
| 69,000 random assurance registers against the legacy code | No difference except those above |
| 862 whole outputs of the classifier on development, evaluation, confirmation, third and fourth set | Every digest is the same |
| 16 score reports: five sets with the port and the simple rule, the third set with four other methods, and the comparison of estimators | Every digest is the same |
| Finality study: 7 rhythms, 8 kinds and 6 seeds, 336 tapes | The same JSON. Digest `1f2c32606132076dc615870255342b0adb058dc1aa097bfc8bbeeba39a071247` |

A release build checks all 862 outputs across 171 case families and all 16 reports. A debug build, as in the main Rust job, takes the first seed of each set family, prints how many it checked, and validates the supplemental report manifest. Run the whole check in `native/rust`:

```bash
cargo test --release --locked --offline -p dsi-anomaly --no-run
started=$SECONDS
cargo test --release --locked --offline -p dsi-anomaly --no-fail-fast -- --show-output > anomaly.log 2>&1
seconds=$((SECONDS - started))
```

The workflow `native-anomaly.yml` does this for each pull request and each push to `main` that changes this crate, the two crates below it, or the vectors, and every Monday. On 27 December 2026 a run took about 60 seconds after a build of about 60 to 100 seconds, on 4 processors. It is not a required check: nobody has changed the branch protections.

A debug run is green too, so read the log with the evaluator, in `native/python/eval`. Exit 1 means that a set, family, output, report or test is missing or differs, or that it was a debug build. The summary is JSON.

```bash
python3 -m dsi_eval.benchmarks.anomaly_run ../../rust/anomaly.log --revision "$(git rev-parse HEAD)" --toolchain "$(rustc --version)" --seconds "$seconds"
```

The release test also reproduces the four additional methods on the third set, the estimator comparison and the finality study. The finality test and its example call the same report function. The log reader requires one passing supplemental test and all six supplemental markers with their frozen digests. Missing entries remain `unrun` and make the result fail. The existing offline Anomaly benchmark workflow runs these tests without a workflow change.

The summary requires the recorded release package targets, including the unit, integration and documentation suites. Every announced target needs its own result, and every integration target needs at least one passing test. It counts frozen set output within `tests/evaluation.rs` and supplemental report output within `tests/supplemental_reports.rs`. An empty target or a copied report in another program fails the summary.

The [shadow replay and notice regression](replay-delivery.md) documents the utilization evidence control, the chronological inert-outbox replay and commands to reproduce the detector comparison.

### Scores

Incidents found, correct among reported, ticks of false alarm in quiet time, median and longest delay in ticks of one minute, and ticks of an incident on which the classifier abstained.

| Set and method | Recall | Precision | False alarms | Delay | Abstained |
|---|---|---|---|---|---|
| dev, port | 300/300 | 296/310 | 21/28146 | 2, 18 | 1589/7256 |
| dev, simple rule | 31/300 | 29/179 | 722/28146 | 1, 21 | 0/7256 |
| evaluation, port | 210/230 | 217/225 | 0/24169 | 2, 17 | 384/3731 |
| evaluation, simple rule | 42/230 | 42/136 | 55/24169 | 1, 13 | 0/3731 |
| confirmation, port | 176/176 | 144/152 | 0/14759 | 1, 10 | 1055/3385 |
| confirmation, simple rule | 44/176 | 36/145 | 417/14759 | 1, 3 | 0/3385 |
| third, port | 216/216 | 182/194 | 0/20838 | 2, 12 | 777/3979 |
| third, simple rule | 25/216 | 28/316 | 1118/20838 | 1, 1 | 0/3979 |
| fourth, port | 136/136 | 121/141 | 20/23906 | 2, 21 | 180/3180 |
| fourth, simple rule | 38/136 | 32/261 | 2009/23906 | 1, 27 | 0/3180 |

The port misses two families of the evaluation set as an incident, `every_feed_dark` and `reorg_one_report`, 20 incidents together. It is weakest where a source has random gaps: 4 of 13 reports in `random_gaps_then_outage` and none of 9 in `quiet_random_gaps` were right. The old code has the same weakness.

### Cost

4 cores, release build, one thread, on 2026-12-27. The digest of all answers is the same as with the legacy code at both sizes.

| `assurance_load` | 1,000 claims, 12,000 records | 2,000 claims, 24,000 records | Legacy, 1,000 and 2,000 |
|---|---|---|---|
| Records added per second, p50 and p95 | 147,894 (6.1, 10.8 µs) | 146,878 (6.2, 10.9 µs) | 80,455 (9.4, 19.3 µs) and 84,763 (8.9, 16.6 µs) |
| Records refused per second | 3,212,493 | 3,115,846 | not measured |
| Claims evaluated per second, p50 and p95 | 10,018 (91, 193 µs) | 8,349 (111, 232 µs) | 2,022 (422, 974 µs) and 1,912 (432, 1,099 µs) |
| Peak memory | 72 MB | 139 MB | 127 and 142 MB |

A register keeps every revision, so its memory grows with the records.

| `anomaly_load bench` | 100,000 events | 200,000 events | 100,000 events, 10 restarts | Legacy, 100,000 |
|---|---|---|---|---|
| Records per second | 29,166 | 28,994 | 27,665 | 13,067 |
| p50, p95 and longest | 8.2 µs, 10.9 µs, 3.4 ms | 8.2 µs, 10.6 µs, 3.0 ms | 8.6 µs, 10.9 µs, 3.2 ms | not measured |
| Peak memory | 26 MB | 26 MB | 129 MB | 217 MB |
| Slots and waiting records held at most | 10,240 and 257 | 10,240 and 258 | 10,240 and 257 | 10,240 and 257 |

The history is bounded, so memory does not grow with the tape. A restart writes the state (9.8 MB) and reads it back, and the digest of all verdicts stays the same: `5254a374ef9f351c25b46555b6f8ebeed474d786de3719675359b9f28ca89909`. A caller cancels by not sending the next record. The last snapshot is then the point to continue from.

### Mutation

`cargo-mutants` 27.1.0 changed `dsi-assurance` in 275 places: 227 were caught, 39 did not compile, 1 ran out of time and 8 were not caught. New tests cover the 8. The 38 changes of those functions were then tried again, and all were caught.

For #230 it changed `completeness.rs` in 30 places (21 caught, 9 did not compile) and `is_chain` in `records.rs` in 6 places (6 caught).

In `dsi-anomaly` it changed 1,673 places: 1,498 were caught, 153 did not compile, 3 never ended and 19 were not caught. The run was made in parts while tests were added, and a change that was caught once was not tried again. `synthetic.rs` and `bench.rs` are left out, because they only make tapes and measure.

No test can catch the 19, as far as the author can tell from the code:

| Place | Why nothing changes |
|---|---|
| `calibrate.rs` 208 and 348 | Another condition already decides these cases |
| `classify.rs` 294 and 296, `command.rs` 84 | The next arm gives the same answer |
| `classify.rs` 666 | A report is also compared with itself, and it is never independent of itself |
| `classify.rs` 841 | One step down is as far as one step up |
| `classify.rs` 1100 and 1103 | The moment is one millisecond before or after 1970, and no reading is near it |
| `classify.rs` 1245, `observation.rs` 601 | Equal values were handled before |
| `evaluate.rs` 229 | The tick at the end belongs to the incident, so it was counted before |
| `observation.rs` 336 | The part before the separator was already checked |
| `robust.rs` 126, two changes | Only a value above the limit gets there, never one below zero |
| `robust.rs` 152, two changes | The place is always inside the list |
| `state.rs` 39 and 40 | Every list grows by one at a time |

## Limits

- Assurance evidence without a source revision or a compiler can still give `applies`. Read the projection before you write a sentence.
- A compiler without an optimizer setting, such as Vyper, never gets beyond `unverified`, because the settings count as incomplete.
- The adapter for dossier views does not copy the network of an entity into `chain_id`.
- A dossier has no hash of the code, so a claim about a contract that is only in a dossier stays `unverified` until a person adds a reviewed record.
- The classifier was calibrated on synthetic development cases only. No live provider was read.
- Correction accuracy on the fourth set is 41 of 83, as before.
