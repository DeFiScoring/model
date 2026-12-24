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

It edits temporary copies only. Result with all mutants, seed 1:

| Area | Mutants | Killed | Timed out | Survived |
|---|---|---|---|---|
| assurance | 225 | 209 | 0 | 16 |
| chains | 239 | 228 | 2 | 9 |
| lending | 177 | 166 | 0 | 11 |
| replay | 214 | 176 | 4 | 34 |
| risk | 547 | 436 | 10 | 101 |

The runner prints every survivor. Many are equivalent, such as `<` against `<=` when sorting distinct keys. They were not classified one by one, so some may still be missing tests, most likely in `risk/cascade.mjs`, `risk/hypotheses.mjs` and `risk/estimators.mjs`.

## Limits

- A source must supply its own revision number. Without one, arrival order is all there is (see the website comparison in the lending README).
- The website comparison needs a clone of the website, so it cannot run inside the isolated runner of #14 (open pull request #40). There it is not run, which is not a pass.
- The in-memory store cannot show how D1, R2 or KV behave under real concurrency or consistency limits.

Rollback: the other domain modules import `lib/`, so remove them together.
