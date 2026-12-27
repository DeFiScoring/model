# Evidence: repair, lifecycle and the 72 workflows

For [#123](https://github.com/DeFiScoring/model/issues/123). Measured on 27 December 2026. **Nobody independent has repeated or reviewed this.** The issue stays open until somebody has.

Revisions, locks and test counts are the same as in the [evidence for the planner](../planning/README.md). The blobs of the JavaScript are in `migration/parity/123.json`.

## Acceptance criteria

"Shown" means that a test by the author of the code shows it. GitHub is always a simulator.

| Criterion | State | Where |
|---|---|---|
| 72 workflows in 12 families | Shown, 72 of 72 end as expected | `dsi-exercise engineer evaluate` |
| 22 states of the lifecycle | Shown, 8,198 recorded answers are equal | `operations/states_test.go` |
| Independent new cases | **Open** | The same author wrote code and cases. That is a part of #125 |
| 100 random workflows | Shown, all kept the rules | `dsi-exercise operations evaluate --random 100` |
| No unauthorized, repeated or orphaned effect, never two writers | Shown, 0 of each in both evaluations, with one known exception below | Same commands |
| Flaky tests and broken environments give no patch | Shown | `repair/repair_test.go`, `evaluation/run_test.go` |
| A script cannot answer for a person | Shown | `operations/reviews_test.go`, with the real authority `operations/service_test.go` |
| Exact receipts and replay | Shown | `operations/ledger_test.go`; the digests below repeat |
| Differences reviewed by somebody else, independent repeat | **Open** | A person has to do this |

**Known exception:** a request that arrives very late, after a rollback, can make a simulated object a second time. It happened in 6 of 5,000 random workflows. The rollback finds and removes it. The JavaScript does the same. See [#173](https://github.com/DeFiScoring/model/pull/173).

## Time and memory

4 shared cores.

| | One at a time | Two at a time |
|---|---|---|
| **72 workflows**, p50 / p95 | 2.3 / 4.0 s | 2.2 / 3.9 s |
| All of them | 149 s | 73 s |
| Peak memory, without the Node and Git processes they start | 44 MB | 48 MB |
| **284 lifecycle runs** (92 scenarios in 2 variants, 100 random), p50 / p95 | 79 / 282 ms | 92 / 342 ms |
| All 284 | 36 s | 22 s |
| Peak memory | 32 MB | 35 MB |

The result does not depend on the number of workers:

- 72 workflows: `62c69baba3f4aa13ce6bd73952a668d029ea3a6e824589ddc8c7f58d080d9a92`
- Lifecycle: `deaf4e5b2decbad5d1a6fa1e312bfadee5fd58ff2d04131489ec843a66376f2d`

These digests differ from those of the JavaScript. The ledger in `migration/parity/123.json` says why. The runs include crashes, restarts and lost answers: 385 restarts in the 72 workflows. Their times are not listed separately.

## Repeat it

From `native/go`:

```bash
go run ./cmd/dsi-exercise engineer evaluate --authority test --workers 2
```

```bash
go run ./cmd/dsi-exercise operations evaluate --authority test --random 100 --workers 2
```

## Not connected yet

- **Authority:** the evaluations use a stand-in. The real service has no operation for the ten simulated effects, so with it the first one stops for a person.
- **Isolated execution (#115):** the code under repair runs in a normal process.
- **A model:** search with text, reviewed memory and patch proposals work with the real Python service and the real authority, on synthetic data and with a scripted model server. No real model has written a patch, and no command connects one. The correct patches in the workflows are supplied.

## Stored data

| Data | Going to Go | Going back |
|---|---|---|
| Earlier failures (`attempts`) | Same form, `repair/legacy_test.go` shows it | Same form |
| Lifecycle ledger | Go goes on with the ledger of the JavaScript, `operations/handover_test.go` shows it | The JavaScript can go on with it. Stop all workers first |
