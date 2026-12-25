# Ingestion integrity and fault rehearsal (#22)

An independent model of what correct ingestion must leave behind, and a seeded way to break ingestion on purpose. Everything is in memory. No D1, R2 or KV is contacted.

| File | Purpose |
|---|---|
| `ledger.mjs` | Append-only observations with an observation time and a known time; cohorts; source independence; lineage |
| `cache.mjs` | As-of cache over an injected store: hit, stale, miss, error, not yet known |
| `faults.mjs` | `crawl(...)` under timeouts, duplicates, crashes, lost acknowledgements and reordering; `smallestFailure(...)` |
| `lib/` | Exact rationals, seeded generator, evidence classes. Shared by all five domain modules |

## Guarantees under test

- A batch and its checkpoint commit together or not at all.
- The highest source revision wins, whatever order revisions arrive in.
- An as-of read never sees a correction, retraction or late row that was not yet known.
- `missing`, `unavailable`, `stale`, `withheld`, `disputed` and `observed_zero` stay distinct. Only an affirmed zero is a zero. A failed read keeps no number, and shows the last known value separately with its age.
- A partial crawl or a missing manifest leaves the last complete cohort in place, with its age and the newer failures visible.
- A cohort is complete only if every expected subject reads as a value. A backfill of an older period never replaces newer data.
- A cached value ages from when it was observed, not from when it was stored.
- Two feeds with one upstream count as one source. A feed with an unknown upstream counts as none.

400 seeded fault plans all converge on the fault-free ledger. A planted defect, saving the checkpoint outside the transaction, is caught and reduced to a single fault.

## Mutation check

```
node test/domain/replay/mutation/mutate.mjs --per-file 999
```

It edits temporary copies only and first checks that unchanged code passes there. Result with all 1,947 mutants, seed 1. "Caught" includes changes that made a test run out of time.

| Area | Mutants | Caught | Survived |
|---|---|---|---|
| assurance | 225 | 220 | 5 |
| chains | 355 | 349 | 6 |
| lending | 294 | 274 | 20 |
| replay | 211 | 186 | 25 |
| risk | 862 | 793 | 69 |

Tests were added after the first full run, and then only the survivors and the changed files were run again. The survivors were read one by one:

| Why it survives | Where | Number |
|---|---|---|
| Same answer for every input. Examples: `<` for `<=` between distinct keys or at zero, a guard that a later step repeats, a second delivery that changes nothing | all areas, except the rows below | 70 |
| A difference below what floating-point results or a random sample can show | `risk/estimators.mjs`, `risk/hypotheses.mjs`, `lib/prng.mjs` | 45 |
| Would matter only for stresses that the laboratory does not have, such as an integer range that does not start at zero | `risk/laboratory.mjs` | 10 |

A person has not confirmed this reading. What the run found:

- **A defect.** The last known value beside a failed read depended on arrival order when two observations had the same time. The event name decides now.
- **An earlier result that was too good.** The runner did not copy `evaluation/`, so the new lending tests failed on unchanged code and every change there counted as caught.
- **Missing tests** for a Morpho liquidation by shares, the tie rule for proof of work, errors that cancel out in the indexer check, tied permutations in the level-change test, and many exact limits.

## Workload check

```
node test/domain/replay/workload.mjs --blocks 4000 --cases 3000 --against origin/main
```

It replays Ethereum, Base, Arbitrum, Solana and Bitcoin tapes with forks, each alone and then mixed, out of order inside a page, with repeats and with restarts from checkpoints. It also runs lending accounts and liquidation cascades in separate processes. Every run of one kind must give one digest. `--against` adds the code of another revision. The script fails if a workload is empty.

Node 22.24.0, 2.10 GHz Xeon with four cores, other jobs running at the same time:

| Workload | Result | Time | Peak memory |
|---|---|---|---|
| 100,000 blocks on five networks, each alone | reference digest | 5.0 s | 159 MB |
| The same, mixed, three seeds, 32 restarts in total | same digest | 43 to 66 s | 727 to 830 MB |
| 100,000 lending accounts, twice | same digest | 3.4 s | 183 MB |
| 3,334 cascades and networks, twice | same digest | 4.2 to 5.8 s | 129 MB |
| 1,500 blocks for each network and 300 cases, against `main` at `194aad0` | same digests | | |

A replay used to copy its whole chain for each block, and Bitcoin scanned all headers for each new one. Both are gone. 20,000 generated Bitcoin tapes gave the same state after every message in the old and the new code. Checkpoints hold the full state, so time and memory grow with history.

## Limits

- A source must supply its own revision number. Without one, arrival order is all there is (see the website comparison in the lending README).
- The website comparison needs a clone of the website, so it cannot run inside the isolated runner of #14 (open pull request #40). There it is not run, which is not a pass.
- The in-memory store cannot show how D1, R2 or KV behave under real concurrency or consistency limits.

Rollback: the other domain modules import `lib/`, so remove them together.
