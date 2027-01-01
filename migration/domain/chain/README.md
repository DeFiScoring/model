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

## Historical replay and source comparison refresh

This refresh starts from model `f3f0f17357686b03d8c7d05cbed56c7d9168c20d` and reads website Git objects at `43438c2c51ea93baa4f95e34c45d653a8e134fe1`. [Website adapter and policy inputs](website-chain-lock.json)

| Network | Evidence used for recorded finality | Website production policy |
|---|---|---|
| Ethereum | Canonical checkpoint tag. The safe head has weaker standing | Candidate-only, fixture |
| Optimism | Posted batch anchored to canonical Ethereum. L1 status limits L2 status | Blocked |
| Arbitrum One | Nitro batch anchored to canonical Ethereum | Blocked |
| Base | OP Stack batch anchored to canonical Ethereum | Blocked |
| Polygon PoS | Canonical milestone and at least two thirds of the eligible vote power | Blocked |
| BNB Smart Chain | A justified block and direct justified child, with an explicit depth policy for fallback | Blocked |
| Avalanche C-Chain | Last accepted block. The applicable regime tracks execution and settlement separately | Blocked |
| Solana | Rooted slots or the epoch-specific stake certificate. A skipped slot requires a linked successor | Blocked |
| Bitcoin | Most-work chain and optional confirmation depth | Blocked |

The other 16 entries in the website production record are blocked under the same policy. The Rust replay explicitly refuses those networks. The product adapter interface now includes code, storage and fee operations. The replay source offers identity, head, block and log reads and reports the other operations as unsupported. The updated kit passed 380 checks across 20 stages, and all 97 independent replay questions matched. The nine decisions agreed at revision `2026-12-23.1`. The product evidence store and ingestion adapter also changed. The new chain-state adapter is outside this offline replay, and the locked tests of the upstream ingestion contract retain their original scope. [Website decision record](https://github.com/DeFiScoring/website/blob/43438c2c51ea93baa4f95e34c45d653a8e134fe1/docs/decisions/cloudflare-network-admission.json)

Unknown upstreams still surface conflicting reports. A quorum counts declared upstreams only. Duplicated L2 batch evidence is idempotent and contradictory batches yield `unknown` in either order. Impossible vote shares and a Bitcoin tip below the requested block cannot establish finality or depth. At a record boundary, a new over-budget message is refused before it adds hashes or log entries. A canonical change whose incident cannot fit halts with `capacity_reached`.

The refresh was repeated at website `cd2ae32530765360e5ebe5626f2a2e4c8bad7a59` using the `session21-current` lock. The conformance kit, adapter interface and admission record retain their earlier digests. A range report now refuses a nonconsecutive parent on a height-based chain or conflicting coordinates for a given hash. An indexer event that names another chain is refused. A row attributed to the wrong block stays orphaned and cannot hide a missing canonical event.

Checkpoint version 1 and canonical bytes for valid fixtures are preserved. Restore checks graph links, work, finality position, orphan standing and log ordering as well as the independently stored digest. An intact checkpoint that exactly fills its record budget can be reopened. An ingestion retry binds its stream and cursor, and a cursor beyond the frozen page count is corrupt. The as-of cache checks the reading and its version before returning it, and refuses a cutoff after the supplied clock time. The ledger keeps the previous complete cohort and exposes its age and retraction count after a partial run. Current claims must pass the canonical-support check.

### Reproduction

From the repository root, with the locked Rust toolchain, Node 22 and the evaluator's pinned Python interpreter installed:

```bash
cd native/rust
cargo test --locked --offline -p dsi-chain -p dsi-replay
cargo clippy --locked --offline -p dsi-chain -p dsi-replay --all-targets -- -D warnings
cargo build --locked --offline --release -p dsi-chain -p dsi-replay --examples
target/release/examples/source_options
target/release/examples/workload apply 100000
target/release/examples/workload apply 200000
target/release/examples/workload mixed 20000 21
target/release/examples/workload mixed 40000 21
target/release/examples/ledger_load 50000
target/release/examples/ledger_load 100000
cd ../..
```

To repeat the website comparison, set `DSI_WEBSITE_REPO` to a local repository containing the pinned website commit and run from the model root:

```bash
export DSI_CHAIN_PROGRAM="$PWD/native/rust/target/release/examples/source_answers"
export DSI_CHAIN_PROGRAM_SHA256=$(sha256sum "$DSI_CHAIN_PROGRAM" | cut -d ' ' -f 1)
PYTHONPATH=native/python/eval python3 - <<'PY'
from os import environ
from pathlib import Path
from unittest.mock import patch

from dsi_eval.core.canonical import canonical, loads
from dsi_eval.coverage import chain
from dsi_eval.coverage.program import named

lock = loads(Path('migration/domain/chain/website-chain-lock.json').read_bytes())
program = named('chain', environ, chain.PROGRAM, chain.DIGEST)
with patch.object(chain, 'load_lock', return_value=lock):
    report = chain.compare(environ['DSI_WEBSITE_REPO'], program, revision='session21-current')
print(canonical(report))
raise SystemExit(bool(chain.problems(report)))
PY
```

The fixture answer digest is `4d8a0d425a492f586f142e177d674856e47cb9136380e1c6f034408de2505b40`. The comparison report for the final release binary has digest `7022dcbb801d1cbd5c13cdd6cddddaa6e7b092a80969e911022786fad14ad881` and includes that binary's hash. The Rust run passed 143 tests with zero failures and zero skips. Clippy passed. To roll back, revert the refresh and keep the last independently recorded checkpoint. Re-run the frozen vectors before any cutover.

### Replay measurements

Three paired release-mode runs on Linux with Rust 1.97.0 and a four-core cgroup quota. The columns show the base and candidate medians for elapsed time and rate and the largest process RSS in those runs. Other tests shared the host, so the timings describe this run and cannot establish a capacity or speedup claim. The final cursor guard is outside these measured paths. The final release binaries also repeated the workloads.

| Workload | Base rate/s | Candidate rate/s | Candidate timing | Base / candidate peak RSS |
|---|---:|---:|---:|---:|
| Apply, 100,000 blocks | 291,419 | 486,491 | 1.35 / 2.85 µs per message | 521.4 / 521.7 MiB |
| Apply, 200,000 blocks | 246,358 | 328,721 | 1.44 / 2.96 µs per message | 1095.8 / 1043.2 MiB |
| Mixed, 100,000 blocks and 9 restarts | 31,229 | 28,826 | 7.61 s median replay | 456.8 / 464.4 MiB |
| Mixed, 200,000 blocks and 12 restarts | 20,533 | 18,914 | 23.19 s median replay | 913.9 / 916.0 MiB |
| Ingestion, 50,000 facts | 27,658 | 43,613 | 235 / 657 µs per page | 133.5 / 133.4 MiB |
| Ingestion, 100,000 facts | 35,407 | 39,668 | 256 / 696 µs per page | 265.1 / 265.1 MiB |

For the apply workloads the candidate refusal p95 was 0.32 µs at both sizes. A 64-block rewind p95 was 147 µs and 70 µs. Median restore was 710 ms and 1,053 ms on the candidate, compared with 524 ms and 885 ms on base. Restore now checks the full saved graph, including branch headers that could become canonical later. Mixed runs were slower in these samples. Each apply run asserted exact equivalence after cancellation and restore. The ingestion example separately compared a cancelled and resumed crawl to the full crawl.

| Workload | Digest on both revisions |
|---|---|
| Mixed, 100,000 blocks | `261e3f462bfdab559188259118ce753ab23e425a26fd13aec69fa21e268fb26f` |
| Mixed, 200,000 blocks | `8443f8eb658bc1587a1f1b9aa5f576172bd7e33d8cba86c2ae8392e304bf5c96` |
| Ingestion, 50,000 facts | `51b22390df3401e327cd97090282a0e663e0d02dc492ccf5ff168dfeb15685c5` |
| Ingestion, 100,000 facts | `53b56d28e8ae3ae2d4f8211058863b2f956b13d00fc6f39b3a3ada1c5455ca68` |

### Source options

`source_options` emits the same seven structural checks for a full node, archive node, remote RPC, derived indexer and hybrid. Its comparison digest is `f65e7d2143aa77da3ed07ad178bdd4ccd4494435ee7820d6a5fec86b478d7086`. The report records which dated inputs are needed for egress, restore, permitted use and monthly cost. A source must demonstrate retained ranges and hash-pinned backfill. EVM state or receipt proofs require a separately trusted header. An indexer can direct a search, while canonical source evidence establishes completeness. Compare identical historical ranges, recovery checkpoints, request volumes and retention terms before considering any source change. No device, service or plan was measured. [Published client and service requirements](../../../src/domain/chains/REQUIREMENTS.md)

## Chain evidence integrity

The offline product comparison also covers the current website revision `cd821fb9096277e89e23ac33828ae7b0aafe2206` under `session05-current` in [the website chain lock](website-chain-lock.json). The conformance kit, adapter interface and admission record have the same object content as the preceding lock. The 25-entry adoption record lists one candidate-only network, Ethereum, and 24 blocked networks. The Rust profiles represent nine networks for recorded replay. The remaining 16 are outside the Rust replay's supported set. Use the existing source comparison above with `revision='session05-current'`.

A Solana parent link can establish skipped slots only between two adjacent blocks on the same branch. A held block inside that interval makes the batch contradictory and prevents a completeness answer. The tests cover out-of-order input, a conflicting claimed parent, a valid skip, and independently counted missing, pruned and header-only positions. For provider comparisons, a shared ancestor identifies a position of agreement. A lag verdict additionally requires the independent quorum at each lower head and a corroborating report from a provider with a higher head. The higher head itself requires its own independent evidence. A reported finalized position beyond the same provider's head is refused.

Replay continuation uses the existing checkpoint bytes and the existing domain evidence list. Cite an observed entry with the checkpoint digest, network, capture time and when it was known. The replay rejects retained header or log timestamps beyond that capture. The outer evidence cutoff provides standing for head and finality marks that lack individual timestamps. A consuming service needs authenticated source evidence for the checkpoint; the digest and a caller-supplied timestamp alone do not authenticate the source. Real-data replay requires rights-reviewed, dated source material and a current admitted release.

The installed Python client can pass that evidence through the existing `Evidence` and `domain_call` interfaces. The regression uses the real local Rust domain-tool and authority processes over a synthetic cohort. The ported replay vectors still compare a one-shot replay with a two-part replay and check the same projection and checkpoint digests.

### Session 05 replay measurements

Run the release `workload` example with `replay 20000 21`, `mixed 20000 21`, `replay 40000 21` and `mixed 40000 21`. Compare its `digest` across ordered and mixed feeds. The same workloads were measured before and after the chain changes. The compiler and legacy tests shared the four-core environment during the measurements.

| Mixed replay across five synthetic networks | Restarts | Candidate recorded messages per second | Base / candidate elapsed | Base / candidate peak RSS |
|---|---:|---:|---:|---:|
| 219,377 messages | 9 | 29,026 | 7.13 / 7.56 s | 464 / 460 MiB |
| 438,689 messages | 12 | 8,136 | 47.22 / 53.92 s | 915 / 916 MiB |

Ordered and mixed replay produced the same digest on both binaries at each load. The digests were `261e3f462bfdab559188259118ce753ab23e425a26fd13aec69fa21e268fb26f` and `8443f8eb658bc1587a1f1b9aa5f576172bd7e33d8cba86c2ae8392e304bf5c96`. The Ethereum `apply` workloads at 100,000 and 200,000 blocks checked cancellation and restoration and processed 188,018 and 113,610 messages per second. Peak RSS was 521 and 1,042 MiB, and the per-message p95 latencies were 2.994 and 2.955 µs. These synthetic timings do not establish capacity for an admitted source.

The current website run completed 380 conformance checks, answered 97 independent replay questions without differences and matched all nine product decisions. Its replay answer digest was `4d8a0d425a492f586f142e177d674856e47cb9136380e1c6f034408de2505b40`.
