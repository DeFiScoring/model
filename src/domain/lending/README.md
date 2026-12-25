# Lending reconstruction (#23)

Rebuilds Aave-V3-style accounts from an offline snapshot, twice: exactly over rationals, and in the integers that a named contract release would produce. It is a research calculation. It is not a score, a grade or a credit decision, and it never contacts a chain.

| File | Purpose |
|---|---|
| `profiles.mjs` | Rounding rules for v3.3 to v3.7, with source tag and commit |
| `position.mjs` | `reconstruct(snapshot, profile)`: collateral, debt, health factor, bounds when a price is missing |
| `events.mjs` | `scaledBalances(tape)`: balances from an event tape |
| `fixed.mjs` | uint256 arithmetic with an explicit rounding mode |

## The release matters

| Release | Balance × index | Debt value | Threshold |
|---|---|---|---|
| v3.3, v3.4 | half up | rounded down | average, truncated to a basis point |
| v3.5 to v3.7 | collateral down, debt up | rounded up | full sum, not truncated |

From v3.6, enabled collateral with a zero threshold counts toward total collateral. That changes LTV, not the health factor. Near the boundary, the release alone can flip the liquidation verdict (golden case 006), so `reconstruct` refuses to run without a profile.

A health factor of exactly 1 is not liquidatable. A missing, stale, future or non-positive price makes the account `undetermined`, with a bound when one side is still known. A bound settles the liquidation verdict only when rounding in that release could not reverse it.

## Evidence

- `test/domain/lending/golden.v1.json`: 18 hand-derived cases, committed before the implementation and before the website adapter was opened. Case 009 was wrong and is corrected; its `errata` entry records the change.
- `test/domain/lending/reference.py`: a second implementation on Python fractions. Both agree on 2,090 jobs.
- `test/domain/lending/upstream/compare.mjs`: comparison with the pinned website.

## Comparison with the website

```
DSI_WEBSITE_REPO=DIR node test/domain/lending/upstream/compare.mjs
```

It reads Git objects at `a76ae67c40f6171a22bb0bbcb54da8df5bf349c5`, checks ten SHA-256 digests and stops on drift. The website modules run in a separate process that cannot write files, start processes, see environment variables or open connections. Each divergence must equal what a named rule predicts, or the run fails. Exit 2 means that the comparison did not run.

Seed 20261224, 2,000 generated cases per area. The lending cases sit on the liquidation boundary on purpose, so **their rates are not expected product rates**.

| Website module | Divergence | Cases of 2,000 |
|---|---|---|
| `lending/aave-replay.js` | Uses the rounding of v3.4 and earlier. The eligibility verdict differs from v3.7 | 654 (of 2,018) |
| | Averages in enabled collateral with a zero threshold, which v3.3 to v3.5 leave out. The verdict differs from v3.3 | 202 (of 2,018) |
| | Its manifest has no price time, so an old price cannot be refused (a format limit) | 1 golden case |
| | Reports a debt that rounds to zero as no debt | 1 golden case |
| `position-math.js` | Uses the rounding of v3.4 and earlier. The verdict differs from v3.7 | 231 |
| `chain/fork-recovery.js` | `classifyFork` returns `none` when the new header has the same or a lower height than the stored tip and every block it compares matches | 251, of which 115 replace a finalized block |
| `ingest-contract.js` | Restatements have no source revision, so a late older one becomes current. A redelivered page is recognised and dropped | 779 |
| Network admission record | None | 0 of 9 |

Smallest fork example: stored blocks 100, 101 and 102, finalized height 102, and a new block 102 with a different hash on parent 101. The scan starts below the new height, finds block 101 equal and returns `none`. `ingest-outbox.js` names this function as the route for exactly that signal.

These modules are read as code. Whether a live route uses each result was not traced. The website's own rules are deliberate in places, so each row is a question for its owners, not a verdict.

## Limits

- Releases v3.3 to v3.5 test the base threshold before the efficiency-mode threshold. A resolved leg cannot express a zero base with a non-zero mode threshold, so such an account must be excluded.
- Efficiency modes, isolation mode and siloed borrowing must be resolved into each leg first.
- Contract source was read, not executed. No fork test was run.
- Fixtures are synthetic. No real account was reconstructed.
- Issue #19 dossiers do not exist yet, so nothing ties a snapshot to a reviewed deployment.

Rollback: remove this directory and `test/domain/lending/`. Nothing else imports them.
