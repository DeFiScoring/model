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
| `wallet-credit-reference.mjs`, `upstream.mjs` | Independent check of the served wallet model |

## Interface for domain models (#22 to #24)

`replay()` takes two functions with the same signature, written independently:

```js
run(model, { inputs, gaps }) // -> { model: id, state, score, grade, coverage, ... }
reference(model, { inputs, gaps })
```

`inputs` are exact decimal strings. A field that could not be used is absent and named in `gaps`. A model must withhold or use its documented neutral value; it must not invent one.

## Finding: the served wallet model at exact share thresholds

`upstream.mjs` runs the authoritative `computeWalletScore` from a local website checkout, after it checks the file's digest, and compares it with an exact calculation. All inputs are synthetic.

```bash
node src/validation/upstream.mjs /path/to/website 20000
```

At website commit `a76ae67c`, model 2026.11, 20,000 synthetic wallets (seed `wallet-credit-upstream`):

- 19,947 agree in every pillar, adjustment, score and grade.
- 53 differ. In each one, the largest position is **exactly** 40, 60, 80, 80.05 or 95% of the portfolio. The model divides binary floating-point numbers before it compares, so the same exact share can fall on either side of the threshold.
- The largest difference is 50 points, and 24 of the 53 change the grade.

The sample aims at thresholds on purpose, so these counts are not a rate for real wallets. Nothing is changed here. The website's owner decides whether an exact tie should be defined.

## Limits

- The reference and the comparison were written by one session from the same source, so a shared misreading is possible.
- Only the first file of the served model is digest-checked. Its imports are read from the same checkout, so use a clean checkout of the pinned commit.
- Walk-forward tests use invented labels. There is no outcome data, and no claim about predicting real events.
- The validation policy (website issue 527) is not set, so a packet can say `ready_for_independent_validator` and nothing more.
