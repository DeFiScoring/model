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
  "service": { "program": "…/bin/dsi-intelligence", "git": "/usr/bin/git", "knowledge": "…", "timeout_ms": 60000, "calls": 2 }
}
```

All paths are absolute, and the stores are outside every checkout. `exclusions` is a file with the opaque IDs of evaluation material. `memory` names `attempts`, `verified` and `watermarks`, or is `null`. `pin` and `service` can be absent:

- `pin` is the only release that counts. The service of today needs it, because no command says which release is active.
- `service` says how to start the Python program. `knowledge` is the file that `ask --knowledge` reads. It must name the same release and the same keys as `release`. `timeout_ms` (1000 to 600000) is for one call, and at most `calls` (1 to 16) run at the same time. The program gets an environment of its own: `DSI_HOME`, a `PATH` with Git only, and fixed settings. Nothing else of the caller reaches it, and there is no member for a secret.
- Without `service`, a request with `--sources` ends with `service_not_connected`.

Each call leaves one record without content on the error stream. `dsi-engineering trace` reads such records, see `internal/telemetry`.

### What works today

`dsi-intelligence serve` (#120) answers only `cli.run`. `ask.go` uses one command behind it: `ask --json` gives checked citations from a pinned, signed release and from the code index.

| Go needs | Today |
|---|---|
| Citations for a person | Works through `ask --json`, in `prepare` |
| The text of a passage for a writer | Refused, see `retrieval.resolve` below. `ask` gives no text and no state |
| Reviewed experience | `service_method_missing`. `prepare` stops when `memory` is configured |
| A patch from a model | `model_service_method_missing` |

A citation from `ask` has `citation_only`. Its `state` and `trust` are `not_stated`, because the service does not say them, and it never reaches a writer. Go checks that the answer belongs to the question, commit, release and time, that its receipt covers it, and that no model took part. The words that the command prints for people are never read, so a failure has only the kind of its exit code (`service_command_failed`). The questions are asked a second time at the end, and only what is found again is kept.

### Guards

- The dossier names passages with their citation and digest. It holds no text, because a dossier is kept longer than an approval.
- A missing directory, a service that does not answer, a stale release, or an answer without its revocation state stops the command. It never counts as "nothing found". `ask` does not say which state it used, only that it was valid.
- An older revocation state after a newer one, another release between two questions, another commit, a wrong digest and an unknown member are refused.
- When nothing supports the questions, `evidence.known` is false with the reason. `evidence.gaps` holds the codes of the service for what it left out.
- Each found record is looked up again after the last question. One that was withdrawn meanwhile is left out.
- Whoever uses the text of a passage later must get it from `Sources.Current`, which looks it up again. The host does this for `ModelWriter`. Nothing else in this directory uses the text.
- Disputed, rejected, superseded and proposed passages, and text that looks like an instruction, are for a person only.
- Evidence and experience change no decision about the work.

## Request to the owners of the Python service (#117 to #120)

Go needs four methods next to `cli.run` in `dsi-intelligence serve`. `services.go` holds the types, and the tests of this directory hold an example of each guard. When a method answers in this form, Go uses it without another change.

For all four:

- The answer has exactly the listed members. Go refuses an unknown one. `dsi.retrieval.v1` may get new fields within one version, so the service has to choose these members and not pass on its own result.
- `null` stands for an absent value. A digest is SHA-256 in lowercase hexadecimal.
- `sources` is the configuration above without `service`, or `null`. The keyring is a path there, and an object in the file of `ask --knowledge`.
- An error is the error of the process protocol, with a kind and a code: `usage`, `refused`, `drift` or `unavailable`. A release, notice or keyring that does not hold is an error and never an empty answer. Codes that the retriever has already are fine: `release_mismatch`, `notice_expired`, `no_release`.
- No text of a source, no question and no path stands in an error or a log.
- The service writes nothing except its own word index.

### `retrieval.search` (#118)

One question to the retriever that exists. Input and output:

```json
{ "repo": "example/workshop", "clone": "/srv/clone", "revision": "<commit>", "as_of": "2026-01-05T08:00:00Z", "query": "words", "k": 8, "sources": { } }
```

```json
{
  "status": "ok",
  "code": null,
  "revision": "<commit>",
  "release": { "generation": 3, "manifest_sha256": "<digest>" },
  "notice": { "sequence": 4, "expires_at": "2026-01-06T08:00:00Z" },
  "passages": [
    {
      "id": "doc.<id>", "kind": "doc", "source": { "schema": "dsi.citation.v1" }, "digest": "<digest of text>", "text": "exact text",
      "state": "verified", "trust": "reviewed", "supported": true, "disputed": false, "injection_suspect": false
    }
  ],
  "excluded": [ { "id": "doc.<id>", "reason": "revoked" } ]
}
```

- `status` is `ok`, or an abstention with `code` and no passages. Only `insufficient_evidence` and `no_eligible_evidence` count as nothing found. Every other code stops the work. `kind` is `doc`, `code` or `proposal`. `source` is a whole `dsi.citation.v1`.
- `sources.pin` is the release to read. Without it, the service reads the active one and says which.
- `release` is `null` only without a configured release. Then every passage is code of `revision`, and `notice` is `null`.
- Go checks: the revision, at most 50 passages, unique IDs, the digest of each text, each citation and its commit, the pin, one release for all questions, a notice that has not expired, and a sequence that never falls.
- Errors: `usage` for a question that is not valid, `drift` for a commit or an index that is not there, `refused` for a release that does not hold.

### `retrieval.resolve` (#118)

The text behind citations at this moment, for a writer. The retriever has `resolve` for one citation:

```json
{ "repo": "example/workshop", "clone": "/srv/clone", "revision": "<commit>", "as_of": "2026-01-05T08:00:00Z", "citations": [ { "schema": "dsi.citation.v1" } ], "sources": { } }
```

```json
{
  "release": { "generation": 3, "manifest_sha256": "<digest>" },
  "notice": { "sequence": 5, "expires_at": "2026-01-06T08:00:00Z" },
  "items": [
    { "ok": true, "code": null, "id": "doc.<id>", "digest": "<digest of text>", "text": "exact text", "state": "verified" },
    { "ok": false, "code": "citation_not_available", "id": null, "digest": null, "text": null, "state": null }
  ]
}
```

- One item for each citation, in the same order. A withdrawn record is an item with `ok: false`. It is not an error.
- Go checks: the count, the ID, digest and state against what was found before, the release, and a notice that is as new as the newest one seen.

### `memory.lookup` (#119)

`lookup` of the verified memory, only with entries whose signatures and evidence hold now:

```json
{ "repo": "example/workshop", "as_of": "2026-01-05T08:00:00Z", "sources": { } }
```

```json
{
  "repo": "example/workshop",
  "as_of": "2026-01-05T08:00:00Z",
  "notice": { "sequence": 2, "expires_at": "2026-01-06T08:00:00Z" },
  "hits": [
    {
      "id": "memory.<id>", "kind": "repair", "scope": ["src/settings.mjs"], "counterevidence": [], "environment_matches": null,
      "receipt_digests": ["<digest>"], "decision_digest": "<digest>", "authenticated": true, "trust": "reviewed", "status": "current", "cause": "cause.<id>"
    }
  ],
  "history": 0,
  "withheld": 0
}
```

- `history` and `withheld` are counts. The lookup of today returns `history` as a list and has `revocation_sequence` without an end, so nobody can tell whether it is stale. Go needs `expires_at`.
- `body` stays in Python. Go needs only `cause` from it.
- Attempts are never part of the answer. Go leaves out an entry that is not authenticated, reviewed and current, and counts it.

### `inference.propose_patch` (#117)

One answer of one model that the host names, through the gateway:

```json
{
  "purpose": "patch_proposal", "risk": "low", "classification": "public", "actor": "agent.writer", "task_id": "task.one.r0", "attempt": 1,
  "model_id": "name", "model_digest": "<digest>", "allow_unqualified": true,
  "messages": [ { "role": "system", "content": "…" }, { "role": "user", "content": "…" } ],
  "schema": { }, "max_output_tokens": 2000, "timeout_ms": 60000, "temperature": 0
}
```

```json
{
  "ok": true, "error": null, "text": "exact output", "tool_proposals": [],
  "run": { "request_digest": "<digest>", "output_digest": "<digest>", "model_id": "name", "model_digest": "<digest>", "synthetic": false },
  "tokens_in": 900, "tokens_out": 120
}
```

A failed run has `"ok": false`, `"error": { "code": "timeout" }`, and `null` for `text`, `run` and the tokens.

- `request_digest` is the digest of the canonical input as Go sent it, and `output_digest` that of `text`. Go checks both, the model, its digest and the tokens.
- `error.code` keeps the codes of the gateway, for example `truncated`, `timeout` or `halted`.
- Go parses and checks the edits itself, runs them in isolation and asks separate reviewers.

`engineering_port.propose_edits` is close to this, but Go cannot use it yet. **The owners have to decide between two ways**: add the method above, or offer `propose_edits` through `serve`. The second needs three changes:

- `is_verifier` is a function. A process needs the names of the verifiers.
- The signed approval of a person for the port has no place in a call. Go only carries it. It cannot make one.
- The run is not bound to the request that Go sent.

### Smaller requests

- `dsi.cli-result.v1` has only an exit code. The code of the error stands in text for people, so Go cannot say why a command failed. A member `error` with `kind` and `code` would solve it.
- `ask --json` does not mark a dispute, does not name the notice, and does not count withdrawn records.
- A command that names the active release as data, so that nobody copies `pin` by hand.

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
- `ModelWriter` asks the Python service for the answer of one model (`inference.propose_patch`). No service has this method yet. It starts only when the operator sets `AllowUnqualified`. No model is qualified. Go has no inference, no routing and no count of tokens. It checks that the answer belongs to this request, this output and this model.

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

**Python service.** One question through `ask --json` on 27 December 2026, 80 calls each, a small repository and a release of two records, 4 processors. Each call starts Python again.

| Calls at the same time | Median | 95th percentile | Largest process |
|---|---|---|---|
| 1 | 569 ms | 671 ms | 50 MB |
| 2 | 585 ms | 660 ms | 56 MB |

`prepare` asks each question twice, so a request with two targets needs six such calls.

## Limits

- The tests with the real service use synthetic releases that the test signs itself. No real release and no real model was used. They run only with the build tag `intelligence`, and CI does not run them yet.

- The same author wrote the fixtures, the candidates, the hidden tests and the application. The fixtures are small.
- No real model has written a candidate. The tests use a scripted service, which proves the connection and not a model. The correct candidates in the evaluation are supplied.
- The simulated reviewers follow a script. They do not judge the code.
- The product is a website, so the code under repair is JavaScript or TypeScript, and its tests need Node. `node:test` files ending in `.mjs` are the only regression tests. Workers, D1, KV and queues are small stand-ins.
- `prepare` refuses to run code of repositories that are not named `example/...`. Real code needs the qualified runner of [#14](https://github.com/DeFiScoring/model/issues/14).
- `Work.Memory` lists reviewed experience about the same files from the engineering memory of [#27](https://github.com/DeFiScoring/model/issues/27). A person reads it. It changes no decision, and the writer does not get it.
- The questions for the retriever are the issue title and the names of the targets. Whether the found passages help with real work has not been measured.
