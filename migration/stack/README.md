# Rehearsal of the open pull requests

Do the open pull requests work together at these exact commits? This tool merges them in a private clone, runs all native checks on the result, and writes a report. It never writes to GitHub, never pushes and changes no branch.

## Run it

Use a disposable Linux machine or container, as root, with Git, Rust, Go, Python 3.12 or later, uv, `gh`, and Node for the TypeScript tools. The checks run code from every open branch of this repository. They get none of your variables, and an empty network namespace, but they can read and write files. Pull requests from forks are refused.

The checks are offline, so the packages of all branches have to be in your caches first (`cargo fetch`, `go mod download`, `uv sync`, `npm ci`). A missing package is a failed check.

```bash
git fetch origin
```

```bash
python3 migration/stack manifest --git . --repo DeFiScoring/model --out /tmp/stack.manifest.json
```

```bash
python3 migration/stack rehearse --git . --manifest /tmp/stack.manifest.json --work /tmp/stack --legacy LEGACY --website WEBSITE --out /tmp/stack.report.json
```

```bash
python3 migration/stack verify --git . --report /tmp/stack.report.json
```

`LEGACY` is a checkout of the `reference` revision in [`legacy-inventory.v1.json`](../legacy-inventory.v1.json) after `npm ci`. `WEBSITE` is a clone of the website whose `HEAD` is its current `main`. The work directory keeps the full log of each check. A log can hold data, so do not publish it.

`compare --report NEW --baseline OLD` names checks that take much longer than before on the same kind of machine.

| Exit code of `rehearse` | Meaning |
|---|---|
| 0 | Every open pull request is merged and every check passed without a skipped test |
| 1 | A conflict, a failed check or a fault between branches |
| 4 | The manifest was changed |
| 5 | Nothing failed, but something is missing, such as a scenario |

`verify` returns 4 when a branch moved, or a pull request was opened, closed or merged. Make a new manifest then.

Use `manifest --only NUMBER,...` to investigate a subset when the full graph is blocked. It checks the selected branches and their dependencies. The seal still marks the result partial. Verification also invalidates a report when a pinned join base moves.

## Without JavaScript

This copies the combined tree of a rehearsal, removes every JavaScript and Node file from the copy, and runs all checks again. It also names each line of a workflow that needs a removed file.

```bash
python3 migration/stack/removal.py --tree /tmp/stack/tree --work /tmp/removal --legacy LEGACY --website WEBSITE
```

It ends with 0 only if nothing fails, nothing is skipped and no workflow names a removed file.

## What decides

- The result is calculated from the content of the report, and `verify` calculates it again. It cannot pass with a part of the pull requests, a missing check, a skipped test or a missing scenario.
- The comparison programs of the combined tree must be the same as those of the checkout that runs the rehearsal. The scenarios come from that checkout.
- `native/rust/Cargo.lock` is calculated. When only this file conflicts, the merge continues and Cargo writes it again. The row names it under `recalculated`.
- A base branch that is no pull request may only join others with merges. Work of its own is refused, because no pull request would show it. A merge commit can still hold a change, so a reviewer has to look at such a branch.
- The audit finds faults that no single branch shows: two crates, commands or schema identifiers with one name, a package version outside the workspace, an unknown role, an action without a fixed commit, a store with two writers.

The digest is not a signature. Whoever writes a false report can also write its digest. Compare it with one from another place (`verify --expect DIGEST`) or repeat the rehearsal.

A pass approves nothing and qualifies nothing. A person reviews and merges.

## Scenarios

`report.py` names twelve end-to-end scenarios. Eleven are those of the JavaScript version. No rehearsal can pass without all of them. `scenarios.py` has eight, which go through an installed `dsi`:

| Scenario | Goes through |
|---|---|
| 1-2: a question about indexed code gets one claim with a verified citation, and an invented quote gets none | `dsi`, the index of Go, the assistant of Python, a scripted model on a local port |
| 1-3: research and code answer one question, with a citation for each | The same, with a signed synthetic release |
| 3: restricted research reaches no model | The same |
| 3: ordinary internal research is answered when the authority allows each request. Without an authority, or with restricted text, no prompt leaves | The same, and `dsi-authority` of Rust with a signed session |
| 5: an instruction in research never reaches the model, and the authority refuses seven requests of an analyst | The same, and `dsi-authority` of Rust with a signed session |
| 4, 6-9: a failing test becomes a repair, an independent receipt and a draft that waits for a person. A patch that only satisfies the failing test is rejected. Without an authority nothing is written, and the writer cannot verify its own work | `dsi repair` of Go, `dsi-authority` and `dsi-review` of Rust, and the probed jail with hidden cases |
| 10: a revoked passage leaves the evidence, the prompt and the answer | The same |
| 12: a changed website file makes the lock stale | `dsi` |

```bash
python3 migration/stack/scenarios.py --dsi PREFIX/bin/dsi --checkout DIR
```

Without `--checkout`, this checkout has to be the one that the installation was built from. The scenario of the repair needs root on a machine that can be thrown away, and Node in a place that only root can change. It is the only one that uses Node, because the synthetic product is written for it. Its `review.py` makes the keys of all people for one run, and `signer.py` signs with them. **This is no signer for real keys.** A person has to decide on one.

The check `service-tests` (`services.py`) runs the Go tests that need the installed `dsi-authority`, `dsi-intelligence` or `dsi-isolation`. It finds them by their `//go:build` line, and probes the jail first. They are not part of `go-tests`.

The check `python-with-go` runs the Python tests again with indexes that the Go program builds. A test that is skipped there counts as skipped only if it did not pass in `python-tests`.

The check `website-comparisons` (`comparisons.py`) builds the Rust examples `source_answers` and `lending_trace` and compares them with the website at two pinned commits: verification of lending, live lending arithmetic and the chain source. The evaluator's own tests use stand-ins for these programs. It runs in "Native integration" only.

The job "Native integration" runs these three, the Python tests with the installed authority, the command lines and the scenarios for every pull request:

```bash
python3 migration/stack/integration.py --work NEW --legacy LEGACY --website WEBSITE
```

Four more are inside one part, so named tests of that part show them (`SHOWN_BY` in `report.py`). They count only when every named test passed in the same rehearsal:

| Scenario | Tests |
|---|---|
| 7-8: a store checks the signatures of its reviewers | `TestReviewsAreSignedByAPort` in Go |
| 4: an issue becomes a read-only task. The reader cannot queue it, a model cannot either, and the task cannot write | `TestAGitHubIssueBecomesAReadOnlyTaskThatOnlyTheOrchestratorAdmits` in Go |
| research without a score: exact amounts are calculated twice, a wrong method is blocked, and no score is made up | `research_without_a_score_is_validated_without_inventing_one` in Rust |
| 11: a killed writer, and the old writer stays out | `TestAKillAtEveryPointLosesNothingAndRepeatsNoWrite` and `TestALateWorkerCannotWriteAfterItsLease` in Go |

A branch can change these tests. The rehearsal sees only that they passed, so a reviewer has to read them.

The integrated report requires the installed specialist, its four-language identity comparison and the Python suite with Go indexes. An omitted or unrun check leaves the report incomplete. Reproduce earlier reports with their original verifier for historical comparison, and rerun them before relying on the current gates.
