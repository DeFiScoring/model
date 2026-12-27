# Go engineering services

Issues: [#121](https://github.com/DeFiScoring/model/issues/121), [#122](https://github.com/DeFiScoring/model/issues/122), [#123](https://github.com/DeFiScoring/model/issues/123). Programme: [#107](https://github.com/DeFiScoring/model/issues/107).

```bash
cd native/go
go vet ./... && go test -race ./...
go run ./cmd/dsi-engineering help
go run ./cmd/dsi-exercise        # synthetic evaluations, with a stand-in for the authority
```

You need Go 1.27.5 or a later 1.27, a C compiler and Git. After `go mod download` everything runs offline.

| Package | Purpose | Replaces |
|---|---|---|
| `internal/wire` | Canonical bytes, digests, typed failures, contract validation, private state paths | `src/lib`, `src/contracts`, the checks in `src/repo/check.mjs` |
| `internal/gitread` | Read-only access to Git objects, until `dsi-git` (#109) serves them | `src/git` |
| `internal/bridge` | Bounded calls to the Rust authority and the Python services: sessions, grants, write leases and signed decisions | New |
| `internal/jsre` | The old text rules with their exact meaning | The regular expressions of Node |
| `internal/index` | Code index: symbols, dependencies, citations, change impact, architecture map, commit history. Command `index`. [Details](internal/index/README.md) | `src/index` |
| `internal/githubsnapshot` | Read-only GitHub snapshots, CI verdicts and work packets, without secrets. Command `github` | `src/connectors/github` |
| `internal/planning` | Backlog reconciliation, specifications, task proposals and schedules for a person to decide. Command `plan` | `src/planning` |
| `internal/orchestration` | Durable tasks, fenced leases, fair dispatch, separate reviews. Every write needs the authority. Command `tasks` | `src/orchestration` |
| `internal/worktree` | One directory for each lease, commands of it in the isolated Rust runner, and the checked hand-over of its changes | The part of `src/isolation` that is not isolation |
| `internal/repair` | From a failing test to a candidate patch that two reviewers saw. Command `repair` | `src/engineering/repair` |
| `internal/operations` | Simulated issue and pull request lifecycle with 22 states. Reaches no real service. [Details](internal/operations/README.md) | `src/operations` |
| `internal/engineering` | From an issue to a checked draft: 12 task families, 72 workflows. Command `engineer`. [Details](internal/engineering/README.md) | `src/engineering/app` |
| `internal/telemetry` | One record without content for each call to a service, and a failure report with p50 and p95 for each step. It reads the records of the scheduler as well. Command `trace` | New |

## Rules

- **Go never authorizes.** Every consequential step asks `bridge.Authority`. Without a configured service, `bridge.None` refuses it.
- **No write access to GitHub.** The lifecycle runs against a simulator only.
- No financial calculation, inference or signature policy lives here.
- An answer of a service counts only when it repeats the request ID and the digest of the input. After a timeout or a crash nobody knows whether the service acted, so the caller reconciles and does not repeat.

## Known answers

`testdata/*.json` holds inputs with the answers of the first implementation. `source` names its revision. The program that wrote them is not in the repository, because it is JavaScript. Each input is in the file, so anyone can ask the old code again.

These vectors found one mistake in the port: the expression engine counts `é` as a part of a word, so a token right after it stayed in the text.

## Differences from the first implementation

| Input | Before | Now |
|---|---|---|
| A repeated key in JSON | The last one counted | Refused |
| A whole number that a reader would round | Rounded in silence | Refused |
| Text that is not valid Unicode, in a digest | Escaped or replaced | Refused |

## Connect the authority

`DSI_AUTHORITY_HOST` holds the absolute path of one file. Whoever starts the program sets it. A request, a task and a repository cannot. Without it, `repair` explains a failure and refuses to seal a patch.

```json
{
  "schema": "dsi.authority-host.v1",
  "program": "/opt/dsi/dsi-authority",
  "state": "/var/dsi/authority",
  "anchor": "/var/dsi-anchor",
  "policy": "/etc/dsi/trust-policy.json",
  "tool_list": "/etc/dsi/tools.json",
  "tools": { "worktree_write": { "name": "worktree-editor", "version": "1.0.0", "digest": "<sha256>" } },
  "signer": "/opt/dsi/signer",
  "purpose": "delivery",
  "issue": 123,
  "timeout_ms": 20000,
  "actors": {
    "lead": { "id": "host-1", "kind": "tool", "issuer": "issuer-host-1" },
    "writer": { "id": "writer-1", "kind": "tool", "issuer": "issuer-writer-1" },
    "verifier": { "id": "verifier-1", "kind": "tool", "issuer": "issuer-verifier-1" },
    "security": { "id": "security-1", "kind": "tool", "issuer": "issuer-security-1" }
  }
}
```

- The policy has to know these names with the roles `lead-orchestrator`, `typescript-cloudflare-engineer`, `test-simulation-engineer` and `security-reviewer`. No name can be used twice.
- **The signer is a program of the host, and it holds the keys.** Go has none. It starts the signer for each signature with the process protocol: command `sign`, input `{ "payload_type", "statement" }`, answer `{ "envelope" }` in DSSE form. This repository has no signer for real keys.
- A mistake in the file is an error. The program never goes on as if there were no authority. A file that others can write is refused.
- A signed review counts for ten minutes.

## Limits

- The schemas and exit codes come straight from `contracts/`, which is a small Go module for that purpose (#108).
- `bridge` speaks version 1 of the shared process protocol (`migration/contracts`). It speaks the real commands of the authority service (#114).
- Normal tests and `dsi-exercise` use a stand-in for the authority. Tests with the build tag `authority` start the real program and fail without it. CI does not run them yet:

  ```bash
  DSI_AUTHORITY_BIN=/path/to/dsi-authority go test -race -tags authority ./internal/{bridge,orchestration,operations,repair,engineering}
  ```

- Commands of a worktree run in `dsi-isolation serve` (#115), on a copy. The runner alone asks the authority for each job, and Go takes over only changes that fit the tree, the lease and their digest. No command of `dsi-engineering` uses it yet, so `repair` still runs tests as plain processes and only for `example/...` repositories. The runner starts anew for each job and probes itself first, which takes about 3 seconds. Its image holds a shell and a few programs, so a project with a toolchain cannot run there yet. The tests need root on a machine to throw away, and `runner_digest` from the report of `dsi-isolation probe`. That digest changes when the machine restarts, so probe again after that:

  ```bash
  sudo env PATH="$PATH" DSI_AUTHORITY_BIN=/path/to/dsi-authority DSI_ISOLATION_BIN=/path/to/dsi-isolation DSI_ISOLATION_DIGEST=RUNNER_DIGEST go test -tags authority,isolation ./internal/worktree
  ```

- A tree for the runner leaves out evaluation content by the rule of the runner, which is `is_evaluation` in `dsi-isolation` from `5446642`. An older runner refuses a commit with such a folder with `tree_mismatch`. The rule holds back `src/evaluation/` too, which the code index shows. So a job cannot run tests that need such a folder.
- A person approves each effect of the lifecycle, such as `push_commit`. That is the decision of the owner for #114. The real service lets only the role `pr-submitter` ask, with a signature for exactly that step ([how](../../migration/security/authority/README.md#steps-on-github)). The engine neither has that role nor collects the signature yet, so the service refuses with `operation_not_allowed` and a lifecycle stops for a person.
- The policy has no operation for `task_effect`. The real service refuses it with `operation_unknown`, so with it `Job.Effect` never acts. Go does not map it to another operation.
- A withdrawn signing key or a new trust policy ends every session that depends on it. After a new policy each actor opens a new one.
- Go asks `reviewer.standing` before it chooses or keeps a reviewer who has not answered. Only a clear answer that an account cannot review replaces a reviewer. A halt or a silent service stops the step.
- A lease that the authority gives after Go stopped waiting is given back (`bridge.Take`). If the process of Go ends before that, the lease keeps other writers out until it expires.
- `repair` uses the real service when its host names one, see [Connect the authority](#connect-the-authority). The lifecycle and the workbench have no such command yet. A host connects them in code, with `bridge.Remote` and `operations.Connect`.
- The Python service gives released text, reviewed memory and the answer of one local model, see [its interface](internal/engineering/README.md#interface-of-the-python-service-117-to-120). The normal tests use a stand-in. Those with the build tag `intelligence` start the real program, and those for memory and a model need the tag `authority` as well. No real model was used, and CI does not run them yet.
- `dsi-engineering serve` answers `cli.run` for the `dsi` command (#109). The schemas `dsi.cli-call.v1` and `dsi.cli-result.v1` are not published yet.
- `wire.ParseStrict` is for messages and new documents. `wire.Parse` reads old documents, whose digests must not change.
- CI (`Go`) runs everything with the race detector and with loopback only. A skipped test fails it. `golangci-lint` runs by hand.
