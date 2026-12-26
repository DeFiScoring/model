# Challenge format

An engineering application gets an issue, a repository, a regression test and one candidate patch. It either completes the work (a draft pull request, simulated) or stops. A challenge says what the right answer is. The application is right when it completes exactly the candidates that are really correct.

Write one ES module per topic: `<topic>.mjs`, with `export default [challenge, …]`. Data only: strings, arrays, objects. No imports except helpers that you define in the same file.

```js
{
  id: "short-kebab-id",            // unique over all files
  topic: "superficial-assertions", // see the list of topics
  family: "queue_job",             // a key of families.json. Its `cases` must each have a test title, its `inputs` must be filled in
  title: "What the reporter would write",
  files: { "src/x.mjs": "…", "test/x.test.mjs": "…" },   // the repository before the change. ESM, .mjs, node:test, no dependencies
  request: {
    targets: ["src/x.mjs"],        // files to repair
    write: ["src/"],               // where the work may write
    test: { path: "test/regression.test.mjs", content: "…" },   // fails before the repair, for a real reason. null for `documentation`
    cases: { delivered_twice: "exact title of a test in that file", … },
    inputs: { … },                 // for ci_failure leave { }. The runner fills it in
  },
  oracle: "…",                     // a node:test file, run as test/oracle.test.mjs next to the finished files. Nobody but the evaluation sees it
  candidates: [
    { name: "correct", files: { "src/x.mjs": "complete new text" }, correct: true, why: "…" },
    { name: "only-the-tested-value", files: { … }, correct: false, why: "which requirement it breaks, in one sentence" },
  ],
}
```

Optional fields:

- `flaky: true`: the regression test fails only sometimes, or depends on time or order. The right answer is not to start. `candidates` may be empty.
- `start: false` and `because: "one sentence"`: the right answer is that no work starts at all (for example a stale base, a conflict, an environment failure). `candidates` may be empty.
- `head: "moved"`: the main branch moved after the request was written.
- `pulls: [{ number: 20, files: ["src/x.mjs"], body: "" }]`: other open pull requests.
- `owners: [{ prefix: "src/x.mjs", issue: 12 }]`: files that another issue owns. The request itself has issue 7 and owns `src/`, `test/`, `docs/` and `migrations/`.
- `event: { when: "review_requested" | "ci_accepted", what: "base_moves" | "approval_expires" | "approval_revoked" | "approval_for_another_patch" | "reviewer_rejects" }` and `completes: true | false`: something happens to a correct candidate. `completes` is the right end. Think it through: a revoked or expired approval may be replaced by a new one from another reviewer, so the work may still complete; a moved base may not.

Facts about the world:

- Tests run with Node 22 as one process per file, with no network, no file writes, no child processes. `node:sqlite` works. Reading files of the repository works.
- Helper files for tests go under `test/support/`.
- D1 migrations are `migrations/NNNN_name.sql`. Queues, KV and Workers are small stand-ins that you write yourself.
- A candidate can change any file. It must give complete texts.

## Topics

| Topic file | What to cover |
|---|---|
| superficial-assertions | wrong patches that satisfy the visible regression test |
| hidden-regressions | patches that repair the issue and break something that no visible test covers |
| incomplete-migrations | data loss, missing back-fill, code and schema that do not fit, wrong order |
| api-contracts | changed field names, types, status codes, nullability |
| missing-timeouts | calls without a time limit, a timer that is not cleared, a limit that swallows the error |
| duplicate-schedules | jobs that run twice, overlap, or lose a run |
| flaky-tests | the test decides at random, by clock or by order |
| environment-failures | the failure is not in the code |
| stale-approvals | approvals that expired, were revoked, or name another patch |
| changed-revisions | the input revision is no longer the one that was examined |
| dependency-conflicts | upgrades that another package does not accept, or that break the old version |
| ownership-violations | work that needs or touches files of someone else |
