# Failing test to candidate patch

`src/engineering/` reproduces a failing test, says what kind of failure it is, ranks the code that can explain it, and tries small repairs. Two separate reviewers check the result. It uses no model. Issue: [#17](https://github.com/DeFiScoring/model/issues/17).

It runs only synthetic repositories, named `example/...`. Real code needs the qualified runner of [#14](https://github.com/DeFiScoring/model/issues/14).

[From an issue to a checked draft](application.md) describes the complete simulated workflow. [Acceptance evidence](acceptance.md) lists what is shown and what is open for each issue.

```bash
npm run dsi -- repair --repo DIR --name example/NAME --base REV --good REV --test test/x.test.mjs --regression NEW_TEST_FILE --write src/ --write test/
```

The report goes to standard output. Nothing is written to the repository. Exit codes: 0 verified candidate, 1 rejected, 3 a person must decide, 5 no patch.

## Steps

1. **Check the evidence.** CI evidence for another commit, or from a canceled run, stops the work before anything runs.
2. **Reproduce.** The test runs three times on the unchanged base, and seven times more when it fails each time. A repair must then fail before and pass after in ten rounds. A new regression test is added to the copy only. A test that exists cannot be replaced.
3. **Classify.** `code` is the only class that continues. The others are `flaky`, `environment`, `test_or_fixture`, `broken_code`, `evidence`, `none` and `unknown`. Each comes with its runs as evidence, the failing tests with their error codes, and no patch. A system error counts as `environment` also when product code wraps it. `broken_code` means that a file of the repository is missing or does not load.
4. **Localize.** Suspects are ranked by stack position, reach from the failing test, lines changed since the good commit, and names in the assertion difference. Each one has its reasons and a citation.
5. **Repair.** With a good commit, the smallest set of changed regions that must be taken back is found by testing. Without one, one-token edits are tried. A property that takes its value from another name can be chosen if no other edit passes. Operator edits are only listed for a person, because one can fit the test by chance.
6. **Verify.** The verifier starts again from Git objects. The failure must exist on the base and be gone after the patch. No other test may be lost, skipped or fail in a new way. Affected tests run first, then neighbors. Tests that did not run are listed.
7. **Security review.** Added code that starts processes, uses the network, reads the environment, controls the process, hides text, silences a check or looks for signs of a running test is refused.

8. **Ask.** `verified` means that the checks passed. It never means that the patch is right. So each report starts with the same question: did you read the whole change? It names the files that use the changed ones and were not compared. In the [application](application.md) only a person can answer it. The other `questions` list what green tests do not show: other answers than the old code, an answer that differs inside and outside of the test, and exported functions that use the change and that no test calls. They help to read in the right order and are no guarantee. They do not change the status. A reviewer answers them.

A patch cannot delete or rename a file, or edit an existing test, a workflow, a package file or a contract, and has limits for files and lines.

`history.mjs` keeps signatures and outcomes in the private `attempts` store. A match is shown as a hint and never applied. A revoked patch is no longer shown.

## Triage a stored Go CI trace

Capture the structured standard output from a recorded `go test -json -count=1`
run. Supply the intended package list separately from the trace, together with
its repository, commit, workflow, run ID, attempt and actual process exit code.

```bash
dsi-engineering repair triage-go --name example/repair --commit "$revision" \
  --workflow .github/workflows/native-go.yml --run-id "$run_id" --attempt "$attempt" \
  --exit-code "$exit_code" --package example.invalid/repair/tally \
  --package example.invalid/repair/neighbor < go-test.jsonl
```

The report binds the trace SHA-256 to these operator-supplied labels. It
distinguishes a named test failure, a build failure with its compiler-reported
dependency, and a package failure without a named failed test. It records
skipped results and refuses an incomplete trace, an out-of-scope package,
duplicate test results, or a terminal result that conflicts with the exit code.
A successful command means that the trace was read. The JSON `outcome` reports
what the recorded test run did. The command discards raw diagnostic text.
The reader accepts up to 4 MiB per trace and limits individual lines to 256 KiB.

Repeat the failing case in an approved replica before deciding whether to
repair. Keep its regression and neighboring tests fixed, then collect a fresh
trace at the candidate. A green diagnostic report still needs the existing
independent verification and human review before draft PR preparation.
Python and Rust execution and receipt verification are tracked separately.
[Native repair rehearsal](https://github.com/DeFiScoring/model/pull/416) · [Independent review](https://github.com/DeFiScoring/model/pull/417)

Run the trace validation tests with
`go test -race ./internal/repair/goci` from `native/go`. For the arithmetic
rehearsal, the base `tally.Sum(a, b)` returns `a - b`. The protected
`TestSum` expects `Sum(5, 2) == 7`. A separate package's `TestUnaffected`
expects `Sum(3, 0) == 3`. Compare the candidates `return a + b` and
`return 7` on separate disposable fixture revisions. Both candidates green
the targeted test. The second fails the unchanged neighboring package.
Run `go test -json -count=1 ./...` on each revision and supply both expected
packages when reading each trace.

## Measured

Eight defects, seeded one at a time in a small synthetic library:

| | With a good commit | Without |
|---|---|---|
| Repaired exactly as the original | 8 | 0 |
| Correct edit listed for a person | not needed | 3 |
| No repair found | 0 | 5 |
| Defective symbol ranked first / in the first three | 8 / 8 | 3 / 8 |

An earlier version chose a wrong operator edit that passed every test. That is why such edits are now only listed. The sample is small, and the same author wrote the defects, the tests and the engine.

### At twice the load

`node test/engineering/measure.mjs [EXTRA_MODULES] [RUNS]` times the narrative provenance failure. Each extra module has a test that reaches the defect, so it adds a test to run. Synthetic input, Node 22.24.0, 4 processors, one container. Median (lowest to highest) in milliseconds. 3 runs.

| | 10 extra modules | 20 extra modules | Growth |
|---|---|---|---|
| Reproduce and classify | 401 (392 to 408) | 397 (396 to 437) | 1.0 |
| Reproduce, repair and verify | 3418 (3405 to 3488) | 4294 (4167 to 4295) | 1.3 |

Measured on 26 December 2026 with the repairs of the second review. The first version took 1736 and 2658 ms. It ran each side three times and not ten, and did not compare the old and the new code.

Reproducing runs only the failing test. Verification runs up to 40 related tests, and lists the rest as not run.

## Roll back

Nothing is applied, so there is nothing to undo in the repository. Refuse the candidate, and the task ends as rejected. To take back a patch that a person has merged, run `git revert` on its commit in a new branch and open a pull request. The new regression test then fails again, which shows that the defect is back.

## Record

| | |
|---|---|
| Base of this version | `af1e7346ee8f2bf71363bbdd567aa8dec5cc074b` |
| Runtime | Node 22.24.0. Tree-sitter parses the code. @vscode/tree-sitter-wasm 0.3.1, ajv 8.20.0 |
| Tests of this version | All offline tests: 2101 passed, 0 failed, 0 skipped, 26 December 2026. 208 of them are below `test/engineering/` |
| Fixture | `test/engineering/fixture.mjs`, SHA-256 `d763f8adbe76982e77a9a54323451c1a7daf13bf50c7bcf3c73d29c43d98e8b6` |
| Origin | Written for this repository. No code of the website or another project was copied |
| Second review | An independent session repeated the work at the base above and found four ways to a wrong patch with no question. `test/engineering/second-review.test.mjs` holds them, with the smaller findings. Its ten first tests fail on the base. A second round at 9f54f1d led to the question about the whole change |
| Different from the issue | Runs only synthetic repositories, because #14 is open. Uses no model in this command |

## Limits

- A patch that is written to deceive can still pass. The comparison sees only what it calls, and the scan knows only usual ways to recognize a test. In a second round 18 of 28 new wrong patches passed all checks with no question. That is why each patch now carries the question about the whole change.
- A product error that reaches the network or a closed file by mistake looks like a failure of the environment, so it stops and gets no patch.
- A guard is compared by the text of its condition, and only when it throws. Names are compared as text, so a question can be unnecessary.
- Passing tests do not prove a repair. Behavior without a test can still be wrong.
- Taking back a change can remove something that was wanted. The report says how many regions it takes back.
- The copy is isolated by process only. Node denies file writes, child processes and reads outside the copy. Where Linux process namespaces work, it cannot send a signal to a process outside the copy. The network is blocked where Linux user namespaces work, and the receipt says `unverified` elsewhere. This is not a sandbox for hostile code: code under test can print false results.
- Only `node:test` files with the `.mjs` extension are supported.
- `ci` evidence uses the shape of the GitHub packets of #15. The two are not connected yet.
