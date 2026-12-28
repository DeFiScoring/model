# Chain replay: port record

Issue: #111. Epic: #107. Legacy revision: `6e18a8c988e2a4f3e82999c4239e382057e52034`.

The JavaScript files stay in place until people approve the removal gate. This page maps each one and records every known difference.

## Vectors

| File | What it holds | Where the answers come from |
|---|---|---|
| `vectors/primitives.v1.json` | Seeded generator, canonical JSON and digests | The legacy code at the revision above |
| `vectors/ledger.v1.jsonl` | 15 random ledgers, 450 operations, with the state after each one | The legacy code at the revision above |
| `vectors/tapes.v1.jsonl` | 30 random chain tapes and fleets, with refusals, final state and checkpoint digests | The legacy code at the revision above |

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
| `src/domain/chains/profiles.mjs` | `dsi-chain` `profiles` | Ported. All nine networks stay research only |
| `src/domain/chains/replay.mjs` | `dsi-chain` `message`, `replay` | Ported, with a record limit |
| `src/domain/chains/finality.mjs` | `dsi-chain` `finality` | Ported |
| `src/domain/chains/fleet.mjs` | `dsi-chain` `fleet` | Ported |
| `src/domain/chains/history.mjs` | `dsi-chain` `history` | Ported |
| `src/domain/chains/providers.mjs` | `dsi-chain` `providers` | Ported |
| `src/domain/chains/recovery.mjs` | `dsi-chain` `recovery` | Ported |
| `src/domain/chains/infrastructure.mjs` | `dsi-chain` `infrastructure` | Ported |
| `src/domain/chains/source.mjs` | `dsi-chain` `source` | Ported as a typed interface |
| `src/domain/chains/README.md`, `REQUIREMENTS.md`, `requirements.sources.v1.json` | none | Kept where they are. They are evidence and not code |

## Test files

| Legacy file | Rust | State |
|---|---|---|
| `test/domain/replay/replay.test.mjs` | `dsi-replay/tests/ledger.rs` | Translated, with more cases |
| `test/domain/replay/lib.test.mjs` | `dsi-replay/tests/lib_parts.rs` | Translated, with more cases |
| `test/domain/replay/purity.test.mjs` | `tests/purity.rs` in each crate | Translated |
| `test/domain/replay/mutation/mutate.mjs` | `cargo-mutants` 27.1.0 | Replaced by a maintained tool. It runs by hand and is not in CI |
| `test/domain/replay/acceptance.test.mjs` | none | Not ported. It checks quotes in a Markdown page |
| `test/domain/chains/replay.test.mjs` | `dsi-chain/tests/replay.rs` | Translated, with more cases |
| `test/domain/chains/finality.test.mjs` | `dsi-chain/tests/finality.rs` | Translated |
| `test/domain/chains/operations.test.mjs` | `dsi-chain/tests/operations.rs` | Translated |
| `test/domain/chains/recovery.test.mjs` | `dsi-chain/tests/recovery.rs` | Translated |
| `test/domain/chains/source.test.mjs` | `dsi-chain/tests/source.rs` | Translated |
| `test/domain/chains/tapes.mjs` | `dsi-chain/examples/workload.rs`, `dsi-replay/examples/ledger_load.rs` | Replaced by a generator with the same digest of all messages |
| `test/domain/replay/refusals.test.mjs` | `a_refusal_names_its_reason_and_never_repeats_the_input` in `dsi-chain`, and the same check in the tests of the other crates | Translated for this crate |
| `test/domain/replay/performance.mjs`, `workload.mjs` | `dsi-chain/examples/workload.rs`, `dsi-replay/examples/ledger_load.rs` | Replaced. The parts for lending and risk are measured in their crates |
| `test/domain/chains/upstream/` | none | **Kept outside Rust**, by a decision of the owner on 2026-12-27. It runs the website's own JavaScript interface against the source adapter, and a Rust crate cannot implement that interface. The three files stay where they are. They test the old adapter, not `dsi-chain`, so they need another home before the old adapter is removed |

## Differences from the legacy code

Each one is a refusal where the old code accepted or lost something.

| Input | Legacy | Rust |
|---|---|---|
| A whole number beyond 2^53 - 1 in canonical JSON | Rounded in silence when parsed | Refused (`number_not_canonical`) |
| A `reason`, `licence`, `owner` or `upstream_group` that is not text | Kept | The item is refused (`bad_*`) |
| A malformed chain reference | Kept | The item is refused (`bad_chain_ref`) |
| One item with a number that cannot be written in canonical form | Not possible after parsing | That item goes to the dead list. The page goes on |
| A header whose parent is itself | Accepted | Refused (`parent_position_mismatch`) |
| A repeated header with another parent position or another amount of work | The first one was kept in silence | Refused (`header_contradiction`) |
| A log item without an account | Kept under the name `undefined` | Refused at once (`bad_logs`) |
| A change of balance that is not a number, or an empty log item | Stops with a plain language error, some of them only when balances are read | Refused at once (`bad_logs`) |
| An empty hash | Accepted in some messages | Refused (`bad_hash`) |
| A change of balance written as `+5`, `05` or `-0` | Accepted | Refused (`bad_logs`) |
| Work above 2^95 for one block | Accepted | Refused |
| A range of logs from a high position to a lower one | An empty list | Refused (`bad_range`) |
| An unknown field in an origin message | Ignored | Refused (`unknown_field`) |
| A number at the edge of 64 bits, such as a slot of 2^63 - 1 | Rounded, because it has no exact form | Refused, or answered without an overflow |
| More records than the caller allows | Not limited | Refused (`capacity_reached`). What is held still answers |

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
| 12,000 random chain tapes (seeds 21 and 22) against the legacy code, with the code of this change | Every refusal, state and digest is the same |
| 28,000 more tapes (seeds 2, 3, 4 and 9), with an earlier state of the code | The same |
| 219,377 messages for five networks with 20,000 blocks each, in order and mixed, with 9 to 12 restarts | The digest of the final state is always `261e3f462bfdab559188259118ce753ab23e425a26fd13aec69fa21e268fb26f`, as with the legacy code |

The machine had 4 cores and was not idle. The peak includes a second ledger for the cancelled run. Use the ratio between the two sizes, not the absolute numbers.

## Mutation run

`cargo-mutants` 27.1.0 first changed `dsi-chain` in 799 places. Tests caught 716 changes, 3 ran into the time limit, 51 did not build, and 29 were not caught. Those 29 led to new tests, simpler functions and one more check of a saved state. One gap was serious: no test changed the content of a saved state and left the recorded digest in front of it. The code refused such a state already, and a test now says so.

A second run changed only the functions that had gaps or that were edited: 378 changes, 356 caught, 6 ran into the time limit, 12 did not build, and 4 were not caught. Two of the four, one bound in `Replay::follow` and one in `completeness`, give the same result in every case. The other two were gaps, in the record limit of a fleet and in the end of a range of slots. Both have a test now. A third run of those two functions made 39 changes: 35 caught, 3 did not build, and 1 was not caught. That one gives the same result in every case, because a slot that a block names as its parent and that is not held becomes a gap afterwards. The rest of the crate was not run again.

While the gaps were closed, a new test with numbers at the edges of 64 bits found five overflows that stopped the process. They are fixed, and `tests/extremes.rs` guards them.

## Measurements of `dsi-chain`

One network, header and logs and head for each block, 4 cores, release build, `workload apply BLOCKS`.

| Measure | 50,000 blocks | 100,000 blocks | 200,000 blocks | Legacy, 100,000 blocks |
|---|---|---|---|---|
| Messages per second | 996,438 | 948,532 | 860,796 | 51,267 |
| Time of one message, p50 and p95 | 0.80 and 1.63 µs | 0.84 and 1.70 µs | 0.91 and 1.91 µs | 1.17 and 150 µs |
| A refused message, p50 and p95 | 0.18 and 0.20 µs | 0.19 and 0.20 µs | 0.18 and 0.22 µs | not measured |
| A reorganization of 64 blocks, p50 and p95 | 15.9 and 26.0 µs | 20.8 and 26.8 µs | 21.1 and 28.4 µs | not measured |
| Save and restore | 18 and 73 ms | 39 and 170 ms | 87 and 389 ms | save 1,167 ms |
| Peak memory of the process, with the input | 263 MB | 522 MB | 1,089 MB | 443 MB |

The input is held in memory as JSON and takes most of the peak: 395 MB of 426 MB before the checkpoint at 100,000 blocks. The legacy figure is for the same tape on the same machine, but at another time.

## Limits

- Every message is recorded or synthetic. No provider is contacted, and no network is admitted to production by this crate.
- The replay holds every record in memory up to its limit. It does not write to disk by itself.
- `tapes.v1.jsonl` was made with the legacy code, so it proves agreement and not correctness.
