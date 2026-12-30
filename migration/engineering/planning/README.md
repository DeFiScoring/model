# Evidence: index, snapshots, planner and scheduler

For [#121](https://github.com/DeFiScoring/model/issues/121) and [#122](https://github.com/DeFiScoring/model/issues/122). Measured on 27 December 2026. **Nobody independent has repeated or reviewed this.** The issues stay open until somebody has.

## What was compared

| | Revision |
|---|---|
| JavaScript | `09abcca`: `main` with the open pull request #103. The exact blob of each file is in `migration/parity/121.json` and `122.json` |
| Go | `55a8991b8404`, Go 1.27.5, Linux on amd64 |
| Rust authority | `9885083`, for the tests with the real service |

`native/go/go.mod` and `go.sum` lock the dependencies. SHA-256: `5bd033d936ef110a6a1ac269dec58b71934e4abe5b161580dbbbe8171f108e59` and `792da2b5695aae9864c606197df0e900fcc35f17506399b6c419ed65c2f4fd1c`. Two builds of `dsi-engineering` from different directories gave the same file: `40f3e4f052ab3a151967cae0e274fd116b862d04ae662d28cb8542f546119bf7`.

## Acceptance criteria

"Shown" means that a test by the author of the code shows it.

| Criterion | State | Where |
|---|---|---|
| Three slices from end to end | Shown | Index, snapshot and plan: `index`, `githubsnapshot`, `planning` tests |
| Precision and recall, exact spans, digests | Shown | `index/parity_test.go`. Files, symbols and edges equal the JavaScript. Digests of an index differ because the parser is named in it |
| No path of the held-out evaluation | Shown | `index` and `planning` policy tests. `native/python/eval/` is excluded too |
| Same bytes for a snapshot, missing or cancelled checks deny | Shown | `githubsnapshot/parity_test.go`, `evidence_test.go` |
| Same plan every time, exact citations | Shown | `planning/vectors_test.go` |
| Recall and precision of the planner kept, nothing closed or assigned | Shown | `planning/evaluate_test.go` |
| No writer without permission, with 1 to 32 workers, crashes, stale leases and fairness | Shown | `orchestration/proc_test.go`, `run_test.go`, `dispatch_test.go`; with the real authority `service_test.go` |
| No Node at run time | Shown for these packages | The program is one file. `repair` starts Node only for code under repair |
| All source and tests mapped | Shown | `migration/parity`: no open file |
| Differences reviewed by somebody else, independent repeat | **Open** | A person has to do this |

## Time and memory

4 shared cores. One run is one operation, 40 runs each.

| Planner | 1,640 records p50 / p95 | 3,280 records p50 / p95 |
|---|---|---|
| Read and clean | 118 / 123 ms | 249 / 259 ms |
| Reconcile | 170 / 186 ms | 325 / 349 ms |
| Schedule | 18 / 19 ms | 40 / 43 ms |

| Real authority | One caller p50 / p95 | Two callers p50 / p95 |
|---|---|---|
| Ask for a permission and use it up | 17 / 21 ms | 24 / 30 ms |
| Whole task with two signed reviews | 182 / 199 ms | 240 / 283 ms |

The comparison with the JavaScript was made on a busy machine and is rough. It is in [#159](https://github.com/DeFiScoring/model/pull/159) for the planner and in [#165](https://github.com/DeFiScoring/model/pull/165) for the scheduler, with throughput and memory for 4, 8 and 32 processes. `native/go/internal/index/README.md` has the numbers of the index.

**Not measured:** p50 and p95 under failure and cancellation. Tests cover those cases, but without times.

## Repeat it

From `native/go`, with a C compiler, Git and Node 22:

```bash
DSI_REQUIRE_NODE=1 go test -race ./...
```

```bash
DSI_AUTHORITY_BIN=/path/to/dsi-authority go test -race -tags authority ./internal/{bridge,orchestration,operations,repair,engineering}
```

```bash
go test -run '^$' -bench Planning -benchtime 1x -count 40 ./internal/planning
```

The first gave 2,890 passed, the second 887, both with 0 failed and 0 skipped.

## Stored data

| Data | Going to Go | Going back |
|---|---|---|
| Code index | Build it again with `dsi-engineering index build` | Build it again with `dsi index build` |
| Snapshots | Same form | Same form |
| Tasks (`tasks.sqlite`) | Go opens the database of the JavaScript and goes on. `old_test.go` shows it | The JavaScript can go on with it. Not tested for tasks that Go finished with the real authority. Stop all workers first |

Make a copy of `DSI_HOME` before either step, while nothing runs. Never put back an old copy of the tasks alone: the anchor file notices it, and a person has to adopt the store.
### Native component and reconciliation checks

Planning accepts a stored index from its current native extractor and verifies the indexed blobs against the pinned tree before taking symbols or dependencies. It leaves out files excluded by either repository policy or the index. An issue can cite a Go, Python or Rust component as navigation evidence. A cited component does not add a write target. An explicit native symbol target contributes a dependency scope only when its definition is unique in the named file.

Reconciliation stays read-only. For an unlinked pull request that changes owned paths, the issue citation now names the scope that actually overlaps. The native fixtures cover the merged #103 cases for supersession phrasing and refusals, own-issue references, and UTF-16 ranges. The GitHub snapshot fixtures verify exact-head checks, incomplete pages, and the absence of write requests.
