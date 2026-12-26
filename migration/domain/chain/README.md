# Chain replay: port record

Issue: #111. Epic: #107. Legacy revision: `6e18a8c988e2a4f3e82999c4239e382057e52034`.

The JavaScript files stay in place until people approve the removal gate. This page maps each one and records every known difference.

## Vectors

| File | What it holds | Where the answers come from |
|---|---|---|
| `vectors/primitives.v1.json` | Seeded generator, canonical JSON and digests | The legacy code at the revision above |
| `vectors/ledger.v1.jsonl` | 15 random ledgers, 450 operations, with the state after each one | The legacy code at the revision above |

All data is synthetic. A frozen answer of the old code shows that the port agrees with it. It does not show that either one is right. The independent oracle is the work of #118.

## Source files

| Legacy file | Rust | State |
|---|---|---|
| `src/domain/replay/ledger.mjs` | `dsi-replay` `ledger` | Ported |
| `src/domain/replay/cache.mjs` | `dsi-replay` `cache` | Ported. The store is a trait, with no async runtime |
| `src/domain/replay/faults.mjs` | `dsi-replay` `faults` | Ported |
| `src/domain/replay/lib/canonical.mjs` | `dsi-contracts`, used through `dsi-replay` `canonical` | Shared crate of #108 |
| `src/domain/replay/lib/evidence.mjs` | `dsi-replay` `evidence` | Ported |
| `src/domain/replay/lib/prng.mjs` | `dsi-replay` `prng` | Ported |
| `src/domain/replay/lib/rational.mjs` | `dsi-replay` `rational` | Ported |
| `src/domain/replay/lib/refuse.mjs` | `dsi-replay` `error` | Ported |

## Test files

| Legacy file | Rust | State |
|---|---|---|
| `test/domain/replay/replay.test.mjs` | `dsi-replay/tests/ledger.rs` | Translated, with more cases |
| `test/domain/replay/lib.test.mjs` | `dsi-replay/tests/lib_parts.rs` | Translated, with more cases |
| `test/domain/replay/purity.test.mjs` | `tests/purity.rs` in each crate | Translated |
| `test/domain/replay/mutation/mutate.mjs` | `cargo-mutants` 27.1.0 | Replaced by a maintained tool. It runs by hand and is not in CI |
| `test/domain/replay/acceptance.test.mjs` | none | Not ported. It checks quotes in a Markdown page |

## Differences from the legacy code

Each one is a refusal where the old code accepted or lost something.

| Input | Legacy | Rust |
|---|---|---|
| A whole number beyond 2^53 - 1 in canonical JSON | Rounded in silence when parsed | Refused (`number_not_canonical`) |
| A `reason`, `licence`, `owner` or `upstream_group` that is not text | Kept | The item is refused (`bad_*`) |
| A malformed chain reference | Kept | The item is refused (`bad_chain_ref`) |
| One item with a number that cannot be written in canonical form | Not possible after parsing | That item goes to the dead list. The page goes on |

`serde_json` reads some decimal numbers one unit in the last place away from ECMAScript unless its `float_roundtrip` feature is on. The workspace turns it on.

## Kept from the legacy code

- An instant may have one to three digits after the second, as in `00:00:00.5Z`. The shared contract time accepts none or three. The ledger keeps the wider form, because existing evidence digests contain it.
- `Ledger::read` looks at every row that it holds, so its time grows with the ledger.

## Agreement and cost

`ledger_trace` runs recorded operations. `ledger_load` measures. Neither the legacy program that made the recordings nor its output is in this repository, except the frozen files above.

| Check | Result on 2026-12-26 |
|---|---|
| 186,000 random ledger operations (seeds 1 and 9) against the legacy code | Every answer is the same, byte for byte |
| 50,000 events, one page in five twice, a checkpoint for each page | 122,367 events/s, page of 20: p50 127 µs, p95 236 µs, peak 134 MB |
| 100,000 events | 117,899 events/s, page of 20: p50 130 µs, p95 250 µs, peak 266 MB |
| The same crawl, cancelled in the middle and continued | Same rows and same economic digest |

The machine had 4 cores and was not idle. The peak includes a second ledger for the cancelled run. Use the ratio between the two sizes, not the absolute numbers.
