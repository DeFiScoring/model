# Platform verification

The patch is stacked on PR #384 at `3ba4da8d652b07cb61dffc9067870fb32cd33144`. The rehearsal combines it with main
at `f3f0f17357686b03d8c7d05cbed56c7d9168c20d`. On the unmodified combined tree the installed specialist command
returned `source_unreadable` because the ordinary report's bundle reader had acquired a required parameter.
The specialist now uses the workflow bundle port. The rehearsal tree uses the selective reader where available.

The website comparison was read-only. It found 231 changed paths from `d740b7258cf955ba16dcd1bbd9726634cf62a8a4`
to `43438c2c51ea93baa4f95e34c45d653a8e134fe1`. The affected role of the context, release and notice contracts is
documented in the [Cloudflare handoff](CLOUDFLARE.md).

## Reproduce

Use the locked package environments, Node 22.24.0 and CPython 3.12.14. For installed tests, set
`DSI_AUTHORITY_BIN`, `DSI_DOMAIN_TOOLS_BIN` and `DSI_ANOMALY_BIN` to the built Rust programs. The current-main
rehearsal also uses `DSI_ENGINEERING_BIN` from the pinned Go index. The earlier #384 checkout uses its compatible
index fixture.

```bash
cd native/python
uv run --locked pytest tests/workflows tests/platform_contract
DSI_SPECIALIST_MEASURE=30 uv run --locked pytest -s tests/platform_contract/test_specialist.py
cd ../typescript
npm run check
npm run measure
```

The Python and TypeScript tests share the public report and specialist fixtures. The version 1 report schema
has canonical digest `d2a148b1cc3b8a228228f40bce4bca145fcc4a2207f2a02cc9aab88fcf578899`.
The TypeScript reader checks the digest before interpreting the schema. Both readers exercise version drift,
unrecognized fields, changed citations, stale results and request binding.

The installed specialist test stores an invented workflow and calls the existing Python CLI through the
TypeScript process transport. The actual Rust authority and calculator reproduce an amount of `90` in
`reserve_out_raw_units`. A separately rehashed forged amount reaches the calculator and fails receipt
comparison. A replayed partial result exposes an abstention and never projects its amount. A method version
outside the contract is refused before replay.

Two operator processes use different signed scopes over the same fixture store. Each can read its own report
and the alternate account cannot reuse that report identifier through either command. The fixtures refuse
invalid scope and release signatures, expired scope, an outdated notice and a superseded release. A separate
test changes the scope after replay and verifies that the publisher withholds the projection. The transport
checks cancellation before dispatch and process cleanup.

## Test results

- The #384-based workflow and platform run passed 150 tests with the installed Rust programs and the compatible
  index fixture. The combined main rehearsal passed 58 platform tests with the installed Rust and Go programs.
- The TypeScript check passed 40 tests. Migration checks passed with 78 tests on the branch and 87 on the
  combined tree. Ruff, repository lint and ownership passed.
- The repository-wide check recorded 2,650 passes, two failures and 42 skips. The legacy process cleanup and
  resident-memory assertions reproduced on the pinned #384 base.

## Resource measurements

The TypeScript process adapter's existing canonical-command benchmark made 60 calls at concurrency two and
120 at concurrency four. The p50/p95 were 302/547 ms and 347/1,032 ms, with 6 and 9 calls per second and
a 71 MiB client peak RSS. The injected refusal counts were 6 and 12. This measures the local transport on
the shared runner.

The 30 fresh-process public projections measured 1,518 ms p50 and 2,232 ms p95, with a 1,141-byte maximum result
body. The 30 warm account-scoped replays measured 112 ms p50 and 384 ms p95, with a 1,822-byte maximum framed
response. The first request on the persistent peer took 1,191 ms. The two workloads use different modes and
are reported separately. Every fresh child exited and the warm peer exited after end-of-input. The preparation
of releases and workflow bundles is outside these measured requests. All inputs are synthetic.
