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
3. **Classify.** `code` is the only class that continues. The others are `flaky`, `environment`, `test_or_fixture`, `evidence`, `none` and `unknown`. Each comes with its runs as evidence and no patch.
4. **Localize.** Suspects are ranked by stack position, reach from the failing test, lines changed since the good commit, and names in the assertion difference. Each one has its reasons and a citation.
5. **Repair.** With a good commit, the smallest set of changed regions that must be taken back is found by testing. Without one, one-token edits are tried. A property that takes its value from another name can be chosen if no other edit passes. Operator edits are only listed for a person, because one can fit the test by chance.
6. **Verify.** The verifier starts again from Git objects. The failure must exist on the base and be gone after the patch. No other test may be lost, skipped or fail in a new way. Affected tests run first, then neighbors. Tests that did not run are listed.
7. **Security review.** Added code that starts processes, uses the network, reads the environment, controls the process, hides text or silences a check is refused.

A patch cannot edit an existing test, a workflow, a package file or a contract, and has limits for files and lines.

`history.mjs` keeps signatures and outcomes in the private `attempts` store. A match is shown as a hint and never applied. A revoked patch is no longer shown.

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
| Reproduce and classify | 178 (174 to 185) | 181 (177 to 190) | 1.0 |
| Reproduce, repair and verify | 1736 (1661 to 1774) | 2658 (2647 to 2802) | 1.5 |

Reproducing runs only the failing test. Verification runs up to 40 related tests, and lists the rest as not run.

## Limits

- Passing tests do not prove a repair. Behavior without a test can still be wrong.
- Taking back a change can remove something that was wanted. The report says how many regions it takes back.
- The copy is isolated by process only. Node denies file writes, child processes and reads outside the copy. Where Linux process namespaces work, it cannot send a signal to a process outside the copy. The network is blocked where Linux user namespaces work, and the receipt says `unverified` elsewhere. This is not a sandbox for hostile code: code under test can print false results.
- Only `node:test` files with the `.mjs` extension are supported.
- `ci` evidence uses the shape of the GitHub packets of #15. The two are not connected yet.
