# Stack rehearsal

Issue: #48. Status: provisional. Nothing here is qualified, and nothing here approves a pull request.

The rehearsal answers one question: do the open pull requests work together at these exact commits? It merges them in a private clone, runs the repository's own checks on the result, and runs end-to-end scenarios that need several areas at once. It never writes to GitHub, never pushes and never changes a branch.

## Run it

Use a disposable Linux machine or container, as root, with Node 22.18 or later and a full clone. The rehearsal runs code from every open branch of this repository. It passes on no variable or credential of yours and refuses pull requests from forks, but it is not a sandbox: the network block in the tests covers Node only. The isolation tests build a kernel jail, so without root they fail, and a failure is the correct answer there.

```bash
git fetch origin
```

Fetch the website clone too. Its `origin/main` decides whether the lock is stale.

```bash
node test/integration/stack/cli.mjs manifest --git . --repo DeFiScoring/model --out /tmp/stack.manifest.json
```

```bash
node test/integration/stack/cli.mjs rehearse --git . --manifest /tmp/stack.manifest.json --website WEBSITE_CLONE --out /tmp/stack.report.json
```

```bash
node test/integration/stack/cli.mjs verify --git . --report /tmp/stack.report.json
```

`manifest` and `verify` read GitHub with `gh api` and `git ls-remote`. `rehearse` runs offline, except that the first `npm ci` reads the registry. Add `--node FILE` to use another Node binary, and `--only 41,44` for a subset. A subset can never pass. `compare --report NEW --baseline OLD` lists a time or memory use that grew by more than half on the same runtime.

| Exit code | Meaning of `rehearse` |
|---|---|
| 0 | Every open pull request is merged and every check passed without a skipped test |
| 1 | A conflict, a failed check or an audit fault |
| 4 | The manifest was changed |
| 5 | Nothing failed, but something is missing: a stale website lock, a check that did not run, a subset |

`verify` returns the code of the result for a report that still holds, so a failed report never looks like a success. It returns 4 when a tip or base moved, a branch or pull request went away, or a new pull request was opened. Make a new manifest then. A report is never patched.

## What a report holds

- the manifest: every base and tip as a full commit ID, in dependency order;
- one result for each merge, with the paths of a conflict, and what a conflict blocks;
- whether another merge order gives the same tree;
- each check with its outcome, test counts, and the names of failed and skipped tests. Messages and paths of a failure are left out, because they can hold data;
- the static audit of the combined tree, the Node floor and the state of the website lock;
- time, bytes and peak memory. They are outside the digest, because they differ between two runs. Peak memory is the sum over all processes of a check and counts shared pages more than once.

The result is calculated from these facts, and `verify` calculates it again. A pass needs each scenario below by name, every other check, and facts that agree with each other. So an empty scenario file, a single branch or a skipped test cannot be labelled a pass by accident.

**The digest is not a signature.** Somebody who writes a false report can also write its digest. Compare the digest with one from another place (`verify --expect DIGEST`), or repeat the rehearsal: the same manifest gives the same digest. Times and memory are not covered at all.

With no open pull request, `manifest` describes `main` alone, and a rehearsal then checks the integrated revision.

## Scenarios

`flows.mjs` uses the real modules of each area. It is skipped, with the names of the missing parts, on a branch that does not have them all. In a rehearsal a skip is a failure.

| Scenario | Areas joined | What is a stand-in |
|---|---|---|
| Approved research and indexed code give one cited answer | #5, #7, #8, #9, #12, #13, #10, #11, #3 | Synthetic research, scripted model, one cleared role (see below) |
| Restricted research reaches no model; ordinary research is answered | #3, #8, #10, #12, #13 | |
| Hostile text in research is data; unauthorized operations are refused | #3, #5, #12, #13 | |
| A GitHub issue becomes a read-only task | #15, #16 | Synthetic GitHub |
| Failing test → repair → independent check in the jail → draft for a person | #17, #16, #14, #18, #3 | In-memory GitHub, synthetic keys |
| A repair runs against a store that checks reviewer signatures | #17, #16, #3, #18 | Synthetic keys |
| A revoked passage leaves search, citations and answers | #8, #12, #13 | |
| A killed writer: the task resumes and the old writer stays out | #16 | A real process, killed |
| A changed upstream file makes the lock stale | #2 | Synthetic product |
| Research without a score is validated | #24, #25 | Proposed interface |

## Results without a score

`src/validation/replay.mjs` (#25) needs `score`, `grade` and `state` for every entity. That is right for a scoring model. The results of #22 to #24, such as a clearing payment, have none, so they cannot pass through it. Inventing them would break the boundary of the programme.

`calculation.mjs` proposes a separate interface, `dsi.calculation-replay/1`:

- the manifest pins method, evidence class, time, evidence, input, units and assumptions. Only `deterministic_calculation` is accepted, because there are no fields yet for the uncertainty of an estimate or the seed of a simulation;
- a value is an exact decimal or fraction string. A JavaScript number is refused;
- `abstained` with a reason is a result, and it has to match the reference too;
- a metric named like a score, grade, rating or recommendation is refused, and a result has no room for any other field;
- a calculation that throws is recorded by its case, without the message;
- the report claims no score and no qualification.

It is a proposal inside this test area. The owner of #25 decides whether to adopt it.

## Scenario files

The combined tree runs its own scenario files, and any pull request could replace them. So the report compares them with the files of the harness that runs. This covers the scenarios, the program that is loaded before them and every test file that they reach. With another digest the result is `incomplete` with `scenarios_differ_from_this_harness`, and the command names each file that differs.

An honest pull request can change these files too. Then a person reads the listed files and runs the rehearsal again with `--scenarios DIGEST`. The report then says `stated` and lists the files, and both commands print this. Take the digest from your own reading, never from the author of the pull request.

The scenarios run directly after the installation, before any other code of a branch, and the files are compared before and after. So another test file cannot swap them.

This does not protect against product code that changes the test runner. The review of that code has to find it. The joints are found by looking at the text, so they show what is missing and prove no connection.

## Open joints

`joints.mjs` checks places where two areas are each complete but do not meet yet, and the report lists them. A comment does not count as a connection. An open joint does not fail a rehearsal, because the code that exists does work together. It does mean that a person cannot use that path yet, so do not read a passed rehearsal as a finished product.

See [merge-plan.md](merge-plan.md) for the order, the blockers and the rollback.

## Rollback

Remove `test/integration/stack/` and `docs/integration/`. No other file depends on them.
