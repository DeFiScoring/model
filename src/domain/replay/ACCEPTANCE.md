# Acceptance evidence for issues 20, 21, 22, 23, 24, 46 and 50

**None of these issues can be closed yet.** Each asks a second person to repeat the checks from a clean checkout, and that has not happened. A merged pull request does not replace it.

Everything here runs on invented data. Nothing was measured on a live network, a real account or a real market. Quoted text is the name of a test. `acceptance.test.mjs` fails when a quoted test no longer exists.

## #20 Assurance

| Asked for | Shown by |
|---|---|
| An upgrade ends the old assurance and keeps historical answers | "an executed upgrade invalidates the claim and leaves the earlier answer unchanged", "property: later knowledge never changes an as-of answer, and only a clean claim is shown as verified" |
| A scope mismatch or a disputed incident is never shown as verified | "a mismatched or unidentifiable deployment is never verified", "incidents: disputed blocks, confirmed needs review, a corrected date keeps both answers" |
| A report covers only what it names | "scope: a report on one component does not cover another one with the same code", "scope: another source revision or compiler than the reviewed one is a mismatch, and what is not recorded is listed", "a field that nothing reads is refused" |
| Unexecuted proposal | "an unexecuted proposal changes nothing and is listed" |
| Withdrawn report | "a withdrawn report stops applying from the day that is known" |
| Dependency change | "dependency change: declared assumptions invalidate, undeclared ones need review, older ones do not count" |

**Open:** reviewed records of real protocols, which need an approved intake. The three research documents were not accessible. The dossiers of #19 are not reviewed.

## #21 Chains

| Asked for | Shown by |
|---|---|
| No orphan supports a current claim | "property: no orphaned observation supports a current claim, on every network, through restarts and late messages" |
| A disagreement about a final block stops the projection | "two different finalized hashes at one height halt", "providers: a fork is not decided by majority, and a finalized conflict is worse" |
| Each network has its own rules, or is stated as unsupported | "nine networks, each research-only, with product decisions unchanged and sources pinned", "Solana: the regime follows the epoch, and an unknown epoch is an error" |
| Nothing is rebuilt from a stream alone | "a log stream without headers supports nothing" |
| Forks and missing ranges through the website's interface | "the website's adapter checks pass before and after a fork, a restart and a filled gap" (needs a clone), "a gap, an unresolved head or a halt is an error and never a shorter answer" |
| Replayed logs and a wrong chain | "replayed messages add nothing; a different log set for one block halts", "identity: a shared final block decides, not the label" |
| Late layer-2 batch | "L2: batch delay, L1 inclusion and L1 reorg" |
| Skipped slot, depth change, gap, deep fork | "Solana: skipped slots are proven by parent links; an unlinked slot is a gap", "Bitcoin: depth is policy, has no default and never reads as finalized", "missing header or log set is a gap, never an empty block", "deep forks: the limit is inclusive, and a branch below the start is an unknown ancestor" |

**Open:** finality evidence from a real network, and cost, latency and service terms of a real provider. Both need approved access.

## #22 Ingestion

| Asked for | Shown by |
|---|---|
| A repeat has no second effect | "duplicates, attempt replay, attempt reuse and conflicting revisions", "property: every fault plan converges on the fault-free ledger" |
| A partial crawl keeps the last complete cohort, with its age | "cohorts: a partial crawl keeps the last complete cohort and shows its age" |
| An as-of answer does not see a later correction | "as-of reads never see a later correction, and the original stays in history" |
| A stale failure is never a fresh zero | "cache: errors are not misses, failures are never values, future knowledge is not served" |
| Reorg, timeout, one feed under two names, interrupted checkpoint | "reorg: orphaned rows vanish from the moment it is known, the replacement counts once", "exhausted retries stop with a reason and leave the checkpoint where it was", "identical upstream feeds are one source; disagreement is disputed", "an injected crash comes after exactly that many writes, and counts as a try" |
| A crash between two writes | "a delivery that stops after any write leaves nothing behind, and the same delivery then succeeds" |
| Late revision, missing manifest | "an older restatement that arrives late does not replace the newer one", "a cohort counts subjects that read as values, not rows" |
| Smallest failing seed | "a seeded checkpoint defect is caught and reduced to one fault" |

**Open:** the behaviour of the real stores under concurrency.

## #23 Lending

| Asked for | Shown by |
|---|---|
| Exactly one at the boundary, below one after a one-cent move, a separate state without debt | Golden cases 001, 002 and 003 |
| Integer results match exactly | "Python and JavaScript references agree on every golden case and 2,000 generated snapshots", "a second implementation agrees on 4,000 generated cases at the boundary" |
| A healthy account never hides a breach in another | Golden case 014, "several positions: never pooled, and a market that did not answer is not an empty market" |
| Threshold plus and minus one unit, 6, 8 and 18 decimals, rounding ties, a missing price | Golden cases 005, 008, 010, 015 and 016 |
| Reordered events | "events: arrival order and duplicates have no economic effect" |
| Changed expected values are noticed | "changing any one expected number makes this checker fail" |
| A failed read stays a failed read | "a failed read never looks like a fall of the health factor", "property: a verdict holds for every value of the unread fields, and none is withheld without need" |

**Checked by another session:** an agent that did not write this code worked out 10,198 cases before it read the functions. It found ten defects in #21, #23 and #24. All are fixed, each with a test: "Morpho: a price of zero is an answer, and it makes every debt liquidatable", "Comet: what can be borrowed counts the rounding of the new principal", "no bid for one collateral: the gap of everybody who holds none of it is still certain" and others.

**Open:** a review by a person who knows the mathematics or the protocols. That check was made by an AI and did not look at deployed contracts, integer limits or source digests. The Python versions here have the same author as the code.

## #24 Risk

| Asked for | Shown by |
|---|---|
| Every scenario can be repeated from evidence, seed and assumptions | "a scenario record reproduces from evidence, seed and assumptions; tampering shows" |
| Shared exposure is counted once | "correlated collateral: wrappers resolve to one backing that is counted once", "dependencies: one holding counts once for each thing it reaches" |
| Thin tails, unknown dependence and no convergence give a range or no answer | "sparse tails abstain and report only the worst observation", "dependence: unknown stays the full range, known marginals give sharp bounds", "round limit: the shortfall is a range, not a number", "thin bids: collateral that cannot be sold at the best bid does not count as full backing", "property: the range holds every order in which borrowers can sell into the bids" |
| The stresses can be repeated as records | "a stress and a comparison are scenario records that can be run again" |
| Constant prices, gaps, illiquid venues, frozen governance | "constant prices are degenerate, not zero risk", "gaps: no return across a gap, counted missing, and drawdown becomes a lower bound", "illiquid venue: eligible debt stays unpaid when no bid breaks even", "governance freeze: debt is eligible and nothing is repaid" |
| One oracle behind several markets, extreme leverage | "common oracle: two feed names with one upstream are one group; unknown upstream is flagged", "extreme leverage ends in a shortfall, not in negative collateral" |
| Separate stresses are compared without a probability | "bounds and verdicts are consistent for every pair", "the comparison is complete, repeatable, and carries no probability" |

**Open:** a mathematical review. Any use as a probability needs real, held-out data, which is #25.

## #46 Network coverage

| Asked for | Shown by |
|---|---|
| Malformed input never gives a plausible share | "inputs that cannot support the calculation are refused, without repeating them" |
| Shares are bounded and match a separate calculation | "properties hold on 400 generated snapshots", "the separate Python implementation agrees on every case" |
| A recommendation has a date, confidence and rights, and activates nothing | "a record that scores, activates, overstates or hides a gap is refused", "the result carries its provenance and grants nothing" |
| A late correction | "a later correction never changes what was known earlier" |

**Open:** the authorized historical market-cap file, without which the product's figure cannot be repeated, and the lending figures from their source, which were seen only through a search summary. The order by value locked was checked at its source on 26 December. The figures stay out because the source restricts republication.

## #50 Anomalies

| Asked for | Shown by |
|---|---|
| Later data and mirrors confirm nothing | "no future information: cutting the tape at T leaves every verdict up to T unchanged", "a mirror cannot corroborate, not even when it starts to claim another upstream" |
| A slower chain is not a finality stall | "a chain that slows down while finality keeps pace has no finality stall: too few blocks were made" |
| Too little history gives "unknown" | "without calibration for a subject there is no attribution", "few updates support an abstention, fewer support nothing" |
| A correction replaces the explanation and keeps the first one | "a correction keeps the first verdict and adds the recomputed one" |
| Zero spread, a wrong time, another schema, a confirmed fork | "zero dispersion uses the floor: below it nothing, above it a change", "a reading whose time disagrees with its own block is a clock error", "an unknown schema is harmless only while independent sources confirm the value", "a reported reorganization counts only from two independent sources" |

**Scored independently:** a sixth set, frozen before its author saw the rule, found 13 of 14 incident families and 11 of 12 quiet ones at `9863a97`. Two fixes followed, tested by "finality that nobody reports for a while is not a stall" and "a stall that one lineage alone reports is withheld, and ends when finality moves again".

A seventh set, also frozen first, scored those fixes: 9 of 12 incident families (6 before) and 6 of 6 quiet ones (4 before). It showed that two nodes behind one new upstream still counted as two. That is fixed, tested by "two nodes that now share an upstream are one witness, whatever they were during calibration".

**Open:** a score of that last fix on unknown tapes, and any test on recorded data.

## All seven

| Asked for | Shown by |
|---|---|
| Submitted values do not appear in errors | `refusals.test.mjs` in this area, "inputs that cannot support the calculation are refused, without repeating them", "malformed observations are refused by the field at fault, without echoing content" |
| No outside effect | "domain modules import only each other and the shared digest: no files, network, processes, clock or unseeded randomness" |
| Comparison with the pinned website | "the lending readers that the product serves, before and after the website's fix". It needs a clone and is skipped without one, which is not a pass |
| Time and size at one and two times the work | [Module guide](README.md#time-at-one-and-two-times-the-work) |

## Second audit by another session

An agent that did not write this code went through every criterion on `046a76a`, on 26 December. It is not a person's review and approves nothing. It found no difference in 60,000 lending cases, 37,982 ledger reads and 28,629 chain support checks, and it found these gaps:

| Issue | Found | Now |
|---|---|---|
| #24 | A shortfall was stated as one number, even 0, although the bids could not take the collateral | A range, unless the bids are deep enough. Published figures corrected and two statements withdrawn |
| #20 | A report on one contract was shown as valid for another one with the same code | The deployed contract must be recorded and listed in the report |
| #20 | A deployment with another source revision or compiler still matched, and unknown fields were taken in silence | Compared, listed when absent, and refused |
| #21 | Forks and gaps never went through the website's interface. Times and source versions were dropped | Both done |
| #23 | A Morpho position that breaks only at a price of 0 had no liquidation price | `lowest` states the lowest price that the contract accepts |
| #20 | 6,400 claims with one upgrade each took 5.4 s | 0.3 s |

Each has a test that fails with the code of `046a76a`.

The session then checked the new code at `b6c8e08`, with expected values fixed before it was read. For #20, #21 and #23 one reviewer found no unmet criterion. For #24 one gap was left: the bids were called deep enough although a late feed hid a borrower past the limit, or a borrower just inside it held more than the bids can take. That is fixed, tested by "thin bids: a late feed or a debt just inside the limit does not make the bids deep". The session checked this fix at `4b541f8`: its cases and 18,000 random systems agree. In every case where more is lost when all borrowers sell, `left_out` names somebody. It did not check the published tables or the stress records.

## Repeat the checks

Use a clean checkout and a person who wrote none of it.

```bash
npm ci
```

```bash
DSI_WEBSITE_REPO=DIR DSI_WEBSITE_CHECKOUT=DIR npm run check
```

```bash
node test/domain/replay/workload.mjs --blocks 4000 --cases 3000 --against origin/main
```

```bash
DSI_WEBSITE_REPO=DIR node test/domain/chains/upstream/conformance.mjs
```

```bash
node --expose-gc test/domain/replay/performance.mjs
```

Record the revision, the versions, the counts of passed, failed and skipped tests, and each difference from this page.
