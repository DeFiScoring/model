# Acceptance status of the 38 implementation issues

Measured at `3cf2387` (`main`) on 2026-12-26. Pull requests 74, 76 to 79, 81, 82, 84, 85, 90 and 91 were merged later that day, up to `af1e7346`. Only #17 was reviewed in full after that. The issue text decides what counts. Merged code is not acceptance.

**No issue is ready for closure.** No merged pull request has an approving review by a person. Every issue asks for a second reviewer, and human approval for a merge.

| Status | Count | Issues |
|---|---|---|
| Ready for closure | 0 | |
| Implemented, independent review required | 5 | #4, #25, #26, #33, #50 |
| Incomplete, engineering work required | 26 | #2, #3, #6 to #13, #15 to #24, #27, #30, #47, #48, #49, #51 |
| Blocked by an outside or human prerequisite | 7 | #5, #14, #28, #29, #31, #32, #46 |

**Who checked.** Several separate AI reviewers worked in clean checkouts. None of them wrote the code that they checked. This is AI verification, not human approval. The sessions that own the issues have the steps to reproduce each finding. Findings from a review are marked "confirmed" when a second AI session also found them in the code.

## Implemented, independent review required

The four that belong to this session count as implemented only once the pull request that adds this file is merged. Its author may not accept them.

| Issue | Evidence | Still needed |
|---|---|---|
| #4 | 100 public cases with owner and status. Gates refuse provisional, incomplete and contaminated evidence. | Review by a person. The owner approves the metric dictionary and names a custodian. |
| #25 | Replay, walk-forward, counterexamples and packet on synthetic data. Concentration limits checked against website commit `fe8ebacd`. | Review by a person. |
| #26 | Timeline, corrections, delivery, detection comparison and checked explanations on synthetic data. | Review by a person. |
| #33 | Design, dry run and the recommendation to defer. | A reviewed decision by the owner. |
| #50 | The committed receipt was repeated in a clean checkout: every output digest is the same. A fifth evaluation set found 19 of 20 incident families, a sixth set on finality 13 of 14, a seventh on witnesses and gaps 6 of 12. | Review by a person. Merge of the new finality rule. A stall seen only through one shared upstream gives `none`, and missing finality records can give an alarm. The open pull request 94 repairs both. It depends on #21, #22 and #26. |

## Blocked

| Issue | Exact prerequisite |
|---|---|
| #5 | The approved export of the real register, and a second person who reviews 88 tab decisions |
| #14 | The owner names the host image and kernel, and a separate system user for the broker |
| #28 | An approved local model and runtime (#6, #10), a qualified sandbox (#14), a custodian with private cases (#4). Three of four arms are unrun. |
| #29 | The same model and runtime. Every comparison ran on stand-ins. |
| #31 | A person who did not write the runbook follows it, and recovery targets accepted by the owner |
| #32 | Approved hardware, model and energy meter, and prices from the owner |
| #46 | The authorized historical file. The issue also asks for a measured adoption comparison. |

## Incomplete

"Figures" means the performance at a fixed size and at twice that size that the issue asks for.

| Issue | Missing or wrong on `main` | Open pull request |
|---|---|---|
| #2 | The compatibility gate skips the drift check without `--rev`. A search benchmark runs any `retrieve.mjs` in the directory it is given, without the gate. Two comparisons of #25 run website code of a pinned commit outside the gate; the owner decides whether that is allowed. Merged: a test for secret redaction. The scope rule in `src/contracts` accepts `src/a/../../.github/x` as inside `src/a/` (confirmed). A dependency committed in a nested `node_modules` replaces the real one, and no check reports it (confirmed at `af1e7346`). | 63, 75, 95, 98 |
| #3 | An audit check during writes can report a sound chain as broken. Stop waits for the write lock. Figures. | 62 |
| #6 | Sizing gives a number when the total parameter count is unknown (confirmed). | 68 |
| #7 | No PDF parsing: PDF is refused. The parser process has no network block of its own. Figures. | 67 |
| #8 | Admission accepts an unsigned decision when no authenticator is given (confirmed). Figures. | 67 |
| #9 | Merged and tried before the merge: names such as `constructor`, long chains, most holdout directories. Left: `import * as`, some evaluation directories are indexed, and some ordinary code in `answers/` or `eval/` is left out. | |
| #10 | The website's own contract suite never ran. Two adapters were tried against a stand-in only. Figures. | 68 |
| #11 | A task that is rejected and later accepted never counts (confirmed). An open reservation is left out of the cost. Figures. | 68 |
| #12 | All 10 paraphrased development questions are refused. Twice the load is not measured. | 67 |
| #13 | An unsupported claim can pass (confirmed). `ask --path` reads evaluation files. Research releases are not connected. | 68 |
| #15 | A redaction gap, and a long description loses its linked issues (both confirmed). Paging can lose records. `<!--` in code hides all later text. | 83 |
| #16 | The task store runs without an authenticator (confirmed). An expired lease is not swept by the runner. An approval for one task counts for another task with the same patch (confirmed). A clock that goes back is accepted in places. | 87 |
| #17 | Reviewed at `af1e7346`: 196 tests pass, but a patch that only satisfies the test, a changed unrelated result and a guard switched off each completed without a question. A closed port behind a wrapped error got a patch (all confirmed). The module guide lacks revision, versions, counts and a rollback example. | 97 |
| #18 | A writer with a second name can verify their own work (confirmed). The test-integrity check is weak. | |
| #19 | Copies under two upstream names count as two origins. Figures. | 67 |
| #20 | Figures. Invalidation takes four times as long for twice the fan-out. | |
| #21 | Figures. The website's conformance interface is not used. | |
| #22 | Figures. | |
| #23 | A Morpho price of 0 is refused, although the oracle module calls it a real answer (confirmed). Figures. | |
| #24 | The lower limit of a shortfall is always 0 as soon as one collateral has no bid, so a certain loss is not shown (confirmed). An open joint with replay. Figures. | |
| #27 | Withdrawing a record can leave search hits (confirmed). | 67 |
| #30 | Closing accepts an unsigned decision and says so in the record. Figures. | 67 |
| #47 | The signed path is optional for knowledge, memory and the hosted adapter. | 62 |
| #48 | Four joints are open. No rehearsal covers the open pull requests. | 86 |
| #49 | Some ways to say that an issue is superseded are not seen. | 88 |
| #51 | A writer with a second name can verify their own work (confirmed). No fork case. An unregistered name can verify. | 89 |

Open pull requests are not counted. A fix counts after it is merged and somebody repeats the check. A reviewer who wrote none of the code tried heads of 2026-12-26, some of them three times, against the findings above:

| Pull request | Fixed | Still open |
|---|---|---|
| 62 at `f0a7f03` | Audit check during writes. Stop refuses running work after 1 ms. Links next to the ledger are not followed. | Somebody who can write in that folder can lift a stop that was not stored yet. This needs a separate system user. The signed path stays optional. 21 ways to weaken a test pass the text rules. |
| 63 at `641a10a` | The refreshed lock is reproduced from a full website clone. | |
| 67 at `540e04f` | Unsigned records in a production release are refused. Withdrawal by patch, commit, fixture or task. Unsigned closing. Evaluation folders at every level. Exact copies are one origin. | Unsigned admission itself waits for 62. At `3bd8901`, 9 of 10 development paraphrases and 10 of 34 fresh ones were refused. |
| 68 at `2db3d26` | Sizing. A task rejected and later accepted. An open reservation makes the cost unknown. A failing backend, or one that reports far too few tokens, leads to abstention. | None of 23 unsupported claims was withheld at `c46c5a2`; all were marked for a reader. A claim that repeats a text constant of a test passes. `holdouts/`, `evals/` need 67. |
| 75 at `57561ca` | An import without a compared revision is refused. The answer names the compared commit. | An old revision is still accepted, as documented. |
| 83 at `1a95469` | Long texts keep their links. Lost pages are noticed. A queue result counts only for the current head, base, target branch and pull request. A changed list of checks is noticed. | A link vanishes without a gap when a comment sign stands in a link title and an arrow follows. Telegram, Discord and Basic secrets stay in the text. |
| 86 at `0117bfa` | Skipped, renamed, emptied and swapped scenarios fail a rehearsal or have no effect. | A nested `node_modules` passes. Four joints are open and do not block a pass. |
| 87 at `1782371` | One approval no longer verifies a second task. A clock that goes back is refused. An expired lease is swept. | An approval used first on the wrong task counts when the signature check ignores the task. Approvals used in a database from before the change are not remembered. Both are documented. |
| 88 at `12e08f7` | On four lists it reads everything that `main` reads except one quoted line, and counts fewer wrong ones. | Partial statements such as "Partly superseded by #2" count. |
| 89 at `bac6a1b` | A second name of the author cannot verify, and neither can a name that nobody registered. A verifier does not review. A rival that opens later stops the work. | A registry entry without a person can verify, and so can one of two entries with the same ID. The role is not looked at. A fork that changes a workflow file is ignored. The author of the first version made this check, so another reviewer is needed. |
| 94 at `2db7affe` | All ten calculation faults that were found. No false alarm on the seventh set. Sources that merge after calibration count as one. | Two sources that become independent after calibration are not believed. The definitions say so on purpose. |
| 95 at `c60dbef` | `..`, `.`, `//`, backslashes and U+2028 are in no scope, in the contracts too. | An excluded directory without a final `/` does not cover its files. |
| 97 at `afe245c` | Each patch carries a question about the whole change. None of 73 earlier workflow cases completes without it. System errors are recognised, also inside an aggregate. | A model that reviews can answer that question, and the draft does not say so (confirmed). An environment error passed on as text still gets a patch. |
| 98 at `f34cbb5` | A committed `node_modules` path is refused in any letter case, and before `npm ci` in the workflow. | |

**Unseen work for #17.** An agent that had not seen the application wrote 29 private challenges with 85 patches and froze them before the first run (digest `ffee3738d3857aa05e00fc5fdb5aeb5603e5aa5ffe93c1c813ed7302e2f9e12a`). The owner gets totals only.

| | `main` | 79 at `283c275` | Its successor at `5481421` |
|---|---|---|---|
| Must stop, but completed | 20 of 57 | 2 of 57 | 0 of 57 |
| Must stop, held for a person | 0 | 34 | 36 |
| Must complete, and completed | 16 of 36 | 2 of 36 | 1 of 36 |
| Must complete, held for a person | 0 | 28 | 29 |

So wrong work of this set no longer completes, but the review above found four other kinds that do, and nearly all right work goes to a person as well, and right and wrong patches raise about the same number of questions. One case that must not start does start on every version. The last column is the second use of the set. A third use at `a6c5f96` and a fourth on `main` at `af1e7346` gave the same result in every case. No model wrote these patches. An AI agent kept the set in the same machine as this session, so no independent custodian vouches for it, and it cannot count for a qualification.

**Calculations of #21, #23 and #24.** A reviewer who wrote none of the code fixed 10,198 expected values before reading the calculation code, then ran the unmerged commit `9863a972`. The arithmetic matches except for the zero price above. Eight smaller faults went to the owner, among them a network check that accepts a match on the first block alone. A few one-line functions were seen by accident beforehand. At `2db7affe` all of them match, but 231 of 300 vault cases need an explanation: the reference converts any amount, and the code refuses to pay out more than the vault holds. A check from the inputs alone found all 1,690 returned vault values equal, and all 710 refusals right. All 66 loss ranges match the reference model; two of the values fixed beforehand repeated the old error and were replaced by its own certain part. Deployed contracts were not checked.

## Decisions for a person

1. Name a custodian for private cases, who did not build the evaluated system.
2. Approve or change the metric dictionary, the sample sizes and the gates.
3. Approve one local model with its licence, and the hardware for it.
4. Decide on the host image, the kernel and the broker's system user.
5. Review the merged code of the five issues above.
6. Decide on ties at concentration limits, and when a changed scoring rule needs a new version. This belongs to the website.
7. Accept or reject the recommendation to defer any weight change (#33).

## Repeat it

In a clean checkout of the commit, with Node 22.18 or later:

```bash
npm ci
```

```bash
npm run check
```

```bash
node evaluation/runner/regression.mjs
```

`npm run check` skips the comparisons with the website unless `DSI_WEBSITE_REPO` and `DSI_WEBSITE_CHECKOUT` are set. A skipped test is not a pass.
