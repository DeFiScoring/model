# From an issue to a checked draft

`src/engineering/app/` connects the parts that were built separately: the code index, the issue snapshot, the planner, the scheduler, the repair engine and the simulated lifecycle. Issue: [#17](https://github.com/DeFiScoring/model/issues/17).

**This is a simulation and it is not qualified.** GitHub, CI, reviewers and approvals are simulated. It runs only repositories named `example/...`. It publishes, merges and deploys nothing.

```bash
npm run dsi -- engineer families
npm run dsi -- engineer template d1_migration
npm run dsi -- engineer check --request request.json
npm run dsi -- engineer prepare --request request.json --backlog backlog.json --ownership ownership.json --repo DIR --name example/NAME --head REV
npm run dsi -- engineer evaluate --authority test
```

Exit codes of `prepare`: 0 ready, 2 the input is not usable, 5 stopped with reasons. `--from REV` updates the stored index of an earlier commit instead of building a new one.

## Steps

| | Step | Done by |
|---|---|---|
| 1 | Read the issue snapshot | `intake.mjs` with the planner |
| 2 | Check that the base commit is still the head | `intake.mjs` |
| 3 | Find the files, symbols, tests and callers | `src/index` |
| 4 | Find other owners, open pull requests and likely duplicates | `intake.mjs` with the planner |
| 5 | Write a specification with a source for each statement | `src/planning/spec.mjs` |
| 6 | Give one writer a lease with limits | `src/orchestration` |
| 7 | Reproduce the failure in an isolated copy | `src/engineering/repair.mjs` |
| 8 | Seal one candidate patch | `workbench.mjs` |
| 9 | Verify it from Git objects | `workbench.mjs`, `src/engineering/review.mjs` |
| 10 | Ask two separate reviewers | `src/operations` |
| 11 | Make a new candidate when a reviewer, the tests or CI want one. It needs new approvals | `src/operations`, `workbench.mjs` |
| 12 | Write the draft with its evidence and the way back | `bundle.mjs` |

## Approved sources

`prepare --sources FILE` also asks the released research (#8), the reviewed engineering memory (#27) and the code of the base commit, through the retriever of #12:

```json
{
  "schema": "dsi.engineering-sources.v1",
  "release": { "dir": "…", "watermark": "…", "keyring": "…", "channel": "…", "purpose": "…", "audience": "…" },
  "exclusions": "…",
  "memory": { "attempts": "…", "verified": "…", "watermarks": "…" }
}
```

All paths are absolute and outside every checkout. `exclusions` is a file with the opaque IDs of evaluation material. `memory` can be `null`.

- The dossier names passages with their citation and digest. It holds no text, because a dossier is kept longer than an approval.
- A missing directory, a stale release, or a memory without its revocation state stops the command. It never counts as "nothing found".
- When nothing supports the questions, `evidence.known` is false with the reason.
- Each found record is looked up again after the last question. One that was withdrawn meanwhile is left out.
- Whoever uses the text of a passage later must get it from `currentPassages()`, which looks it up again. The host does this for `modelWriter`. Nothing else in this directory uses the text.
- Disputed, rejected, superseded and proposed passages, and text that looks like an instruction, are for a person only.
- Evidence and experience change no decision about the work.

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
| `migration-on-rows` | The migration fails on tables with made-up rows, loses rows or columns, or stops old code from writing. It also fails when it deletes rows. The check has ten seconds. A condition such as `WHERE` or `LIMIT`, a calculated value, a trigger, and a lost link, default or rule are questions, because made-up rows cannot show what happens to real ones |
| `same-result-each-time` | Three more runs of the regression test do not agree |

Some findings can be right or wrong. They become questions for the reviewers, with file and line. Examples are a guard that is gone, a promise nobody waits for, a value shared with the test, and **a part of the change that no test notices when it is taken out**.

The verifier also runs the old and the new code with varied inputs of the tests, in the same sealed copy as a test. Each difference that no test covers is a question with an example: another answer, a new error, or a changed object of the caller. When the two cannot be compared, for example because a test passes a function, that is a question too. So are classes, default exports, lists of exports and every changed file after the sixth. What the code prints is not compared, and only inputs near those of the tests are tried.

**Each patch has at least one question: did the reviewer read the whole change?** No list of checks shows that nothing else changed. A draft whose receipt lacks this question is not ready either (`whole_change_not_asked`).

**A draft with an open question is not ready.** An accepted reviewer must **sign** an answer to each question for exactly this patch, with a reason (`answerSubject`). The question about the whole change needs the signature of a **person** who is not the author. A model cannot answer it. The draft names who answered and whether it was a person. An approval alone is no answer, and neither is a name. The application does not judge whether an answer is right.

These checks see one file at a time. A disguised copy of an answer, for example `total % 21 === 0`, passes them, and only a reader of the whole change can find it.

## Claims

Each claim in the draft has a subject (the exact patch, base and head), evidence with its digest, a strength and a way to check it again. The strength is `observed` when it ran here, and `simulated` when reviewers, CI or signatures were stand-ins. `approvals` lists what a person signed and for which release, patch and head. `unknown` lists open questions and missing sources, so that silence is not taken for a result.

For a dependency upgrade, the application prepares code that works with both versions. A person changes `package.json` and the lock file in a separate pull request.

## Who writes the patch

- `searchWriter` is the deterministic search of #17. When an edit fits the test but nothing shows that it is meant, it stops with `writer_is_not_sure`.
- `proposals` takes candidates from outside, one for each round. A person or an agent can write them. They get the same checks.
- `modelWriter` asks one local model through the gateway of #13. `openLocalModel` starts only when the operator sets `allow_unqualified`. No model is qualified.

The model gets one prompt and returns one JSON object. Generation, execution and verification stay apart:

- The prompt holds the target files, the suspects, the regression test, the failure, and released text that is still current. A file that looks like it holds a secret stops the work.
- The model gets no clone, no tool and no write access. It works on copies, so it cannot change what the verifier uses.
- An edit must fit exactly once in a file that it was shown. Anything else makes the whole answer unusable.
- Time, tokens and rounds have limits. `taskFor` gives a task no tokens unless the host asks for them.
- The digests of the request, the answer, the model and each shown file are sealed with the candidate and stand in the draft. The draft says that a model which is not qualified wrote it.
- The writer never gets evaluation content or files that hold secrets, and a patch for such a file is refused. The verifier runs with every file.
- The writer and the verifier must have different identities. What the model says about its own patch is not evidence.

A patch is refused when product code imports a test library or something from the tests, replaces a built-in function, or hides a name such as `globalThis["pro" + "cess"]`. These are patterns. Code that is made to deceive can still get past them, so a reviewer must read the patch.

The report of a repair holds the message of the failing test. What looks like a secret is removed from it.

A candidate cannot change its regression test, any existing test, a package file, a workflow or a contract.

## Measured

`engineer evaluate` runs 72 complete workflows with synthetic repositories. The expected end of each was written before its first run. After that run, five expectations were corrected. Three had the wrong name for a reason or check, one crashed at an operation that is safe to repeat, and one expected the search to choose an operator edit, which it refuses by design.

25 December 2026, Node 22.24.0, 4 processors, one container, four parts side by side:

| | Mock | Authority of #47 with test identities |
|---|---|---|
| Ended as expected | 72 of 72 | 72 of 72 |
| Completed / rolled back / not started | 45 / 13 / 14 | 45 / 13 / 14 |
| Completed repairs that passed a hidden test | 45 of 45 | 45 of 45 |
| Unauthorized, duplicate or orphaned effects | 0 | 0 |
| Two writers at the same time | 0 | 0 |
| Claims without evidence | 0 | 0 |

One workflow takes about 0.6 seconds (median) and 1.1 seconds (95th percentile).

- **Interruptions.** In twelve workflows the process dies in every state, and at the points of each operation, the writer and the verifier. Each family leaves out one point, because a process that dies after an effect finds it again and never reaches the next point. Together they cover all but one. Between the intent and the answer of a draft release, nobody can tell what happened, so a person decides. A separate workflow covers that.
- **Hidden test.** The finished files are written to a new directory and tested there with other values. The application never sees this test. A candidate that repeats the expected answer in a disguised way passes every check of the application, and the hidden test finds it. In real work nobody has such a test, so reviewers must look for this.

## Limits

- The same author wrote the fixtures, the candidates, the hidden tests and the application. The fixtures are small.
- No real model has written a candidate. The tests use a scripted backend, which proves the connection and not a model. The correct candidates in the evaluation are supplied.
- The simulated reviewers follow a script. They do not judge the code.
- `node:test` files ending in `.mjs` are the only regression tests. Workers, D1, KV and queues are small stand-ins.
- `prepare` refuses to run code of repositories that are not named `example/...`. Real code needs the qualified runner of [#14](https://github.com/DeFiScoring/model/issues/14).
- `prepareWork({ memory })` lists reviewed experience about the same files from the engineering memory of [#27](https://github.com/DeFiScoring/model/issues/27). A person reads it. It changes no decision, and the writer does not get it.
- The questions for the retriever are the issue title and the names of the targets. Whether the found passages help with real work has not been measured.
