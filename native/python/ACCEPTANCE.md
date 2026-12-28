# Acceptance record for the Python runtime

What was checked on `main` for [#117](https://github.com/DeFiScoring/model/issues/117), [#118](https://github.com/DeFiScoring/model/issues/118), [#119](https://github.com/DeFiScoring/model/issues/119) and [#120](https://github.com/DeFiScoring/model/issues/120), and what is missing. **No issue here is ready to close.** The author of the code wrote this record, all evidence is synthetic, and each issue asks for an independent review.

The research issues #5 to #30 have [a record of their own](dsi_intelligence/intake/catalog/ACCEPTANCE.md).

## What was run

| Item | Value |
|---|---|
| Runtime | `main` at `208f1bc78b24f5260cfcce37f12fbb4c8eef2e2f`, 27 December 2026 |
| JavaScript reference | `315d506` |
| Rust and Go programs | `dsi-authority` and `dsi-engineering`, built from the same `main` |
| Environment | Python 3.13.18, Linux x86-64, 4 cores. SHA-256 of `uv.lock`: `9daa8f60972a32bb86cdf761f6543553e3ee50e75e116d45ecd6103b4e5bd10e` |

| Command, in `native/python` | Passed | Failed | Skipped |
|---|---|---|---|
| `DSI_AUTHORITY_BIN=… DSI_LEGACY_REPO=… DSI_WEBSITE_REPO=… uv run pytest` | 1,297 | 0 | 0 |
| `DSI_AUTHORITY_BIN=… DSI_ENGINEERING_BIN=… uv run pytest` | 1,137 | 0 | 160, which need the JavaScript reference |
| `uv sync --locked --no-dev` and `dsi-intelligence help` from an exported copy, without Node on the path | Works | | |

CI ran the suite without the three programs, on Python 3.12 and 3.13. The runs above were local.

## The criteria

| Issue | Criterion | State | Evidence or gap |
|---|---|---|---|
| #117 | Parity with 95 tabs and invalid input | Met with synthetic data | `tests/catalog`, `tests/intake`, `tests/knowledge`, `tests/protocols` |
| #117 | Real inventory | **Blocked** | No approved export is available |
| #117 | A revoked lineage is invisible, authority checks fail closed | Met with synthetic data | `tests/knowledge/test_release.py`, `tests/approvals` with the real Rust program |
| #118 | Quality, abstention, citations and revocation on development cases | Compared | The same rows as the reference. 4 of 11 unanswerable questions of the last unseen set still get an answer, see [retrieval](dsi_intelligence/retrieval/README.md) |
| #118 | No held-out item appears | Met by name and by exclusion list | `evaluation-paths.v1.json`, which Go and Rust are tested with too. A renamed copy needs the list of the evaluation owner |
| #119 | Model identity, and stub and real proof apart | Met | `synthetic` in each run record. It says that the script in this package answered, so `false` is no proof of a real model |
| #119 | Typed failures, denial, cancellation, no transfer of private data | Met | `tests/inference`, `tests/routing`, `tests/approvals/test_hosted_gate.py`. Hosted inference is off |
| #119 | Speed and quality of a real model | **Not run** | No model is approved |
| #120 | Clean install, no Node, bad requests refused, unavailable parts named | Met | `tests/entrypoints`, the run above, and the smoke test of the wheel in CI |
| All | Each legacy file and test has a counterpart | Met for the 135 files to port. One was retired, because the reference removed it too | `legacy_map.json` beside each group of tests, and `migration/parity/` |
| All | Independent review | **Missing** | Every `review` in `migration/parity/` is empty |

## Decisions for the owner

- A claim that only repeats its source also needs a reader here. The reference does not ask for that. `LITERAL_NEEDS_READER` in `assistant` switches it off.
- The store keeps no file name, as in the reference. So for a direct import, the mark of the importer is the only guard by name against evaluation files.

## Time and memory at a fixed and at doubled load

One shared machine, synthetic data. No issue sets a limit, and none is claimed.

| Part | Load | Time | At twice the load |
|---|---|---|---|
| Import, parser in the same process | 100 files, 1.3 MB unpacked | 386 ms | 792 ms |
| View of a release | 200 records | 38 ms | 77 ms |
| Graph view | 2,401 relations | 69 ms | 142 ms |
| Memory lookup | 200 entries | 17 ms | 35 ms |
| Difference of two snapshots | 1,000 sources | 34 ms | 68 ms |

| Model gateway, 4 requests at once | Requests | Answers p50 / p95 | Failures p95 | Cancelled p95 | Requests per second | Peak memory |
|---|---|---|---|---|---|---|
| Script in the process | 500 | 2.1 / 3.8 ms | 2.5 ms | 5.7 ms | 1,488 | 41 MB |
| Script in the process | 1,000 | 2.1 / 4.5 ms | 2.6 ms | 5.6 ms | 1,496 | 43 MB |
| Stand-in for a local server | 500 | 4.3 / 4.9 ms | 4.8 ms | 6.5 ms | 898 | 46 MB |
| Stand-in for a local server | 1,000 | 4.3 / 4.9 ms | 5.0 ms | 6.1 ms | 888 | 53 MB |

One request in ten fails and one is cancelled after 5 ms. No model ran, so this is the cost of the gateway only.

Repeat them with `uv run python tests/research/measure.py` and `uv run python tests/inference/measure.py`. Search has its figures in the [retrieval guide](dsi_intelligence/retrieval/README.md#time-and-memory).

## Going back

The stored files have the same form in both versions. `tests/test_moved_stores.py` opens a home that the JavaScript version wrote, and the parity tests compare the bytes that both write. Nobody has tried the way back with a whole home. To go back, stop the Python commands and use the JavaScript ones on the same `DSI_HOME`. Nothing has to be converted. The check of [restored stores](dsi_intelligence/recovery/README.md) is only here: after an import with the JavaScript version it refuses until this package imports again.
