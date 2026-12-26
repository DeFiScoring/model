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

`thresholds/` checks models 2026.11 and 2026.12 at website commit `7c638794` against a second reference in whole cents. All portfolios are synthetic and aim at the limits, so no count is a rate for real portfolios.

```bash
node src/validation/thresholds/product.mjs /path/to/website
```

- **Pillar bands, both versions.** A share exactly on a limit can land in the wrong band. For portfolios up to $100,000 with 500,000 exact ties per limit: 17,815 wrong at 40%, 94,947 at 60%, 17,815 at 80% and 218,614 at 95%. One cent beside a limit, none is wrong.
- **Penalty, 2026.11.** It starts at 80.05%, not at 80%. At exactly 80.05%, 911 of 1,050 cases differ from rounding half up, by up to 50 points. The methodology does not say which rounding rule applies.
- **Penalty, 2026.12.** The exact tie is fixed. One cent above 80% can still escape the penalty in portfolios of $1bn or more (3 of 4 sizes tested, 50 points).
- **Base score and coverage.** 98,208 base scores and 32 coverage cases agree. The product computes the base score inside a larger function, so that check repeats its expression.

The website's owner decides whether and how to define the tie. Nothing is changed here.

## Limits

- Digests detect a change. They do not show who made a report, so a person can still forge a whole report set.
- `replay()` checks the source text against its pin. It cannot prove that the function it was given came from that text.
- `packet.mjs` lists withheld entities, gaps and overrides as disclosures. Only a replay that rated nobody blocks the packet.
- A packet shows the walk-forward results, good or bad. A candidate that is worse than its baseline is listed but does not block: the policy owner has to set that rule.
- A skipped adjustment is listed in `unchecked`. It does not lower the coverage number, which counts pillars only.
- The reference and the comparison were written by one session from the same source, so a shared misreading is possible.
- Only the first file of the served model is digest-checked. Its imports are read from the same checkout, so use a clean checkout of the pinned commit.
- Walk-forward tests use invented labels. There is no outcome data, and no claim about predicting real events.
- The validation policy (website issue 527) is not set, so a packet can say `ready_for_independent_validator` and nothing more.
