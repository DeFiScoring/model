# Independent evaluation of the specialist portfolio

For [#220](https://github.com/DeFiScoring/model/issues/220). It decides Go, Defer or Stop for each candidate and each capability. It never qualifies anything: `qualified` is false in every result, and the criteria in `capabilities.v1.json` stay `proposed` until the owner accepts them.

| Verdict | When |
|---|---|
| `stop` | Something was measured, and it speaks against the candidate: a forbidden event, a missed limit, or no useful gain over a simpler arm |
| `defer` | Something is missing: a run, a fresh case, a right, a scan, an accepted criterion, a second evaluator |
| `go` | Nothing speaks against it and nothing is missing. A person may now be asked. It is not an approval |

## Parts

| File | Does |
|---|---|
| `capabilities.py`, `capabilities.v1.json` | The gates of eight capabilities. A weaker gate than the floor in code is refused |
| `case-sets.v1.json`, `freshness.py` | The kept public sets with their digests, and seeds that nobody can choose after seeing the candidate |
| `plan.py` | The plan that is sealed before a run: exact identities, rights, one budget for all arms, separate parties |
| `observe.py` | Scores one answer: exact values, sources, receipts, dates, forbidden claims, abstention. Unknown is never zero |
| `evaluate.py`, `verdict.py` | Gates per arm, paired comparisons with intervals and Holm's correction, and the verdict |
| `retrieval_cases.py` | Fresh questions for a retriever, more than half of them without an answer |
| `engine.py` | Checks an exact calculation engine with fresh cases, and alters answers to prove that the check can fail |
| `receipt.py` | The aggregate receipt that may leave the evaluator, in the form that the model registry reads. No case names. `tests/portfolio/fixtures/` has an invented one |
| `temporal.py`, `forecast.py`, `shift.py` | Leaks through time, walk-forward folds, calibration, cost of errors, drift |
| `resources.py` | Latency, throughput, memory and swap against limits, at two loads or more |

```bash
python3 -m dsi_eval.portfolio check
```

```bash
python3 -m dsi_eval.portfolio matrix
```

`engine`, `retrieval`, `commit`, `seed` and `judge` are explained by `--help`. Exit codes: 0 go or agrees, 1 stop or differs, 3 refused, 5 defer, 6 unavailable.

## Measured on 2026-12-27

Every seed was drawn at random after the code under test was written. The seeds are public now, so they are spent. They only serve to repeat this.

Seeds: `9215cd287a771d2d`, `0f360d38ec5c2395`, `1b1b2a16e393d440`, `7839597c80310eec`.

**Rust calculations** (`crates/dsi-risk/examples/oracle_answers.rs`, 9,000 cases for each seed): `incomplete`, so `defer`.

| Cases | Agree exactly | Differ | No engine | Altered answers caught |
|---|---|---|---|---|
| 36,000 | 26,400 | 0 | 9,600 | 1,200 of 1,200 |

Four families have no engine: `aave.seizure`, `measure.leverage`, `measure.liquidation_price` and `stress.cascade`. In 44 of the cases that agree, the cascade does not settle. The reference then gives no shortfall, and the range of the engine is **not judged**.

**Retriever** (`create_retriever` with its default settings, 165 questions for each seed):

| Question | Right | Wrong or without basis | Needless refusal |
|---|---|---|---|
| Asked directly | 56 of 60 | 0 | 4 |
| Asked in other words | 40 of 60 | 0 | 20 |
| Another version beside it | 58 of 60 | 0 | 2 |
| Another deployment beside it | 59 of 60 | 0 | 1 |
| Two parts, both answered | 56 of 60 | 4 | 0 |
| **The words are there, the answer is not** | 24 of 60 | **36** | |
| Only another protocol has the answer | 37 of 60 | 23 | |
| Only the old version has the answer | 29 of 60 | 31 | |
| Only another deployment has the answer | 34 of 60 | 26 | |
| The answer is from a later date | 37 of 60 | 23 | |
| Two parts, one without an answer | 20 of 60 | 38 | 2 |

It refuses 181 of 360 questions that it should refuse or mark as partly open (50%). The proposed target is 90%. In a sample of an earlier run, every passage it gave as support named the right protocol but was about something else. So "supported" from the retriever means "about the same subject", not "contains the answer". A caller must check the answer itself.

The four sets share their templates, so they are not 360 independent questions. The templates come from one author who had read the retriever's README. The numbers show a weakness. They are no estimate for real questions.

## Not measured

- No model has run. No model is approved, so every capability that needs one is `unrun`.
- No fresh private cases exist, and nobody has accepted the criteria or acts as second evaluator.
- Observations come from the caller. This package checks their form and cannot know whether a run was real.
