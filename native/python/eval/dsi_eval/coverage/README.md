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
| `chain.py`, `chain_story.py` | The comparison of the Rust chain source with the website, and its synthetic block histories |
| `program.py` | Runs a program that somebody else built, after a check of its digest |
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
| `python3 -m dsi_eval.coverage chain [current\|before]` | The website's adapter kit, its interface and its record of admitted networks |
| `python3 -m tests.coverage.mutate` | Breaks the package in 82 places, and says which changes the tests miss |

The four website commands need Node and `DSI_WEBSITE_REPO`, a clone with the locked commits. They read Git objects only. Exit 6 means `unavailable`, exit 4 means that a locked file differs or is absent, and exit 1 means that a result differs from the recorded one. None of these is a pass.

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

## The chain program for `chain`

```bash
cargo build --locked --release -p dsi-chain --example source_answers
```

```bash
export DSI_CHAIN_PROGRAM="$(cd ../../rust && pwd)/target/release/examples/source_answers"
```

```bash
export DSI_CHAIN_PROGRAM_SHA256="$(sha256sum "$DSI_CHAIN_PROGRAM" | cut -c1-64)"
```

```bash
python3 -m dsi_eval.coverage chain current
```

The exit codes are the same as for `live`. The website's kit asks what it likes. Its first run gets no answers and lists its questions, Python puts them to the Rust program, and the kit starts again. So the website's code never starts a program, and it keeps its limits.

Measured on 27 December 2026 with the program built from this commit on `92456b5`, in 0.3 s for each revision:

| Check | `before` (`a76ae67c`) | `current` (`2db14310`) |
|---|---|---|
| The website's own adapter checks | 320 of 320 pass | 320 of 320 pass |
| Questions about replaced blocks, gaps, restarts and a contradicted final block | 97 of 97 as expected | 97 of 97 as expected |
| Decisions for the 9 networks | the same | the same |
| Revision of the decision record in Rust, and at the website | `2026-12-16.1`, the same | `2026-12-16.1`, but the website has `2026-12-23.1` |

- **The Rust profiles name an older record.** The nine decisions did not change, so this is reported in `rust_record_is_older` and is no failure.
- The kit alone is not enough. In the tests it passes a source that gives replaced blocks, an older head, or a list with missing logs. The 97 questions notice each of these.
- The tests use a stand-in for the Rust program. Only the command above says something about the Rust code.
- The histories are synthetic and short: at most 9 blocks after the start, one fork, four of the nine networks.

## The old website scripts in `test/domain/`

The owner decided on 27 December 2026 that these stay outside Rust ([pull request 224](https://github.com/DeFiScoring/model/pull/224)). This is what replaces each before the old JavaScript can go. All of them passed on that day at their own locked revisions (7 tests).

| Script | What replaces it |
|---|---|
| `lending/upstream/compare.mjs`: account and position arithmetic, forks | `verification.py`, with references that were written independently |
| The same: 2,000 generated deliveries of revised values | **Partly.** `verification.py` has the fixed case `old_value_returns_later` and no generated ones |
| The same: 9 network admissions against the website's record | `chain.py` |
| `lending/upstream/child.mjs` | `native/typescript/website/verification.mts` |
| `lending/upstream/compare.test.mjs`: pinned bytes, limits of the process | `Repository`, `Unavailable` and the tests of limits in `tests/coverage/test_website.py` |
| `chains/upstream/conformance.mjs`, `child.mjs`, `conformance.test.mjs`: 320 checks of the website's own adapter kit | `chain.py`, `chain_story.py` and `native/typescript/website/chain-kit.mts`, now against `dsi-chain` |

A second person has to agree before an old script is removed. Nothing is removed here.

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

## Independent multi-position lending comparison

`python3 -m dsi_eval.coverage portfolio` sends original synthetic
`dsi.domain-call/1` cases to a digest-pinned native program. This command
uses the existing Rust `answer_pack` example, which reads those calls and
returns `dsi.domain-receipt/1` results for synthetic cases. The example
uses a fabricated tool-build digest inside the receipt. The evaluator
separately verifies the actual executable SHA-256 and records the model
revision embedded in the synthetic call. The `revision_role` field identifies
that fixture value. Use the example only for synthetic cases.

From the repository root, build the locked Rust example, then run the
command in `native/python/eval`:

```sh
cargo build --manifest-path native/rust/Cargo.toml --locked --offline \
  -p dsi-domain-tools --example answer_pack
cd native/python/eval
export DSI_DOMAIN_PROGRAM="$(cd ../../rust && pwd)/target/debug/examples/answer_pack"
export DSI_DOMAIN_PROGRAM_SHA256="$(sha256sum "$DSI_DOMAIN_PROGRAM" | cut -d ' ' -f1)"
python3 -m dsi_eval.coverage portfolio
python3 -m unittest discover -s tests/coverage -t .
python3 -m unittest tests.coverage.installed_portfolios
```

The installed integration test runs explicitly and fails with an unrun
message if its executable is missing. The standard discovery suite
checks the reference, mutations and unavailable response in isolation.

The Python reference uses the independent Comet and Morpho formulas in
`finance/oracle` and finds the allowable range for missing amounts. For
Comet a valid oracle quote is strictly positive, so when a held amount
is known its minimum contribution is its value at one raw price tick.
Morpho accepts zero. A missing Morpho rate gives a debt lower bound
without a ceiling from the known market state. Each market keeps its
own native scales. The minimum health bounds compare unitless ratios
within individual positions, without pooling debt or collateral.

The evaluator checks each result field, both portfolio summaries, typed
refusals, input and receipt digests, cutoff, finality evidence binding,
pinned method, source revisions and units. The boundary cases include
missing and mismatched snapshot blocks, conflicting search attestations,
and a call-level freshness limit that is tighter than the input limit.
They verify that an old price can still affect the contract verdict while
remaining unavailable to the current verdict. Run these cases on the
engine in #425 or a revision that includes it. The supported shapes are
Comet and Morpho portfolios. An Aave portfolio requires a different
method, and an exact refusal for that fixture is counted as unsupported.
An absent executable returns exit 6 and an unrun count. A data or
receipt discrepancy returns exit 1. Only per-case digests, counts,
outcomes and timings leave the evaluator.

The developer run uses a frozen clock and public seed `portfolio-293`
at 1, 10 and 1,000 positions. Its elapsed time includes executable
verification, process startup and reply parsing. Across two runs, the
27 cases had identical outcomes and digests. Both runs counted 9
calculated, 7 partial, 10 refused, 1 unsupported, 0 incorrect and
0 unrun. Position agreement covered 520 Comet and 517 Morpho entries.
Shared-host debug-build elapsed times were 1.39–2.05 seconds at one
position, 0.70–0.98 at 10 and 2.81–3.37 at 1,000. Session 11 can run
fresh cases against candidate builds using the same typed call and
receipt. Recent Aave arithmetic in #366 concerns different method
identities. Signed independent review and held-out verification are
separate. Rolling back removes the optional `portfolio` check.

The independent release-build rerun at `f3f0f17357686b03d8c7d05cbed56c7d9168c20d` exercised 28 cases. It found 9 calculated, 8 partial, 10 refused, 1 unsupported, 0 incorrect and 0 unrun. Position agreement covered 521 Comet and 518 Morpho entries. The additional case combines a known breach with an incompatible market observation and an unanswered venue. It preserves the breach and returns a portfolio health upper bound of `4/5` with no exact aggregate. Two shared-host runs reproduced each request and reply digest. The seeded cases took 138–150 ms at one position, 131–139 ms at 10 and 254–496 ms at 1,000, including executable verification and process startup.

For `coverage live before` and `coverage live current`, the installed `lending_trace` returned 4,003 rows per run. Each row's account fields were compared independently, including Comet collateral, borrowing capacity and absorption, and Morpho headroom. The Morpho liquidation quote is checked in the separate finance family. Both locked website output digests remained `eac0eadb` and `34c49bd8` respectively, with zero unexplained Morpho verdicts. The newer website revision `43438c2c51ea93baa4f95e34c45d653a8e134fe1` changes `worker/lib/loan-health.js` and remains outside this lock. [Installed financial comparison](../finance/README.md#installed-rust-comparison)

The locked `live` comparison was reproduced with the installed native
`lending_trace` example over 4,003 calculation rows per revision. The
`before` and `current` results kept their recorded digests
`eac0eadb45eed4fd6176460b29a8c5284bc3c42c6dc818eb88537c3846ae817a`
and `34c49bd8e82622d30b2724a2659a91d6b1d04b264aa9892a93da647e5102653f`,
with zero unexplained boundary results. In a partial clone, fetch the
objects required by each lock into a read-only comparison checkout
before running. The check refuses missing objects with exit 4. The
legacy script disposition above still applies.
