# ADR — Rust, Python, Go and TypeScript architecture

Status: owner-directed target, migration pending. Programme #107. Baseline `49567db85ca88c7311200e70c33b6c842ade472b`. This supersedes the Node-first decision in #2 for this repository. Product JavaScript remains outside scope; website access is read-only. The target does not qualify any model or confer operational authority.

## Specialist model priority (27 December 2026)

[The Python-first specialist model portfolio ADR](specialist-model-portfolio.md) and #209 extend this migration: Python owns learned models, feature pipelines, model profiles, inference, research and evaluations; Rust owns deterministic tools, authority and performance-critical computation. Go and TypeScript remain supporting layers. No additional ML framework or native FFI unless measured need justifies it. Continue #107 and #110 to remove legacy JS; no qualification implied.

## Decision and rationale

Use Rust for checked deterministic blockchain/financial computation, authority, isolation and the native CLI. Use Python for research intake, local AI orchestration, retrieval, model gateways and independent scientific evaluation. Use Go for the engineering infrastructure, repository indexing, task scheduling and controlled workflow simulation. TypeScript belongs only in thin typed boundary clients; keep it in an isolated package, with no business math or duplicated security authority. Native execution does not require Node. TypeScript tools can compile to temporary JavaScript, but no first-party JavaScript or generated JS is tracked in the final tree. No additional languages or services without evidence of necessity. Existing small C probes may be retained temporarily with explicit review; port owned native helpers to Rust where feasible.

The previous implementation is useful evidence and will be frozen by commit for comparison. Regression tests and verified fixes must survive the port. Python reference calculations remain independently authored; do not mechanically duplicate the Rust formula implementation in their oracle.

## Target layout and boundaries

| Area | Target | Owner |
|---|---|---|
| Shared schemas, canonical vectors, native CLI, compatibility, migration tooling | `contracts/`, `compat/`, `native/rust/crates/dsi-contracts`, `dsi-cli`, `dsi-git`, `dsi-compat`, `migration/` | #108 #109 #110 |
| Deterministic chain replay, lending, risk, assurance and anomaly | `native/rust/crates/dsi-chain`, `dsi-replay`, `dsi-finance`, `dsi-risk`, `dsi-assurance`, `dsi-anomaly` | #111 #112 #113 |
| Authority, capability policy, isolated runner, independent review, recovery | `native/rust/crates/dsi-authority`, `dsi-policy`, `dsi-isolation`, `dsi-review`, `dsi-recovery` | #114 #115 #116 |
| Research intake, signed knowledge, dossiers, search, engineering memory, local inference, routing, assistant, telemetry | `native/python/dsi_intelligence/`, `native/python/tests/` | #117 #118 #119 #120 |
| Code index, GitHub snapshots, planning, leases, repair, simulated lifecycle | `native/go/internal/`, `native/go/cmd/dsi-engineering/` | #121 #122 #123 |
| Independent evaluation and reference math, monitoring, hardware/scaling | `native/python/eval/` (separate evaluator environment, never a runtime import) | #124 #125 #126 |
| Typed local adapter/client | `native/typescript/` | #127 |

## Contract and execution design

- Preserve existing versioned JSON schemas and exit code contract. Start from the present Task, Evidence, Citation, Permission, Decision and Receipt schemas. Add versioned envelope(s) and a bounded local subprocess protocol (UTF-8 JSON/NDJSON with explicit request ID, revision, input digest, deadline/cancellation and typed result/error). Use local sockets only when a clear need is demonstrated. A transport is never authorization.
- Define canonical UTF-8 bytes, ordering, number ranges, null versus absent, exact times, Unicode and hashes with independent known-answer vectors. Represent values outside safe interoperable integer range and exact financial amounts with versioned decimal/integer strings; never silently coerce to binary float. Existing digest/receipt readers must reproduce historical bytes or use an explicit dual-version verification/migration procedure. No permissive bypass of unknown versions. Process args are arrays; bound input/output and timeout; avoid leaking paths, keys or private data on failure.
- Rust owns authoritative permission verification, signatures, revocation and single-use grant ledger. Go owns scheduling, leased worktree/task and simulated operation state only; it requests Rust authority at each consequential transition. Python owns research/inference state and submits authority-bound proposals; no direct mutations of the authority store. Each private state store has a single writer, explicit schema version, durable transactions, copy/restore tests and independently reviewed translation. Use separate stores under DSI_HOME, outside every checkout, and prevent evaluator-only answers reaching runtime.
- Rust owns authoritative deterministic calculation references within DSI; Python is an independent verifier and research environment. DSI never authorizes product scores, grades, promotion, financial transactions or deployment. The model may explain verified outputs with citations and explicit abstention. TypeScript and Go clients must not reimplement formulas or permissions.
- Prefer in-process libraries and subprocess communication to always-on services. Only approved isolated/local runtime, no architecture expansion to production or hosted inference. Private research is admitted through rights and authenticated independent review. Website consumers remain read-only, drift and licence gates remain mandatory.
- Pin tested compiler/runtime and dependencies with lockfiles (Cargo.lock, Python lockfiles per isolated environment, go.sum, TS package lock), use supported versions verified by #108/#120/#121/#124/#127. Reproducible offline execution after controlled dependency acquisition. No new models or training without authorization. No SDK or framework required solely because a language was selected.

## Parallel delivery

The workstreams can begin independently from the existing schemas and pinned fixtures. #108 publishes the contract vectors and toolchain guidance first; #120 and #121 own Python and Go root manifests. Rust workspace membership, root lock, shared schemas, CI and repo-wide docs are coordinated by S1, not edited by multiple sessions. Use standalone worktrees for early native ports; integration waits for exact compatible heads, not preparation. Use direct links in issue #107 and the module inventory. No new JS paths; in-flight paths recorded at baseline are legacy debt only. Critical already-open bug fixes may be reviewed without changing the target. Refresh inventory for approved upstream changes explicitly.

## Staged migration and cutover

1. Freeze Git base, record existing open PR heads and all tracked files. Translate test families and independent oracles; preserve fixture/data/contracts. Do not copy website implementation without licence clearance. No private research in Git.
2. Build parallel native modules with exact schemas, vectors, command parity and bounded adapters; include current reviewed PR fixes and identify behavior differences. No rewrite of the website.
3. Rehearse end-to-end using test identities, local synthetic evidence and independently authored tests. Report pass/fail/skip, exact commit and dependency versions, data/code digests, p50/p95, RSS, throughput, failure handling and rollback. Qualification requirements remain unchanged. Preserve existing required Check, Isolation and Website lock checks until replacement checks are proven and separately approved. Add native gates; no skipped mandatory tests.
4. Switch commands and runtime on reviewed feature branches after parity; migrate only copied local state and check revocation, lease and audit invariants. Require independent domain and security reviews.
5. Remove every tracked JavaScript source/test/config and generated JS artifact, root package manifest and Node-only dependency/CI configuration once all replacements and evidence meet exit criteria. Keep JSON contracts and independently useful data. Keep TS manifests locked and scoped to the optional adapter. Test core installation/commands without Node. Use the historical Git revision as rollback/reference, not an archived JS tree on main. Verify no loss of original issue acceptance criteria. Owner decides merge and cutover; no deploy.

See [migration register](../../migration/README.md) and [ownership map](../../contracts/ownership.v1.json).
