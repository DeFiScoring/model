# Risk-model validation (#25)

Replays a frozen model version on the information available at a past time and compares it with an independent calculation. Nothing here changes a score, writes to a model registry or can promote a model. No real model has been validated with it.

| File | Purpose |
|---|---|
| `kernel/` | Exact rational arithmetic, seeded randomness, digests, intervals |
| `point-in-time.mjs` | Inputs as they were known at a cutoff. Gaps are named, never filled. |
| `replay.mjs` | Pinned manifest, frozen replay, counterexamples and overrides |
| `compare.mjs` | Exact equality for scores, grades and money; declared tolerances for the rest |
| `table-model.mjs` | A deterministic model written as data |
| `robustness.mjs` | Boundaries, one-unit sensitivity, mutation tests, stability between versions |
| `walk-forward.mjs` | Time-ordered evaluation with a label embargo and baselines |
| `packet.mjs` | Governance packet, provenance check and unsupported conclusions |
| `thresholds/` | Second exact reference for concentration limits, and its comparison with the website |
| `wallet-credit-reference.mjs`, `upstream.mjs` | Independent check of the served wallet model |

## Interface for domain models (#22 to #24)

`replay()` takes two functions with the same signature, written independently:

```js
run(model, { inputs, gaps }) // -> { model: id, state, score, grade, coverage, ... }
reference(model, { inputs, gaps })
```

`inputs` are exact decimal strings. A field that could not be used is absent and named in `gaps`. The manifest pins the source text of `run`, the parameters, the observations and the cohort. Every manifest compares `score`, `grade` and `state` exactly. A model must withhold or use its documented neutral value; it must not invent one.

## Finding: the served wallet model at exact share thresholds

`upstream.mjs` runs the authoritative `computeWalletScore` from a local website checkout, after it checks the file's digest, and compares it with an exact calculation. All inputs are synthetic.

```bash
node src/validation/upstream.mjs /path/to/website 20000
```

At website commit `a76ae67c`, model 2026.11, 20,000 synthetic wallets (seed `wallet-credit-upstream`):

- 19,927 agree in every pillar, adjustment, coverage, score and grade, including unpriced tokens, missing history and withheld scores.
- 73 differ. In each one, the largest position is **exactly** 40, 60, 80, 80.05 or 95% of the portfolio. The model divides binary floating-point numbers before it compares, so the same exact share can fall on either side of the threshold.
- The largest difference is 50 points, and 33 of the 73 change the grade.

The sample aims at thresholds on purpose, so these counts are not a rate for real wallets. Nothing is changed here. The website's owner decides whether an exact tie should be defined.

## Finding: portfolio concentration at exact thresholds

`thresholds/` checks models 2026.11 (served) and 2026.12 (candidate) at website commit `fe8ebacd` against a second reference in whole cents. All portfolios are synthetic and aim at the limits, so no count is a rate for real portfolios.

```bash
node src/validation/thresholds/product.mjs /path/to/website
```

- **Pillar bands, both versions.** A share exactly on a limit can land in the wrong band. For portfolios up to $100,000 with 500,000 exact ties per limit: 17,815 wrong at 40%, 94,947 at 60%, 17,815 at 80% and 218,614 at 95%. One cent beside a limit, none is wrong.
- **Penalty, 2026.11.** It starts at 80.05%, not at 80%. At exactly 80.05%, 911 of 1,050 cases differ from rounding half up, by up to 50 points. The methodology does not say which rounding rule applies.
- **Penalty, 2026.12.** The exact tie is fixed. One cent above 80% can still escape the penalty in portfolios of $1bn or more (3 of 4 sizes tested, 50 points).
- **Smallest examples of a wrong band on an exact tie.** $0.56 of $1.40 (40%), $4.92 of $8.20 (60%), $1.12 of $1.40 (80%) and $1.33 of $1.40 (95%).
- **Base score and coverage.** 98,208 base scores and 32 coverage cases agree. The product computes the base score inside a larger function, so that check repeats its expression.

`scenarios.mjs` adds small cases with an exact expectation where one exists:

| Case | 2026.11 | 2026.12 | Exact |
|---|---|---|---|
| $80.00 of $100 | 575 | 575 | the same |
| $80.01 of $100 | 561 | 511 | the same: the versions have different rules |
| $160.10 of $200 (80.05%) | **561** | 511 | 511 and 511, if 80.05% rounds up |
| One cent above 80% of $10bn | 603 | **603** | 603 and 553 |
| $100 without a list of positions | 495 | 495 | the same: missing data is scored as one position of 100% |
| $80.00, corrected to $80.10 three days later | 575, then 511 | 575, then 511 | the same: use the value known on the day |

**The served version changed without a new version number.** Between `7c638794` and `fe8ebacd`, a Morpho borrower whose health factor could not be read moved from 644 to 586 in this example, under both labels 2026.11 and 2026.12. The new behaviour is the more careful one. But two scores that both say "2026.11" are no longer comparable, and a replay has to pin the commit, not the label. This check exits with 1 when that happens:

```bash
node src/validation/thresholds/product.mjs /path/to/website --changed-since 7c638794f5a8fa9101e690931517721b9c13602c
```

The website's owner decides whether and how to define the tie, and when a change needs a new version. Nothing is changed here.

## What blocks a packet

A packet is `blocked` when it comes with other observations than the replay used, when a member, a value or a gap would have been different with only what was known on the date of the result, when an observed entity is neither rated nor explained by the cohort, when the walk-forward study used another cohort, or when `run` and `reference` differ in a value without a rule. It discloses `as_of`, `known_by`, every tolerance, the entities that were not eligible and the values that only one side gave. A validator has to read the tolerances: a wide one accepts a wide error. A tolerance as wide as its scale is refused.

## Website changes since the first review

Pull requests 1414, 1541, 1559 and 1570 are merged at `fe8ebacd`. 1541 changes the website's own walk-forward report, 1559 its rating stability report and 1570 database guards. Nothing here imports them. No merge of 1571 was found.

## Limits

- Digests detect a change. They do not show who made a report, so a person can still forge a whole report set.
- `replay()` checks the source text against its pin. It cannot prove that the function it was given came from that text.
- `packet.mjs` lists withheld entities, gaps and overrides as disclosures. Only a replay that rated nobody blocks the packet.
- A packet shows the walk-forward results, good or bad. A candidate that is worse than its baseline is listed but does not block: the policy owner has to set that rule.
- A skipped adjustment is listed in `unchecked`. It does not lower the coverage number, which counts pillars only.
- The reference and the comparison were written by one session from the same source, so a shared misreading is possible.
- Both comparisons run website code from the Git objects of one full commit, never from the working tree. They run it in place and copy nothing here. `dsi compat gate` covers import and adaptation; whether it should also cover such a run is a decision for the owner of #2. The process is no sandbox.
- `replay()` cannot tell a second calculation from a wrapper around the first one. The validator has to read both.
- An entity that is missing from the cohort, the observations and the study alike leaves no trace. Pin the cohort to a list from outside the study.
- Walk-forward tests use invented labels. There is no outcome data, and no claim about predicting real events.
- The validation policy (website issue 527) is not set, so a packet can say `ready_for_independent_validator` and nothing more.
