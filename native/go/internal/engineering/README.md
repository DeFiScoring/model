# From an issue to a checked draft

`native/go/internal/engineering` connects the parts that were built separately: the code index, the issue snapshot, the planner, the scheduler, the repair engine and the simulated lifecycle. Issue: [#17](https://github.com/DeFiScoring/model/issues/17).

**This is a simulation and it is not qualified.** GitHub, CI, reviewers and approvals are simulated. It runs only repositories named `example/...`. It publishes, merges and deploys nothing.

```bash
cd native/go
go run ./cmd/dsi-engineering engineer families
go run ./cmd/dsi-engineering engineer template d1_migration
go run ./cmd/dsi-engineering engineer check --request request.json
go run ./cmd/dsi-engineering engineer prepare --request request.json --backlog backlog.json --ownership ownership.json --repo DIR --name example/NAME --head REV
go test ./internal/engineering/...                                      # all rules, guards and 72 workflows
go test ./internal/engineering/evaluation -run XXX -bench . -benchtime 1x # speed
DSI_INTELLIGENCE_BIN=/…/dsi-intelligence go test -race -tags intelligence ./internal/engineering # also with the real Python service
DSI_INTELLIGENCE_BIN=/…/dsi-intelligence DSI_AUTHORITY_BIN=/…/dsi-authority go test -race -tags intelligence,authority ./internal/engineering # and with memory, a model gateway and the real authority
```

`evaluation.NewCommand` adds `evaluate [--authority mock|test] [--only TEXT] [--part I/N] [--workers N]`. It holds the stand-in for the authority, so it is in `dsi-exercise` and never in `dsi-engineering`.

Exit codes of `prepare`: 0 ready, 2 the input is not usable, 5 stopped with reasons. `--from REV` updates the stored index of an earlier commit instead of building a new one. A stored index that is damaged is built again.

## Steps

| | Step | Done by |
|---|---|---|
| 1 | Read the issue snapshot | `intake.go` with `internal/planning` |
| 2 | Check that the base commit is still the head | `intake.go` |
| 3 | Find the files, symbols, tests and callers | `internal/index` |
| 4 | Find other owners, open pull requests and likely duplicates | `intake.go` with `internal/planning` |
| 5 | Write a specification with a source for each statement | `internal/planning` |
| 6 | Ask the authority for the right to write, then give one writer a lease with limits | `workbench.go`, `internal/orchestration` |
| 7 | Reproduce the failure in an isolated copy | `internal/repair` |
| 8 | Seal one candidate patch | `workbench.go` |
| 9 | Verify it from Git objects | `workbench.go`, `internal/repair` |
| 10 | Ask two separate reviewers | `internal/operations` |
| 11 | Make a new candidate when a reviewer, the tests or CI want one. It needs new approvals | `internal/operations`, `workbench.go` |
| 12 | Write the draft with its evidence and the way back | `bundle.go` |

## Who may write

Go never authorizes. Before a writer starts, `workbench.go` opens a session at the authority (`bridge.Authority`), takes its write lease, and asks for a grant for exactly this lease. Before it seals the candidate, it asks whether the grant and the lease still hold. The first implementation did not ask here. Without an authority, or when it is silent or stopped, or when its answer names something else, nobody writes.

## Approved sources

`prepare --sources FILE` also asks the released research (#8), the reviewed engineering memory (#27) and the code of the base commit, through the Python service. Go asks and guards the answers. It searches nothing itself:

```json
{
  "schema": "dsi.engineering-sources.v1",
  "release": { "dir": "…", "watermark": "…", "keyring": "…", "channel": "…", "purpose": "…", "audience": "…" },
  "exclusions": "…",
  "memory": null,
  "pin": { "generation": 3, "manifest_sha256": "…" },
  "service": { "program": "…/bin/dsi-intelligence", "git": "/usr/bin/git", "timeout_ms": 150000, "calls": 2 }
}
```

All paths are absolute, and the stores are outside every checkout. `exclusions` is a file with the opaque IDs of evaluation material. `memory` names `attempts`, `verified` and `watermarks`, or is `null`. `pin` and `service` can be absent:

- `pin` is the only release that counts. Without it, the active release counts, and the answer names it.
- `service` says how to start the Python program. `timeout_ms` (1000 to 600000) is for one call, and at most `calls` (1 to 16) run at the same time. The program gets an environment of its own: `DSI_HOME`, a `PATH` with Git only, and fixed settings. Nothing else of the caller reaches it, and there is no member for a secret.
- Without `service`, a request with `--sources` ends with `service_not_connected`.

Each call leaves one record without content on the error stream. `dsi-engineering trace` reads such records, see `internal/telemetry`.

### Guards

- The dossier names passages with their citation and digest. It holds no text, because a dossier is kept longer than an approval.
- A missing directory, a service that does not answer, a stale release, or an answer without its revocation state stops the command. It never counts as "nothing found", and "nothing found" needs the same release and state as an answer.
- An older revocation state after a newer one, another release between two questions, another commit, a wrong digest and an unknown member are refused.
- When nothing supports the questions, `evidence.known` is false with the reason. `evidence.gaps` holds the reasons of the service for what it left out, for example `not_public` or `revoked`.
- Each found record is looked up again after the last question. One that was withdrawn meanwhile is left out.
- Whoever uses the text of a passage later must get it from `Sources.Current`, which looks it up again. When another release is active by then, it refuses, because that release can hold the other side of a dispute. The host does this for `ModelWriter`. Nothing else in this directory uses the text.
- Disputed, rejected, superseded and proposed passages, text that looks like an instruction, and a source whose approval nobody checked (`trust` is `simulated`) are for a person only.
- Evidence and experience change no decision about the work.

## Interface of the Python service (#117 to #120)

`dsi-intelligence serve` answers four methods. `services.go` holds the exact members, and the README of the Python package `assistant` describes the other side.

| Method | Question | Answer |
|---|---|---|
| `retrieval.search` | One question about one commit and one time | Passages with exact text, citation and marks, or an abstention. Also the release, the notice and what was left out |
| `retrieval.resolve` | Up to 50 citations | The text of each one now, in the same order, or `ok: false` |
| `memory.lookup` | One repository and one time | Reviewed experience without its text, and counts of what was left out |
| `inference.propose_patch` | One prompt for one named model | Its exact text with a record of the run, or `ok: false` with the code of the gateway |

- When memory is configured, set the operator's `DSI_AUTHORITY_HOST` to the absolute path of the private authority configuration. The service rechecks standing for signed entries before returning them. Entries with unknown or withdrawn standing stay out of task preparation.
- An answer has exactly the listed members. Go refuses an unknown one. An older service without a method stops the work with `service_method_missing`.
- `sources` in a question is the configuration above without `service`, or `null`.
- Only `insufficient_evidence` and `no_eligible_evidence` count as nothing found. Every other code is an error and stops the work, for example `release_mismatch`, `notice_expired`, `unknown_revision`, `index_missing`, `revision_after_as_of` or `invalid_question`.
- Only passages that a reviewer called public leave the service. Go sends their text to a model as public. The others are counted as `not_public`.
- `prepare` stores the code index. The service only reads it, and it writes nothing but its own word index.
- Go checks the commit, the digest of each text, each citation, one release for all questions, the pin, and a notice that has not expired and is never older than one it saw before.

**A model needs the operator.** The question names the model that Go expects, and it can choose nothing. The operator writes `DSI_HOME/engineering.v1.json` with mode 600: `{ "backend": "…", "authority": "…", "role": "typescript-cloudflare-engineer" }`. The Rust authority then decides about each request. These answers stop the writer:

| Reason | Cause |
|---|---|
| `model_not_configured` | The file is not there |
| `model_bad_engineering_file`, `model_authority_file_not_private` | The file is not valid, or others can read it |
| `model_no_model_is_qualified` | The operator did not allow a model that is not qualified |
| `model_backend_identity_mismatch` | Another model or digest is configured, or the server runs another model |
| `model_policy_denied` | The authority refused, or it is stopped |
| `model_halted` | The switch for inference is off |
| `model_truncated`, `model_malformed_output`, `model_schema_mismatch` | The output is not usable |

`request_digest` is the digest of the whole question as Go sent it, and `output_digest` that of the text. Go checks both, the model and its digest.

## The dossier

Steps 1 to 5 and 7 give a **dossier**. It is `ready`, or `stopped` with every reason. A stopped dossier never becomes a task. Code runs only when nothing else speaks against the request.

One digest names the patch in the scheduler, the lifecycle, the receipt and every review, so an approval cannot move to another patch.

A likely duplicate stops the work until a person has read it. They name it in `read_issues`. Nothing is closed.

## Kinds of work

`families.v1.json` has twelve: TypeScript and JavaScript, Node.js services, Cloudflare Workers, D1 migrations, KV and caching, queues and scheduled jobs, API contracts, financial calculations, frontend regressions, dependency upgrades, documentation, and CI failures. For each it says:

- which inputs a request needs, for example the undo steps of a migration
- where it may write
- which cases the regression test must cover, as titles of tests
- which rules the finished patch must meet, for example "a new KV entry expires"
- what a person must decide or do

A rule is a text pattern over the added lines. It can miss a problem and it does not replace tests or reviewers.

## When a patch is complete

Passing tests and text patterns are not enough. For work with a regression test, the verifier also looks at the change in other ways:

| Check | What fails the patch |
|---|---|
| `structure-*` | The syntax tree shows an error that disappears, a value that outlives a request in a Worker or a queue job, a `fetch` without a time limit in a service, a cache entry that lives too long, a type check turned off, or an `if` that returns the answer of the test for the input of the test |
| `migration-on-rows` | The migration fails on tables with made-up rows, loses rows or columns, or stops old code from writing. It also fails when it deletes rows. It runs in SQLite inside the process, with ten seconds, a limit on memory and a hook that refuses every other file, setting and extension. A condition such as `WHERE` or `LIMIT`, a calculated value, a trigger, and a lost link, default or rule are questions, because made-up rows cannot show what happens to real ones |
| `same-result-each-time` | Three more runs of the regression test do not agree |

Some findings can be right or wrong. They become questions for the reviewers, with file and line. Examples are a guard that is gone, a promise nobody waits for, a value shared with the test, and **a part of the change that no test notices when it is taken out**.

The verifier also runs the old and the new code with varied inputs of the tests, in the same sealed copy as a test. Each difference that no test covers is a question with an example: another answer, a new error, or a changed object of the caller. When the two cannot be compared, for example because a test passes a function, that is a question too. So are classes, default exports, lists of exports and every changed file after the sixth. What the code prints is not compared, and only inputs near those of the tests are tried.

**Each patch has at least one question: did the reviewer read the whole change?** No list of checks shows that nothing else changed. A draft whose receipt lacks this question is not ready either (`whole_change_not_asked`).

**A draft with an open question is not ready.** An accepted reviewer must **sign** an answer to each question for exactly this patch, with a reason (`AnswerSubject`). The question about the whole change needs the signature of a **person** who is not the author. A model cannot answer it. The draft names who answered and whether it was a person. An approval alone is no answer, and neither is a name. The application does not judge whether an answer is right.

These checks see one file at a time. A disguised copy of an answer, for example `total % 21 === 0`, passes them, and only a reader of the whole change can find it.

## Claims

Each claim in the draft has a subject (the exact patch, base and head), evidence with its digest, a strength and a way to check it again. The strength is `observed` when it ran here, and `simulated` when reviewers, CI or signatures were stand-ins. `approvals` lists what a person signed and for which release, patch and head. `unknown` lists open questions and missing sources, so that silence is not taken for a result.

For a dependency upgrade, the application prepares code that works with both versions. A person changes `package.json` and the lock file in a separate pull request.

## Who writes the patch

- `SearchWriter` is the deterministic search of #17. When an edit fits the test but nothing shows that it is meant, it stops with `writer_is_not_sure`.
- `Proposals` takes candidates from outside, one for each round. A person or an agent can write them. They get the same checks.
- `ModelWriter` asks the Python service for the answer of one model (`inference.propose_patch`). No command uses it yet. A host has to connect it in code. It starts only when the operator sets `AllowUnqualified`. No model is qualified. Go has no inference, no routing and no count of tokens. It checks that the answer belongs to this request, this output and this model.

The model gets one prompt and returns one JSON object. Generation, execution and verification stay apart:

- The prompt holds the target files, the suspects, the regression test, the failure, and released text that is still current. A file that looks like it holds a secret stops the work.
- The model gets no clone, no tool and no write access. It works on copies, so it cannot change what the verifier uses.
- An edit must fit exactly once in a file that it was shown. Anything else makes the whole answer unusable.
- Time, tokens and rounds have limits. `TaskFor` gives a task no tokens unless the host asks for them.
- The digests of the request, the answer, the model and each shown file are sealed with the candidate and stand in the draft. The draft says that a model which is not qualified wrote it.
- The writer never gets evaluation content or files that hold secrets, and a patch for such a file is refused. The verifier runs with every file.
- The writer and the verifier must have different identities. What the model says about its own patch is not evidence.

A patch is refused when product code imports a test library or something from the tests, replaces a built-in function, or hides a name such as `globalThis["pro" + "cess"]`. These are patterns. Code that is made to deceive can still get past them, so a reviewer must read the patch.

The report of a repair holds the message of the failing test. What looks like a secret is removed from it.

A candidate cannot change its regression test, any existing test, a package file, a workflow or a contract.

## Measured

The evaluation runs 72 complete workflows with synthetic repositories. `testdata/scenarios.v1.json` holds how each one ended in the first implementation. A test compares every fact, the dossier, the draft and its text with it. Only the digest of the code index, and the digests that contain it, differ on purpose.

| | Mock | Test authority |
|---|---|---|
| Workflows in the tests | 12 | 72 |
| Ended as expected | 12 | 72 |
| Completed / rolled back / not started | 12 / 0 / 0 | 45 / 13 / 14 |
| Unauthorized, duplicate or orphaned effects | 0 | 0 |
| Two writers at the same time | 0 | 0 |
| Claims without evidence | 0 | 0 |

All completed repairs passed a hidden test.

Speed on 26 December 2026, Node 22, 4 processors that other work used at the same time, so the numbers are rough. One run each. "Side by side" is workflows at the same time. Memory leaves out Node and Git processes that a workflow starts. For the first implementation it is the sum of its processes.

| Workflows, side by side | Go: median / 95th percentile / per second / memory | First implementation |
|---|---|---|
| 72, 4 | 4.7 s / 11.2 s / 0.80 / 58 MB | 5.6 s / 14.0 s / 0.60 / 517 MB |
| 72, 8 | 11.2 s / 20.7 s / 0.74 / 75 MB | 12.0 s / 25.5 s / 0.65 / 860 MB |
| 100, 4 | 7.5 s / 13.0 s / 0.59 / 62 MB | 7.2 s / 12.0 s / 0.56 / 541 MB |
| 100, 8 | 11.9 s / 19.1 s / 0.72 / 85 MB | 10.5 s / 19.4 s / 0.78 / 864 MB |

There is no clear difference in speed, because both start the same Node processes for the code under repair, and those take most of the time. The gain is memory.

- **Interruptions.** In twelve workflows the process dies in every state, and at the points of each operation, the writer and the verifier. Each family leaves out one point, because a process that dies after an effect finds it again and never reaches the next point. Together they cover all but one. Between the intent and the answer of a draft release, nobody can tell what happened, so a person decides. A separate workflow covers that.
- **Hidden test.** The finished files are written to a new directory and tested there with other values. The application never sees this test. A candidate that repeats the expected answer in a disguised way passes every check of the application, and the hidden test finds it. In real work nobody has such a test, so reviewers must look for this.

**Python service.** Each call starts the real program anew, and its start is probably most of the time. That was not measured on its own. 40 calls each, on a shared machine with 4 cores (load 5 to 7), with synthetic stores of one or two records. The model server answers at once, so `inference.propose_patch` is the cost without a model.

| Call | p50 / p95, 1 caller | p50 / p95, 2 callers |
|---|---|---|
| `retrieval.search` | 634 / 719 ms | 681 / 754 ms |
| `retrieval.resolve` | 611 / 681 ms | 624 / 894 ms |
| `memory.lookup` | 614 / 717 ms | 742 / 979 ms |
| `inference.propose_patch` | 753 / 948 ms | 868 / 952 ms |

The largest program used 53 MB.

## Limits

- The tests with the real service use synthetic releases and memory that the test signs itself. No real release and no real model was used. The model is a small local server with a fixed text, behind the real gateway and the real authority. These tests run only with their build tags, and CI does not run them yet.
- `authenticated` in the memory means that the signed decision was checked when the entry was admitted. A lookup does not check that signature again. Whoever can write to the memory and to its watermark can add an entry that nobody signed.
- No command of the Python program admits an entry to the memory. The test does it with `testdata/admit_memory.py`.
- `retrieval.resolve` gives the state of a passage and not a new dispute. Go therefore refuses another release than the one of the search, and the work has to be prepared again.
- The service calls an answer `synthetic: false` when a local server gave it, also when that server is a script. It cannot know.
- `service.timeout_ms` has to be longer than the time limit of the model (`WriterLimits.TimeoutMS`, two minutes without another choice). Otherwise Go stops the program first, and the writer ends with `model_deadline_exceeded`.
- The same author wrote the fixtures, the candidates, the hidden tests and the application. The fixtures are small.
- No real model has written a candidate. The tests use fixed texts, which prove the connection and not a model. The correct candidates in the evaluation are supplied.
- The simulated reviewers follow a script. They do not judge the code.
- The product is a website, so the code under repair is JavaScript or TypeScript, and its tests need Node. `node:test` files ending in `.mjs` are the only regression tests. Workers, D1, KV and queues are small stand-ins.
- `prepare` refuses to run code of repositories that are not named `example/...`. Real code needs the qualified runner of [#14](https://github.com/DeFiScoring/model/issues/14).
- `Work.Memory` lists reviewed experience about the same files from the engineering memory of [#27](https://github.com/DeFiScoring/model/issues/27). A person reads it. It changes no decision, and the writer does not get it.
- The questions for the retriever are the issue title and the names of the targets. Whether the found passages help with real work has not been measured.
