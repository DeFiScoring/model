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

It edits temporary copies only and first checks that unchanged code passes there. Result with all 2,377 mutants, seed 1, in one run on 26 December. "Caught" includes 20 changes that made a test run out of time.

| Area | Mutants | Caught | Survived |
|---|---|---|---|
| assurance | 202 | 196 | 6 |
| chains | 440 | 432 | 8 |
| lending | 460 | 440 | 20 |
| replay | 211 | 186 | 25 |
| risk | 1,064 | 984 | 80 |

An earlier run had 1,947 mutants and 125 survivors. The same ones survived again. The 14 new ones are in new code. All were read one by one:

| Why it survives | Where | Number |
|---|---|---|
| Same answer for every input. Examples: `<` for `<=` between distinct keys or at zero, a guard that a later step repeats, a second delivery that changes nothing | all areas, except the rows below | 84 |
| A difference below what floating-point results or a random sample can show | `risk/estimators.mjs`, `risk/hypotheses.mjs`, `lib/prng.mjs` | 45 |
| Would matter only for stresses that the laboratory does not have, such as an integer range that does not start at zero | `risk/laboratory.mjs` | 10 |

After that run, `ledger.mjs` and `assurance/records.mjs` were made faster. All of their 157 mutants ran again: the same ten survive, and no others.

The fixes after the independent calculation check touched ten more files. Their mutants ran again. Three new ones survive, and none can change an answer: a comparison of two amounts that are known to differ (twice), and one between zero and zero.

To check one file quickly, run only its tests first, then the survivors against all of them:

```
node test/domain/replay/mutation/mutate.mjs --per-file 999 --file amm --tests mechanics risk > first.json
```

```
node test/domain/replay/mutation/mutate.mjs --per-file 999 --file amm --again first.json risk
```

A person has not confirmed this reading. What the run found:

- **A defect.** The last known value beside a failed read depended on arrival order when two observations had the same time. The event name decides now.
- **An earlier result that was too good.** The runner did not copy `evaluation/`, so the new lending tests failed on unchanged code and every change there counted as caught.
- **Rounding that no test saw.** The generated tests for positions with failed reads used round amounts, so a wrong rounding direction passed. 3,000 cases of a few units now compare the exact health factor with the reference. The same gap existed for stable pools.
- **Missing tests** for a Morpho liquidation by shares, the tie rule for proof of work, errors that cancel out in the indexer check, tied permutations in the level-change test, and many exact limits.

## Workload check

```
node test/domain/replay/workload.mjs --blocks 30000 --cases 60000 --against origin/main
```

It replays Ethereum, Base, Arbitrum, Solana and Bitcoin tapes with forks, each alone and then mixed, out of order inside a page, with repeats and with restarts from checkpoints. It also runs lending accounts and liquidation cascades in separate processes. Every run of one kind must give one digest. `--against` adds the code of another revision. The script fails if a workload is empty.

Node 22.24.0, 2.10 GHz Xeon with four cores, other jobs running at the same time:

| Workload | Result | Time | Peak memory |
|---|---|---|---|
| 150,000 blocks on five networks, each alone | reference digest | 2.5 s | 172 MB |
| The same, mixed, three seeds, 33 restarts in total | same digest | 22 to 34 s | 0.9 to 1.2 GB |
| 300,000 lending accounts, twice | same digest | 3.1 s | 389 MB |
| 10,000 cascades and networks, twice | same digest | 3.2 to 3.8 s | 184 MB |
| All three kinds, with the code of `main` at `3cf2387` | same digests | | |

Since the shortfall became a range, the digest of the cascades differs from that of `046a76a` on purpose. The other two kinds are the same.

A replay used to copy its whole chain for each block, and Bitcoin scanned all headers for each new one. Both are gone. 20,000 generated Bitcoin tapes gave the same state after every message in the old and the new code. Checkpoints hold the full state, so time and memory grow with history.

## Time at one and two times the work

```
node --expose-gc test/domain/replay/performance.mjs --size 1600
```

Same machine, quiet. The script fails if a calculation gives no result.

| Calculation | Work | Time | Time for double |
|---|---|---|---|
| Claims against one change in a shared dependency | 1,600 claims | 57 ms | 120 ms |
| A branch replaced and restored | 3,200 blocks | 52 ms | 87 ms |
| Ledger pages with a checkpoint each | 1,600 events | 80 ms | 174 ms |
| Aave health factors | 16,000 accounts | 28 ms | 56 ms |
| Compound III and Morpho positions with a failed read | 16,000 positions | 45 ms | 92 ms |
| Liquidation cascade, 9 rounds | 1,600 borrowers | 94 ms | 209 ms |

Live memory after a run was 32 MB or less. The checkpoint of a chain replay is 1.2 MB after 3,200 blocks and 2.2 MB after 6,400. The checkpoint of a ledger is only the position in the stream, and the rows stay in the store. These are times of the calculations alone, on synthetic input. They say nothing about a provider or a database.

This check found two scans over all records. A ledger with 6,400 events took 2.6 s and takes 0.25 s now. 12,800 claims took 7.5 s and take 0.3 s now. When each claim has its own upgrade, 6,400 took 5.4 s and take 0.3 s, and 12,800 take 0.6 s. 51,074 random ledger steps, of which 3,806 crashed on purpose, and 36,000 answers about claims are the same in the old and the new code.

## Limits

- A source must supply its own revision number. Without one, arrival order is all there is (see the website comparison in the lending README).
- The website comparison needs a clone of the website, so it cannot run inside the isolated runner of #14 (open pull request #40). There it is not run, which is not a pass.
- The in-memory store cannot show how D1, R2 or KV behave under real concurrency or consistency limits.

## Last recorded run

Revision `82060cb56ccd54c6aada2ce7f71a7038cfd490aa`, 26 December 2026, Node 22.24.0, Python 3.13.18, after `npm ci`. Run by the author's session, so it is not the independent repeat that the issues ask for.

| Command | Result |
|---|---|
| `DSI_WEBSITE_REPO=DIR DSI_WEBSITE_CHECKOUT=DIR npm run check` | 2,556 passed, 0 failed, 0 skipped |
| The tests in `test/domain/assurance`, without a website clone | 46 passed |
| `test/domain/chains` | 77 passed, 2 skipped |
| `test/domain/lending` | 104 passed, 1 skipped |
| `test/domain/replay` | 63 passed |
| `test/domain/risk` | 131 passed |
| `test/domain/chains/upstream/conformance.mjs` at website `d740b725` | 320 of 320 checks, output digest `cd9b8be3cbfad5e4c190ff1466070be427bc48da6dadff79bfd998265c0062bf` |
| `mutate.mjs --per-file 999` on the changed files of `risk`, `assurance` and `chains` | 490 changes, 20 not noticed, 1 stopped by the time limit. Each of the 20 was read and has no effect on a result |

A skipped test needs the website clone. It is not a pass.

## Taking a module out

To undo a change, revert its pull request. Nothing stored has to be converted, and no product route uses these modules.

Taking out a whole module was tried on 26 December: its directories in `src/domain` and `test/domain` were deleted, and the other tests ran, without those in `test/evaluation/runner` and `test/evaluation/learning`. These then fail and have to change in the same pull request:

| Module | Also affected |
|---|---|
| Each one | `purity`, `refusals` and `acceptance` in `test/domain/replay` name the modules |
| `assurance` | The method catalog of `risk` names two of its functions |
| `chains` | `test/domain/lending/upstream/compare.test.mjs` |
| `lending` | `comparison`, `laboratory`, `mechanics` and `mechanics2` in `test/domain/risk`; `live` and `regression` in `test/evaluation/network-coverage`; the audit test "this checkout has no audit fault" |
| `risk` | Nothing else |
| `replay` | All of them import its `lib/`, so they go together. This one was not tried |
