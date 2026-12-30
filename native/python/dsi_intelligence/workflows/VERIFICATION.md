# Workflow verification

The follow-up builds on PR #346 at `b2c68c1c0994ce332485df2dbef187035c3980dd`. Its main parent,
`f3f0f17357686b03d8c7d05cbed56c7d9168c20d`, already includes the registered workflow and the streaming bundle
reader. The follow-up connects the historical resolver to the operator path and hardens the evidence checked during replay.

## Rehearsal

Use the locked Python environment from `native/python`. Set `DSI_AUTHORITY_BIN`, `DSI_DOMAIN_TOOLS_BIN` and
`DSI_ANOMALY_BIN` to the built Rust programs, and `DSI_ENGINEERING_BIN` to the built Go program.

```bash
uv run --locked pytest tests/workflows tests/datasets tests/knowledge tests/domain_tools tests/platform_contract
uv run --locked python -m tests.workflows.bench_bundle
```

The public fixtures are invented. The historical workflow uses signed fixture releases, a test authenticator and a
deterministic-client stand-in. The installed workflow tests separately exercise native calculation, retrieval and the
Rust authority. The model tests use a supervised local stand-in. The fixture signs task-specific evaluator receipts
for financial reasoning and deterministic tools. The catalogue still identifies the served artifacts as synthetic.

The base reproduced the missing operator path, a calculation after withdrawal, disclosure in a denied request, an
unhandled allocation failure and a historical call that omitted its chain. The base model fixture also failed at
`evidence_of_other_capability`. The repaired fixture supplies both capabilities and keeps the catalogue digests intact.

The regression cases cover changed manifests and approvals, missing or withdrawn evidence, denial between tool calls,
an unavailable rights provider, provider recovery after denial, unrelated reports, changed parsed answers and model
receipt fields, malformed bundles, and resource exhaustion. The memory regression sets a Linux address-space limit
16 MiB above the process's existing allocation. Four threads verify a 64 MiB cohort concurrently. The full-reader API
returns `bundle_memory_exhausted` under that limit.

The broader native run recorded 487 passes and 14 legacy-reference skips with the installed Rust and Go programs.
A separate knowledge run with the legacy reference passed all 24 cases, including the skipped parity checks.
The ordered replay, exact chain, and recovering-provider regressions passed in a separate three-case run.
The migration guard and all 87 migration tests passed.

## Bundle I/O

The fixture stores a cohort and a calculator output of the listed size each. Every read verifies all files. The
readers keep only the report in status mode. The p95 is sampled with three repetitions per worker process and depends
on host load.

| Cohort size | Readers | Bytes read per reader | Traced peak | Status p95 |
|---:|---:|---:|---:|---:|
| 1 MiB | 1 | 2,098,068 | 0.15 MiB | 58 ms |
| 1 MiB | 4 | 2,098,068 | 0.51 MiB | 48 ms |
| 16 MiB | 1 | 33,555,350 | 0.15 MiB | 119 ms |
| 16 MiB | 4 | 33,555,350 | 0.58 MiB | 210 ms |
| 64 MiB | 1 | 134,218,646 | 0.15 MiB | 142 ms |
| 64 MiB | 4 | 134,218,646 | 0.58 MiB | 381 ms |

At 64 MiB and four readers, replay and publisher selections each retained roughly 256 MiB of payload. A full read
retained 512 MiB. All modes read 134,218,646 bytes per reader. These are measurements of the existing streaming path
with the added canonical-manifest and resource-failure checks.

## Dependencies and release scope

The worktree rehearsals pin Session 04's authority PR #403, Session 08's dataset PR #411, and Session 19's registry PR
#419. The authority stack's signed synthetic-use checks pass and its dataset permit refuses historical execution.
The model stack verifies the artefact identities without changing documents to bypass identity checks.

The pinned website audit compared `d740b7258cf955ba16dcd1bbd9726634cf62a8a4` with
`43438c2c51ea93baa4f95e34c45d653a8e134fe1`. The website release-manifest contract changed. This rehearsal uses
the model repository's own signed release and process contracts.

No licensed cohort or authorized model weights were supplied. A real historical deployment needs a trusted provider
with purpose-specific, current standing. Review and verification on main remain required. Removing the historical
provider disables private execution and replay.
