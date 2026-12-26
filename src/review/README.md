# Independent patch verification

Issue [#18](https://github.com/DeFiScoring/model/issues/18). Status: **provisional, not qualified**. It has automated tests and no independent review. It has never contacted GitHub.

It checks a patch without trusting the writer and prepares a draft for a person. It cannot submit, merge or deploy anything.

## Steps

1. The writer's leased job returns changed files. `makeCandidate` fixes them to one repository and one base commit. The digest covers every path, mode and byte.
2. `verifyCandidate` reads the base from Git objects and runs the static checks. If one fails, no code of the patch runs.
3. It runs the verifier's own cases on the base and on the patch, in a fresh workspace of its own runner. The patch is read-only there.
4. It checks two signed reviews: code and security.
5. It signs a `dsi.receipt.v1`.
6. `buildBundle` writes the draft text and lists what blocks submission.
7. A person signs one approval for that bundle. `submitDraft` uses it once, against the in-memory mock only.

## Checks

| Check | Fails when |
|---|---|
| `candidate.applies` | A file does not change, or its name collides with another |
| `scope.write` | A file is outside the task's write scope, or the budget is exceeded |
| `scope.protected` | CI, ownership, agent instructions, policy or contracts change |
| `dependencies.unchanged` | A manifest or lock file changes. A person makes that change separately |
| `tests.integrity` | A test is deleted, skipped, thinned out or cut short |
| `redaction.scan` | A secret, email or wallet address is added |
| `holdout.isolation` | The patch contains the verifier's markers or expected answers |
| `security.rules` | A blocked pattern is added. Other risky patterns are listed for the person |
| `case.*` | See below |
| `review.code`, `review.security` | A review is missing, negative, out of date, for another patch, or by a participant |

A `regression` case must give a wrong result on the base and the exact expected output on the patch, every time. A `preserve` case must be right on both. The plan needs at least one required regression case.

Missing evidence is `not_run`. The result is then `incomplete`, never `passed`.

## Interface for writers (#17)

Pass the `files` from `openLeasedWorktree().finish()` to `makeCandidate`. The verification plan belongs to the verifier. Do not give it to the writer. `findings` holds only codes and paths, so it may go back to the writer.

## Kinds of evidence

`evidenceReport()` lists what stands behind a patch and what is missing. It never says "qualified".

| Kind | Counts as |
|---|---|
| `automated-test` | A registered verifier ran it and signed the receipt |
| `model-review` | Nothing. A model says so, unsigned or not independent |
| `independent-agent-review` | A signed review by a registered model or tool that is neither author nor verifier |
| `human-review` | The same by a person. A review, not an approval |
| `human-approval` | Only the ledger of `src/authority` can say so |

`handoff()` gives a second verifier the revision and digests to repeat the verdict. It never holds the plan, because the author could read it there.

## Independence

Pass `identityOf` from the trust policy. Then a second name of the author is still the author, and one person cannot give both reviews. Verification, reviews and the evidence report refuse without it. An answer that is not a text counts as not registered. `submitDraft` takes the registry too, but compares only names if it is missing. `submitBundle` of `src/authority` always passes it.

Writer, verifier, reviewers and submitter must be different actors. The broker enforces this per task for writer, verifier and submitter.

## Submission

| Situation | Result |
|---|---|
| The same draft already exists | `already_submitted`, no approval used |
| The base branch moved | Refused, approval still usable |
| The reply is lost | One lookup. `reconciled` if the draft is there |
| The call failed | Approval is spent. A person signs again |
| The transport is not the mock | Refused |

## Time

`node test/review/fixtures/measure.mjs` verifies one small synthetic patch five times with real isolation, on a disposable machine. Each time includes six runs of the verifier's cases. One run on a small cloud VM:

| Files in the patch | Median | Longest |
|---|---|---|
| 1 | 1.22 s | 1.28 s |
| 3 | 1.22 s | 1.24 s |
| 5 | 1.26 s | 1.28 s |

The project's own tests are not part of this.

## Test run

`DSI_REQUIRE_ISOLATION=1 node --import ./test/support/no-network.mjs --test test/review/*.test.mjs` at `ba1bcfe67cd70e988fa8431cfc9e70337c61c000`: 36 tests pass, 0 fail, 0 skipped, with real isolation on a disposable VM and Node 22. The author ran it. The guards for registries that give no plain name came later and are not in these counts.

Runtime dependencies in this repository: `ajv` 8.20.0 and `@vscode/tree-sitter-wasm` 0.3.1. All fixtures are made up inside the tests, with keys that exist for one run only. Digests and deviations of a run are in its pull request.

## Rolling back

This module stores nothing. `git revert` takes a change back. Receipts that are already signed stay readable, but verify a patch again if the change closed a gap: a receipt does not show which version of these rules made it. Withdraw the verifier's key if its receipts must no longer count.

## Not qualified

- **Real GitHub behaviour.** The mock proves this code, not the service.
- **Dependencies.** The jail has Node and a few shell tools. A project that needs `node_modules` cannot run its suite yet.
- **Static rules** find known patterns. The checks for weakened tests are a hint, not proof: they read text and do not know which assertions run. So a weaker assertion with the same count passes, and so does one inside `try` or in a function that nobody calls. A quote inside a regular expression shifts what the checks take for a text, so assertions can be moved into a string unnoticed. A sound patch can fail too, for example with a new `skip:` field in its test data. That is what the code review is for.
- **Special-cased patches.** A patch that recognises the verifier's inputs can still pass.
- **Independence** depends on the registry. Two registrations for one model or person are not detected.
- **Python and Solidity** patterns exist in the rules, but only JavaScript was exercised.
