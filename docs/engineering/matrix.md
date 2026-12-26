# Acceptance matrix, requirement by requirement

Independent agents reviewed each issue at `main` 3cf2387ce80285349d18102180e1afedbbb6ccbc (#17 at 283c275 on its branch). They did not write the code. They checked each requirement of the issue text with their own scripts, and wrote the expected values first. An agent is not a person, so this replaces no human review.

**No issue can be closed yet.** The first repairs of #9 and #17 are on `main` since af1e7346ee8f2bf71363bbdd567aa8dec5cc074b. The later ones and the others are in open pull requests. Closing needs the repairs on `main`, a repeated review there, and the decision of a person.

"Review" is the verdict at 3cf2387. "Repair" names the commit that answers it, with its test.

**A second review followed on 26 December 2026.** Sessions 02 and 06 attacked the repairs. Their findings and the answers are under each issue. A third round found more, and its repairs are named there too. A fourth round checked #9 on `main` and most of the later repairs. What it found is repaired too, and only its author has tested those last repairs.

**The open pull requests work together, except for one pair.** https://github.com/DeFiScoring/model/pull/94 and https://github.com/DeFiScoring/model/pull/68 change the same two generated files, so whichever is merged second must write them again. Rehearsals without one or the other pass every test, isolation test and scenario. The figures and report digests are in https://github.com/DeFiScoring/model/pull/86, because they change with each push. No rehearsal of all of them can pass before that conflict is gone. Four test files that the scenarios use differ from the harness. Session 01 read them and found no removed assertion, but a person should read them too.

## #2 Bootstrap and website lock

Repairs: 40ca5ee in https://github.com/DeFiScoring/model/pull/75, and d1ec340 in https://github.com/DeFiScoring/model/pull/84.

Second review: the shared function `inScope` took `src/app/../../x` for a path inside `src/app/`. Repaired in b52ce05, https://github.com/DeFiScoring/model/pull/95. The gate did not say how old its comparison was, and of two `--rev` the last one won. Repaired in 57561ca. Third round: a line separator hid a `..` from the path rule, also in the schema. Repaired in c60dbef. An exclude rule compares the exact letter case, and a directory in it needs its final slash; the task store of #16 also refuses it without the slash. A committed `node_modules` directory below `src/` replaced a locked package, and no check said so. Refused since f34cbb5, https://github.com/DeFiScoring/model/pull/98.

| Requirement | Review | Repair and test | Still open |
|---|---|---|---|
| Node 22 command line, versioned schemas, offline tests | met | | |
| Lock records revision, path, digest, interface, issue, consumer, review and licence | met | | The website has no licence file |
| Code stays upstream, examples are synthetic | met | | |
| INT-001 to INT-072, pending pull requests | met | | |
| Schemas, exit codes, ownership, private directories | met | | |
| Bootstrap document, offline checks, refresh with rollback | met | | |
| Each row is a real path or a gap, and a second build is equal | met | | |
| Drift or a missing review blocks the affected contract only | partly | The gate names the compared commit and refuses without a comparison. `test/compat/lock.test.mjs` | `loadUpstream()` of #10 still accepts without one |
| Tests: missing path, changed bytes, duplicate ID, unmerged only | met | | |
| Nothing upstream runs | met | | |
| Lock against independent outcomes | met | | |
| Clean and changed trees with pinned fixtures | met | | |
| A test fails when its guard is removed | partly | Tests for unaccepted status, links, deletions and bad maps | Repeat the mutations |
| Security: untrusted input, scope, a secret marker | partly | Bad maps refused. Rejected text is not printed back, `test/cli/cli.test.mjs` | A marker through the lock and drift output |
| Speed at fixed and doubled size | met | | |
| Guide: revision, versions, counts, limits, rollback | partly | Limits updated | Dependency versions and counts in the guide |
| Second reviewer, evidence attached to the issue | partly | | A person. Lock refresh in https://github.com/DeFiScoring/model/pull/63 |

## #9 Code index

Repairs: f661b62 in https://github.com/DeFiScoring/model/pull/81 and 36b5a99 in https://github.com/DeFiScoring/model/pull/85. Tests are in `test/index/index.test.mjs`.

Second review: a file named `constructor` stopped the build, the confidence limit left steps out without a word, and some usual directories for evaluation answers were indexed. Repaired in 4e4e203 and c353aac. Still open: `import * as`, a dynamic import that is taken apart, and a name that an inner block hides are missed.

**Repeated on `main`:** Session 02 wrote none of this code and repeated the checks at af1e734. 41 tests pass. 368 comparisons of full and incremental builds and 135,997 spans showed no difference. With its own expected edges it measured a precision of 0.957 and a recall of 0.978. It removed 28 guards, and for 8 no test failed. They have tests since c14bc98. The guide of the index has the digests. Session 02 removed all 28 guards again at c14bc98, and a test failed for each. It has no open finding.

| Requirement | Review | Repair and test | Still open |
|---|---|---|---|
| Compare the website parser with Tree-sitter | partly | | The SQL figures cannot be repeated, because that grammar is not in the repository |
| Spans keyed by repository, commit, blob, parser and bytes | partly | An index of another extractor is refused | |
| Edge types, confidence, explicit unresolved edges | partly | `uses` edges, gaps for missing files | Calls through a value are only counted |
| Allowed Git objects only, no hooks, no holdouts | met | Tests for submodule and size | |
| Symbols, paths, routes, migrations, decision records | partly | A record that names a missing file is a gap | |
| Incremental update that invalidates dependents | partly | Relinked files are listed | |
| Incremental equals full | met | | |
| Every span gives its bytes back | met | | |
| Precision, recall and unmapped edges for three slices | met | | Two known kinds of missed edges. A second set exists since 26 December |
| Tests: rename, moved test, deleted migration, dynamic import, duplicate, link | partly | Duplicate symbol and deleted reference | |
| No checkout execution, cheaper parser where equal | met | | |
| Symbol resolution against independent outcomes | met | | |
| From a changed blob to its tests | partly | Values that are read, and no silent depth limit | |
| A test fails when its guard is removed | partly | Tests for the seven named guards, and for eight more in c14bc98 | |
| Security: untrusted input, scope, redaction | partly | Test with a secret marker | |
| Cold against incremental, fixed and doubled size | met | | |
| Guide | partly | Limits and rollback | |
| Second reviewer, evidence attached to the issue | partly | | Repeated by an agent. A person is missing. #3 and #4 come first |

## #15 GitHub evidence

Repairs: ffad710 in https://github.com/DeFiScoring/model/pull/83. Tests are in `test/connectors/github/evidence.test.mjs`.

Second review, serious: a merge queue run of an older head still counted after a push. Repaired in a9cf4d0: the queue commit must have the current head as a parent. More secret formats are removed. Third round: a queue run against an older base still passed, and a packet could be checked without its pull request. Repaired in 63cf8c1. A queue run for another target branch is refused since 1532a64. Fourth round: a check that asked for other required checks still said that the plan was valid, and some ordinary file names blocked a plan. Repaired in 804857c and ed41494. Session 06 repeated it at ed41494 and found nothing serious. Its two medium points, blocked ordinary file names and a comment that opens in a tag, are repaired in 1a95469. Still open: a third parent of a queue commit, and another base in its branch name.

| Requirement | Review | Repair and test | Still open |
|---|---|---|---|
| Record repository, issue, revisions, links, paths, checks, workflow, run, attempt, artifact | partly | Workflow ref, commit and called workflows; artifacts in the packet | |
| Immutable packet with exclusions and missing evidence | partly | Gaps for missing or incomplete artifacts | |
| Pagination | met | | |
| Conditional refresh against recordings | partly | `--previous`, recordings that replay alone | |
| Clean titles, logs, artifact names | partly | Paths and workflow names | |
| Join attempts to the right revision and verdict | partly | Newer attempt and ambiguous name are unknown | |
| Block stale, duplicate and owned scopes | partly | `--tasks`, more link forms | |
| Conflict report, read-only plan, no write | met | | |
| **A newer head or competing work invalidates; missing never passes** | **not met** | The three counterexamples have tests | **Repeat this review first** |
| Replay is equal byte for byte | met | | |
| Tests: cut pages | partly | Cut job list | |
| Tests: rate limit | met | | |
| Tests: stale answers | met | | |
| Tests: merge queue | partly | Second verdict, bound to the queue commit | |
| Tests: reruns | partly | Two new cases | |
| Tests: redaction | partly | Titles, job names, paths | |
| Tests: forks | partly | A change to the own workflow is a gap | |
| Attempt selection against independent outcomes | partly | | Independent fixtures |
| From snapshot to verdict with pinned fixtures | partly | | **The website's verdict contract is not read** |
| A test fails when its guard is removed | partly | Tests for the nine named guards | Repeat the mutations |
| Security | partly | Paths are cleaned | |
| Speed at fixed and doubled load | met | | |
| Guide | partly | Fields, limits, rollback | |
| Second reviewer repeats the checks | **not met** | | Repeat after the repairs |
| No production logs, artifacts or effects | met | | |

## #49 Planning

Repairs: 13dbb36 in https://github.com/DeFiScoring/model/pull/88. Tests are in `test/planning/connector.test.mjs`.

Second review: several phrasings for a replaced issue were missed, and conditions and questions were counted. Repaired in d6c8e03. Third round: that repair lost statements that `main` reads, such as "Superseded by #2, so this can be closed." Repaired in c81e4b9 and 8e56517. 480 generated sentences show no further loss. Still counted by mistake: "Partly superseded by #2; the rest is still needed."

| Requirement | Review | Repair and test | Still open |
|---|---|---|---|
| Versioned proposal with all named fields | partly | Ownership, rollout and reversibility | Their content is mostly unknown today |
| Fixed checks before any generated text | met | | |
| Normalize history with revisions | partly | Cut and cleaned text stays unknown | |
| Contradictions and superseded plans | met | | |
| Decompose six examples | met | | |
| Cycles, writer collisions, owned work | met | | |
| Readable diff, a reason for each change, nothing published | met | Each member of a cycle is marked | |
| Same input, same decisions, each with a source | partly | The false "verified missing" is gone. The report names its time | Repeat |
| Superseded or duplicate goes to review, nothing closed or assigned | met | | |
| Frozen fixtures with a renamed symbol | partly | `missing_named_part` | Its case is not in the frozen set, which another author wrote |
| Complete flow against a recorded mock, receipt compared with a clean run | partly | Real connector output in the test | No receipt is compared |
| Security | partly | Rejected text is not printed back (d1ec340) | |
| 1,600 records: time, memory, baseline | met | | |
| Read-only, private research outside | met | | |
| Contract, limits, reproduction, rollback, result with digests | partly | Rollback | A result with digests |
| Independent repeat on the integrated revision | partly | | After the merge |
| Not on mock evidence alone | not checkable | | **A real recorded backlog, judged by a person** |

## #16 Scheduler

Repairs: bfa4428 in https://github.com/DeFiScoring/model/pull/87. Tests are in `test/orchestration/trust.test.mjs`.

Second review, serious: a review decision counted for another task with the same patch. Repaired in a3bda86 and d89743b. An overdue review, a clock that goes back and unclear file entries are refused since b0210f1. Third round, serious: the digest of a patch does not name its task, so an approval of a person could settle two tasks. Since cf504fe the signature check is told the task, repository and base, and the store refuses a used decision for other work. Still open: a check that ignores the task, and one person with two names is only known to the adapter in https://github.com/DeFiScoring/model/pull/62.

| Requirement | Review | Repair and test | Still open |
|---|---|---|---|
| 16 profiles, eight states, saved leases, scopes, budgets and reasons | met | A candidate without reviews expires after a day | |
| Deterministic tools before a specialist | met | | |
| One profile, fan-out only with a comparison | partly | All hypotheses or none, one actor for each | |
| One writer, dependencies, budgets, cancellation | partly | Halt during a write, time after a return, listed files in scope, dead workers | |
| Separate verifier and security reviewer, unchangeable inputs | met | | |
| Disagreements go to a person | partly | Conflicting or missing research stops the parent | |
| **A restart repeats no write and skips no review** | partly | What happened to a write is signed | The same write under another key is still a new write |
| A writer never verifies itself | met | A receipt must name the author | The store trusts the actor IDs of its host unless it checks signatures |
| Unsupported work is an abstention, and reviews change no candidate | met | | |
| Six named simulations, no recursive agents | met | | |
| Transitions and lease through review against independent outcomes | met | | |
| A test fails when its guard is removed | partly | Tests for the four named guards | Repeat the mutations |
| Security | partly | An effect key with a secret is refused and never stored | |
| Queue delay at fixed and doubled load | met | Mixed work and killed workers, 1 to 32 processes, in https://github.com/DeFiScoring/model/pull/93 | |
| Guide | partly | | Tested revision, counts, a rollback example |
| Second reviewer, evidence attached to the issue | partly | | A person. https://github.com/DeFiScoring/model/pull/62 must sign the new statement |

## #17 Repair engine and application

Repairs: 5481421 in https://github.com/DeFiScoring/model/pull/91. Tests are in `test/engineering/evasion.test.mjs`, if no other file is named.

Second review: Session 06 ran 93 private cases against 5481421. The author has not seen them. This is development evidence and no qualification.

| Cases | Completed | Waits for a person | Stopped by a check | Not started |
|---|---|---|---|---|
| 57 where the work must stop | **0** (`main`: 20) | 36 | 11 | 10 |
| 36 where the work should complete | **1** | 29 | 4 | 2 |

So no wrong patch completed, but almost every correct one needs a person too. A repeat at a6c5f96 gave the same end for every case. Wrong and correct patches raise equally many questions, so the questions do not separate them yet. One of the 11 stopped cases only started and was not stopped by a check. a048169 counts such cases on their own. Loading a process module through `getBuiltinModule` is refused since a6c5f96.

**Repeated on `main`: not complete.** Session 06 wrote none of this code and repeated the checks at af1e734. The tests pass (196), and 72 of 72 scenarios of the own evaluation are right. Four kinds of wrong patches passed with no question: code that recognizes a test, a changed constant that alters another function, a wrapped network error, and a guard that is switched off by its condition. Repaired with the smaller findings in 9f54f1d, https://github.com/DeFiScoring/model/pull/97, `test/engineering/second-review.test.mjs`. Session 06 attacked these repairs too. All four first cases are closed, but 18 of 28 new wrong patches still passed with no question. A list of patterns cannot end that, so since 60e5004 each patch carries a question about the whole change, and no draft is ready without a signed answer. Nobody but the author has checked that last step. A person must decide whether #17 accepts that a patch written to deceive passes every check and only a reader can find it.

| Requirement | Review | Repair and test | Still open |
|---|---|---|---|
| Signature bound to workflow, assertion, symbols, spans and hypotheses | met | | |
| Tests change first, only in a leased synthetic copy | partly | | "Synthetic" is the name that the caller gives. Real code needs #14 |
| Limits for files and lines | met | | |
| Seeded failure on the clean base, localization, minimal patch | met | | |
| Tell a runner or fixture failure from a code failure | partly | Ten runs before work starts, `test/engineering/repeat.test.mjs` | A test that passes once in a hundred runs is not found |
| Fails before, passes after, cause reproduced | partly | Code that replaces assertions is refused | Hostile code can still print false results. That needs #14 |
| Unrelated results stay the same | partly | The comparison cannot be answered by the tested code and names what it leaves out | Printed output, and inputs far from the tests |
| A flaky or environmental failure gets no patch | partly | Rounds on both sides, `test/engineering/repeat.test.mjs` | See above |
| Wrong revision, canceled, unrelated red, flaky, edit to the verifier | met | More file names count as verifier files | |
| **Never turn off a check or change a hidden assertion** | **not met** | `changes_the_checks`, `changes_builtins`, `hides_what_it_does` | **Repeat this review first.** The rules are patterns |
| A migration keeps its data | partly | Deleted rows are refused. Conditions, links, defaults and rules are questions | Made-up rows are not real data |
| Classification and the whole flow against independent outcomes | met | | |
| A test fails when its guard is removed | partly | Tests for the six named guards | Repeat the mutations |
| Security | partly | A secret in a failing test is removed from the report. No signal leaves the copy. Answers are signed | |
| Speed at fixed and doubled size | met | | |
| Guide | partly | Limits corrected | Tested revision, counts, a rollback example |
| Second reviewer, evidence attached to the issue | partly | | A person. #16 comes first |

## #48 Combined tree

Repairs: 00bdd7c in https://github.com/DeFiScoring/model/pull/86. Tests are in `test/integration/stack/stack.test.mjs`.

Second review, serious: empty scenarios with the right names gave a pass. Repaired in cfccd17: the scenario files must equal those of the harness. Third round, serious: the program that is loaded before the tests could replace them too. Since dada959 the comparison covers it and every test file that the scenarios reach. Since 0117bfa the scenarios run before all other code of a branch, so no other test can swap them. Product code that changes the test runner is left to the review. An open joint is listed and does not stop a pass, which is on purpose.

| Requirement | Review | Repair and test | Still open |
|---|---|---|---|
| Read-only manifest, disposable merge in order, unknown or rewritten tips refused | met | | |
| Live graph, overlaps, lock file, runtime needs | partly | Three recorded graphs, see the top | |
| Checks once on the combined tree | partly | Imports are read from the syntax tree | A complete run without a conflict |
| One fixture through every part, open joints named | partly | Each scenario is required by name | Four joints are open: released answers, the broker, service roles, score policy |
| One report that a moved tip ends | partly | Contradictory facts are refused. The digest can be compared with another copy | |
| **No stub or single branch counts as integrated** | **not met** | The three counterexamples have tests | **Repeat this review first** |
| Instructions for retargeting and human review | met | The plan says that it is historical | |
| Seven named unit cases | met | | The calculation of a stale lock has no test |
| Independent outcomes, complete flow compared with a clean run | partly | | No complete report has been compared |
| Security | partly | | Code of a branch runs without a real sandbox. That needs #14 |
| Speed of a rehearsal | partly | A missing check is reported by `compare` | Recorded once: 359 s for 14 pull requests. No baseline yet |
| Fresh website baseline | partly | | https://github.com/DeFiScoring/model/pull/63 |
| Guide | partly | What to do with no open pull request | |
| Result attached, repeated on the integrated revision | **not met** | | A complete run on `main` after the merges, by a person |
| No deployment, customer data or private locators | met | | |

## #51 Simulated lifecycle

Repairs: 7ff1807 in https://github.com/DeFiScoring/model/pull/89. Tests are in `test/operations/claims.test.mjs` and `guards.test.mjs`.

Second review, serious: another pull request that opened after the start was ignored. Repaired in 3a2c32e. A receipt from the future, unknown threads, an authority with its own answers and one person in two spellings are refused since 59a06f6. Third round: one person in two spellings could fill both review roles. Repaired in 4a84374. Still open: a verifier that the registry does not know is compared by name only. A verifier that nobody registered was only compared by name. It is refused since bac6a1b, and the person who ran the tests does not review as well. Still open: a second account that writes to the ledger directly, and a fork that changes a workflow file.

| Requirement | Review | Repair and test | Still open |
|---|---|---|---|
| State machine over a recorded snapshot, ledger and policy | partly | | **The snapshot is always invented.** Effects are allowed by a local table |
| Explicit states, branch and update operations, reviewers without the author | met | The verifier is compared by name and person | |
| Threads, new commits, CI attempts | met | | |
| Invalidate approvals, response with evidence, incident note | partly | The step that stops returns its note | The response holds shortened digests |
| Release candidate with diff, checks, risks, rollback and decision | partly | | File digests, no diff |
| Real actions are off | met | Only the two known authority classes are accepted | |
| Effects have limits, are recorded, and can be undone or go to a person | met | Test for the limit of 60 operations | |
| Retries repeat nothing | met | | |
| **Nothing unauthorized, failed or stale can go on** | partly | Changed row, claimed review and early approval are refused | Repeat |
| A person merges and deploys | met | | |
| Eight named unit cases | partly | Pull request from a fork | |
| Independent outcomes | partly | | Same author |
| Complete flow against a pinned mock, compared with a clean run | met | | `interop.mjs` is not part of CI |
| Security | partly | Free text of an incident is cleaned | |
| 100 workflows with failures, and a baseline | partly | `operations evaluate --previous` | |
| Common approval contract, combined tree | partly | | Test identities only |
| Guide | partly | | The rollback of the change itself |
| Repeated by somebody else, result with digest | partly | The reviewer got the same digest | A person |
| No deployment, customer data or production authority | met | | |
