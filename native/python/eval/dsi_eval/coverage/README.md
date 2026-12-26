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

`live` also needs lending arithmetic that this package does not own. It is a parameter (`LendingReference`) and waits on [#112](https://github.com/DeFiScoring/model/issues/112). Until then the command gives `unavailable`, and only the tests run the comparison, with the old JavaScript module.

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
