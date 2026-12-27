# Network coverage

How much market value sits on networks that can be read, as exact fractions. This is research: a result admits no network and is not a score. The findings are in [`docs/network-coverage/`](../../../../../docs/network-coverage/README.md). The records and locks stay in `evaluation/network-coverage/` and are read from there.

| File | Content |
|---|---|
| `snapshot.py` | Checks a snapshot, and selects what was known at a point in time |
| `shares.py` | The shares, for three groups of assets |
| `evidence.py` | Checks the network evidence and renders its document |
| `generate.py` | Seeded synthetic snapshots |
| `aave.py`, `history.py` | Independent references for account health, a replaced chain and revised observations |
| `pinned.py` | Reads locked website files from Git objects and runs them under limits |
| `upstream.py`, `verification.py`, `live.py` | The three comparisons with the website |
| `native_lending.py` | Asks the Rust library for the lending arithmetic of `live.py`, and calculates each answer again |

## Commands

Run them in `native/python/eval`.

| Command | Result |
|---|---|
| `python3 -m dsi_eval.coverage evidence` | The text of `network-evidence.md` |
| `python3 -m dsi_eval.coverage digest 10000` | The digest for a generated snapshot |
| `python3 -m dsi_eval.coverage upstream` | The website's calculator at three revisions |
| `python3 -m dsi_eval.coverage verification [current\|before]` | The website's lending, position, fork and ingestion modules |
| `python3 -m dsi_eval.coverage live [current\|before]` | The website's served readers |
| `python3 -m tests.coverage.mutate` | Breaks the package in 82 places, and says which changes the tests miss |

The three website commands need Node and `DSI_WEBSITE_REPO`, a clone with the locked commits. They read Git objects only. Exit 6 means `unavailable`, exit 4 means that a locked file differs or is absent, and exit 1 means that a result differs from the recorded one. None of these is a pass.

## The lending program for `live`

`live` takes its Compound III and Morpho Blue arithmetic from the Rust library (#231). Build the program in `native/rust`:

```bash
cargo build --locked --release -p dsi-finance --example lending_trace
```

Then name it by its absolute path and its digest, in `native/python/eval`:

```bash
export DSI_LENDING_PROGRAM="$(cd ../../rust && pwd)/target/release/examples/lending_trace"
```

```bash
export DSI_LENDING_PROGRAM_SHA256="$(sha256sum "$DSI_LENDING_PROGRAM" | cut -c1-64)"
```

```bash
python3 -m dsi_eval.coverage live current
```

| Situation | Exit |
|---|---|
| No program is named, or the file is absent or cannot start | 6 |
| The file has another digest | 4 |
| An answer is wrong, missing, extra, too long, late or unreadable | 1 |
| Only one of the two variables is set, or the digest is malformed | 2 |
| More than 20,000 rows in one batch, or a question that the evaluator cannot calculate itself | 3 |

- The program sends no identifiers. Each answer is compared with the formulas in `finance/oracle/`, which share no code with it. So a wrong line, unit or method shows as a wrong number.
- `lending` in the output has the digests of the program and of each request and answer. It is not part of the result's digest, because the result does not depend on who did the arithmetic.
- The digest shows that the named file ran. It does not show from which source it was built.
- This is not a sandbox. The program gets no variables except `PATH`, but nothing takes the network away from it.

Measured on 27 December 2026 with a release build of `80d6504`, including the generated cases and both ways of calculation, on a machine with 4 processors that did other work: 2,000 rows 0.2 to 0.3 s, 4,000 rows 0.4 s, 20,000 rows 1.7 to 1.8 s, three runs each.

**The Rust library gives the same two digests as the old JavaScript module** (`eac0eadb`, `34c49bd8`), with 0 unexplained results. CI does not run this yet: the job of the evaluator builds no Rust, and that workflow belongs to #110. The tests use a stand-in in Python, which proves the door and not the library.

## The old website scripts in `test/domain/`

The owner decided on 27 December 2026 that these stay outside Rust ([pull request 224](https://github.com/DeFiScoring/model/pull/224)). This is what each needs before the old JavaScript can go. All of them passed on that day at their own locked revisions (7 tests).

| Script | What replaces it |
|---|---|
| `lending/upstream/compare.mjs`: account and position arithmetic, forks | `verification.py`, with references that were written independently |
| The same: 2,000 generated deliveries of revised values | **Partly.** `verification.py` has the fixed case `old_value_returns_later` and no generated ones |
| The same: 9 network admissions against the website's record | **Pending.** Nothing native compares them |
| `lending/upstream/child.mjs` | `native/typescript/website/verification.mts` |
| `lending/upstream/compare.test.mjs`: pinned bytes, limits of the process | `Repository`, `Unavailable` and the tests of limits in `tests/coverage/test_website.py` |
| `chains/upstream/conformance.mjs`, `child.mjs`, `conformance.test.mjs`: 320 checks of the website's own adapter kit | **Pending.** They test the old adapter. `dsi-chain` has no interface that the kit can call, and nobody has decided whether it needs one |

To refresh a lock: read the new website revision through Git objects, review each changed file, write the new commit and digests as a new lock file, and keep the old lock. The results of the old revision stay as they are.

## Digests that are the same as before

| Result | Digest starts with |
|---|---|
| 10,000 and 20,000 generated rows | `ebf5b260`, `9d9a7938` |
| Website calculator, 2,000 snapshots, three revisions | `c21c2366` |
| Verification, first revision and `2db14310` | `399cbe03`, `c27d82be` |
| Served readers, `7c638794` and `d740b725` | `eac0eadb`, `34c49bd8` |

## Time and memory

10,000 generated rows, measured on 2026-12-26 with 20 runs at each load:

```bash
python3 -m dsi_eval.benchmarks.measure run --runs 20 --input FILE -- python3 -m dsi_eval.coverage digest 10000
```

| Code | Load | Wall p50, ms | Wall p95, ms | CPU p50, ms | Peak memory, MB |
|---|---|---|---|---|---|
| Old | 1 | 426 | 564 | 349 | 83 |
| New | 1 | 1825 | 2257 | 1190 | 36 |
| Old | 2 | 482 | 651 | 334 | 82 |
| New | 2 | 2079 | 2962 | 1283 | 36 |

All 120 runs were real and completed, with one equal digest. The figures include the start of the process and the making of the rows. The host is the one in the [benchmark notes](../benchmarks/README.md). Other programs ran at the same time, so CPU time is the better guide. The old code was started with an inline command that is not committed.

## Differences from the old code

- Bad input to the account reference gives `DsiError` with a code, where the old code raised `TypeError` or `RangeError`.
- `assess` takes the prices as a separate list, so a leg never holds an unusable price.
- A website answer of `NaN` for a snapshot with a valid share counts as `disagree`. The old comparison would not end.
- A website command that did not run exits with the shared codes (4 or 6). The old one always used 2.
- A failed run has the code `limited_process_failed`. What the process printed is dropped, as before.

## Limits

- The authorized historical market-cap file is not available, so no share of the real market is computed. All rows here are invented.
- The small programs that load website modules are TypeScript, in `native/typescript/website/`. Node loads them without a compiled file. They give the same bytes as the old ones, and nothing that is installed uses them.
- Node 22's permission model does not cover connections. A preloaded guard refuses them, which is no boundary against hostile code. That is why only files with a locked digest run.
