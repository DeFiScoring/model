# Native repair rehearsal

[Issue #395](https://github.com/DeFiScoring/model/issues/395) extends the Go repair worker for [#17](https://github.com/DeFiScoring/model/issues/17) and [#123](https://github.com/DeFiScoring/model/issues/123). The new entry point is `NativeRehearsal.Run` inside the scheduler’s `Steps.Work` callback. The existing `repair` CLI continues to reproduce historical Node fixtures.

Pass a host-approved `NativePlan`, the synthetic repository’s Git object store, the worktree manager, and a host-configured `dsi-isolation serve` process. The plan pins the exact `example/…` repository and full commit, package directory and name, individual test IDs and test source digests, and the authority-registered runner digest and executable versions. The task must have read scope for every test and write scope for every changed file. Pass a supplied candidate as replacement text for existing source files. Keep the plan and the regression fixtures under independent control.

The worker confirms the active scheduler lease and the runner before checking the pinned test tools. It runs the selected test twice in fresh control replicas and compares the failure signatures. It also runs neighboring tests on the control. Only a reproducible assertion leads to staging a candidate. The same test and neighbors must then pass. The worker applies just the bounded source changes in a leased Go replica. The Rust service discards each test replica and its writes before returning. The Go replica is removed on return. The report binds the plan, commit, test and tree digests to the candidate patch digest and records bounded usage when available. It retains digests of the test streams and assertion text. Raw diagnostics stay inside the runner call.

| Finding | Outcome |
|---|---|
| Different control statuses or assertion signatures | `nondeterministic` |
| Both controls pass | `not_reproduced` |
| A tool or dependency cannot start or import | `missing_dependency` |
| Compilation, collection, a non-assertion error, or absence of the selected test result | `environment` |
| Wall deadline or sandbox wall limit | `timeout` |
| CPU, memory, or output limit | `resource_limit` |
| Wrong pin, stale lease, unsafe path, or denied change | `policy_denied` |
| No runner, failed isolation setup, or mismatched receipt | `isolation_unavailable` |
| Existing neighbor fails or candidate introduces an assertion failure | `unrelated_failure` or `candidate_failed` |
| Runner cannot clean up or Go cannot remove its replica | `cleanup_failed` |

A corrected regression is evidence for a reviewer. Independent review, signed authorization, and lifecycle decisions follow the existing scheduler gates. Test output comes from processes that execute candidate code, so review the actual diff and reproduce the test independently. To roll back a rehearsal, discard its proposed patch and rerun the pinned control. If cleanup is interrupted, reconcile expired Go worktrees with the scheduler sweep and use the Rust runner’s recovery sweep before another job.

## Fixture limits

- Pytest selects a single function in a direct `tests/test_*.py` file. The adapter disables local configuration, conftest loading, automatic plugin loading, and the cache provider. The fixture package must be importable by the pinned runner without installation.
- Cargo selects an exact integration test in a direct `tests/*.rs` file. A fixture uses the standalone, dependency-free 2024 manifest with `build = false` and an empty `[workspace]` table, plus its frozen version 4 lockfile. Tests run locked and offline. The adapter refuses build scripts, project Cargo configuration, and prepopulated build caches.
- All repository executions use the leased Rust service protocol. The test job caps wall time at 15 seconds, CPU time at 12 seconds, memory at 512 MiB, processes at 32, output at 32 KiB per stream, and each file and scratch space at 32 MiB. The Rust runner also caps the workspace at 256 MiB and 60,000 entries. The Go scheduler can impose a shorter overall deadline. Native snapshots of the real model repository need a separate admission review.

## Reproduce

From `native/go`, use the pinned toolchains and existing dependency cache.

```bash
go test ./internal/orchestration/... ./internal/engineering/... ./internal/repair ./internal/worktree
go test -race ./internal/repair -run '^TestNative(RehearsalBoundaries|ResultClassification|RustBuildDeniedBeforeDispatch)$'
```

Run the authored Python and Rust fixtures with installed Python 3.12.14, pytest 9.0.3, and Cargo and rustc 1.97.0. Each dispatch starts with an empty fixture replica and build cache. This test substitutes the isolation service with an in-process adapter and measures child-process resource usage. It leaves the source Git checkout unchanged and checks that every replica was removed.

```bash
export DSI_REPAIR_TEST_PYTHON=/absolute/path/to/venv/bin/python
export DSI_REPAIR_TEST_CARGO="$(rustup which cargo)"
export DSI_REPAIR_TEST_RUSTC="$(rustup which rustc)"
GOPROXY=off GOSUMDB=off go test -v ./internal/repair -run '^TestNativeInstalledRehearsal$' -count=2
```

Session 05 owns the disposable Linux host and native image. PRs [#404](https://github.com/DeFiScoring/model/pull/404) and [#405](https://github.com/DeFiScoring/model/pull/405) cover the underlying isolation and lease work. Use the same registered runner digest when probing and serving the image. The tagged integration test uses `DSI_AUTHORITY_BIN`, `DSI_ISOLATION_BIN`, `DSI_ISOLATION_DIGEST`, and the root-owned program paths `DSI_REPAIR_JAIL_PYTHON`, `DSI_REPAIR_JAIL_CARGO`, `DSI_REPAIR_JAIL_RUSTC`, and `DSI_REPAIR_JAIL_CC`. The current stock image carries executables and their loader libraries. The Python standard library and pytest, Rust sysroot, and linker support files still need an operator-reviewed image packaging path unless the installed programs are self-contained. Run the following on the disposable host after provisioning those components.

```bash
go test -tags authority,isolation ./internal/repair -run '^TestNativeRegisteredJail$' -v
```
