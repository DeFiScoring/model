# Acceptance status of the 38 implementation issues

Measured on 2026-12-26. Issues marked "repeated" were checked against their full text in a clean clone of `main` at `046a76a610e18ffe4ddb4553550701eeeb4c259e`. The others were measured at `3cf2387`. The issue text decides what counts. Merged code is not acceptance.

**No issue is ready for closure.** No merged pull request has an approving review by a person, and every issue asks for that and for a second reviewer.

| Status | Count | Issues |
|---|---|---|
| Ready for closure | 0 | |
| Implemented, independent review required | 7 | #4, #16, #25, #26, #33, #48, #50 |
| Incomplete, only records are missing | 9 | #3, #7, #8, #12, #18, #19, #22, #23, #30 |
| Incomplete, engineering work required | 15 | #2, #6, #9, #10, #11, #13, #15, #17, #20, #21, #24, #27, #47, #49, #51 |
| Blocked by an outside or human prerequisite | 7 | #5, #14, #28, #29, #31, #32, #46 |

**Who checked.** Several separate AI reviewers worked in clean checkouts. This is AI verification, not human approval. This session wrote the first version of #20 to #24 and #51, and all of #4, #25, #26, #28 and #33. Reviewers that it started checked #20 to #24 and #51, so another party must confirm those. The sessions that own the issues have the steps to reproduce each finding. "Confirmed" means that a second AI session repeated it.

## Implemented, independent review required

The four that belong to this session count as implemented only once the pull request that adds this file is merged. Its author may not accept them.

| Issue | Evidence | Still needed |
|---|---|---|
| #4 | 100 public cases with owner and status. Gates refuse provisional, incomplete and contaminated evidence. | Review by a person. The owner approves the metric dictionary and names a custodian. |
| #16 | Repeated: every criterion and test case holds with the reviewer's own inputs. 65 tests and 14 own cases pass. | Review by a person. Without an authenticator, unsigned reviews still end a task as `verified`; only the reason differs. Databases from before `cf504fe` do not remember used approvals. |
| #25 | Replay, walk-forward, counterexamples and packet on synthetic data. Concentration limits checked against website commit `fe8ebacd`. | Review by a person. |
| #26 | Timeline, corrections, delivery, detection comparison and checked explanations on synthetic data. | Review by a person. |
| #33 | Design, dry run and the recommendation to defer. | A reviewed decision by the owner. |
| #48 | Repeated: both criteria hold. A live check refused a report after a pull request moved. Three rehearsals of one manifest gave the same digest `4be40eb196b5517d`. | Review by a person. The rehearsal fails until the website lock is refreshed (#2). |
| #50 | The committed receipt was repeated: every output digest is the same. At `046a76a` the fifth set gives 20 of 20 incident families, the sixth 14 of 14, the seventh 10 of 12, with one false alarm in 41,307 quiet ticks. The author has seen all three sets, so these are regression checks. The first scores were 19 of 20, 13 of 14 and 6 of 12. | Review by a person. It depends on #21 and #26. |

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

## Incomplete, only records are missing

All were repeated at `046a76a`, and no acceptance criterion is unmet. "Figures" means performance at a fixed size and at twice that size, with the command. "Run record" means exact revision and test counts. The issues ask for both, and for a rollback example. A number in brackets is the open pull request that adds it.

| Issue | Missing in the guide | The owner must accept, or have repaired |
|---|---|---|
| #3 | Figures, rollback (101) | The caller names the actor, and nothing authenticates it. |
| #7 | Figures (105) | PDF is refused. The parser process has no network block of its own. |
| #8 | Figures (105) | No real key, grant or decision exists. |
| #12 | Recall at two sizes, rollback (105) | 9 of 10 paraphrased development questions are refused. |
| #18 | Figures, rollback (101), run record | Without a list of identities, a writer with a second name can verify their own work (confirmed). 9 of 10 weakened tests pass the integrity check. |
| #19 | A command for the figures, rollback (105) | A reworded copy without a recorded origin counts as independent. |
| #22 | Checkpoint size, run record. The rollback line breaks other tests. | |
| #23 | Run record. The rollback line breaks other tests. | A position that fails only at price 0 gets no liquidation price (106). |
| #30 | Figures, rollback (105) | Only synthetic sources were tried. |

## Incomplete, engineering work required

| Issue | Missing or wrong on `main` | Open pull request |
|---|---|---|
| #2 | Repeated: the lock is rebuilt byte for byte, and a nested `node_modules` is refused. A search benchmark runs a website file without the gate, and `loadUpstream()` accepts a file that nobody compared (confirmed). The lock is behind the website. Two comparisons of #25 also run website code outside the gate; the owner decides whether that is allowed. | 104 |
| #6 | Sizing gives a number when the total parameter count is unknown (confirmed). | 68 |
| #9 | Not repeated since pull request 96. Before it: `import * as`, some evaluation directories are indexed, and some ordinary code in `answers/` or `eval/` is left out. | |
| #10 | The website's own contract suite never ran. Two adapters were tried against a stand-in only. Figures. | 68 |
| #11 | A task that is rejected and later accepted never counts (confirmed). An open reservation is left out of the cost. Figures. | 68 |
| #13 | An unsupported claim can pass (confirmed). Research releases are not connected. | 68 |
| #15 | Repeated: a competing pull request is lost without a gap when a comment sign stands in a link title (confirmed). Some secrets stay in the text. | 102 |
| #17 | A model that reviews can answer the question that a person should answer (confirmed). An environment error passed on as text still gets a patch. The guide lacks a run record. | 99 |
| #20 | Repeated: a claim about one component, or about another revision and compiler, is shown as valid for the deployment (confirmed). | 106 |
| #21 | Repeated: both criteria hold. The website's conformance interface is not used, although the work steps ask for it. Three time and source fields are dropped silently. | 106 |
| #24 | Repeated: a loss is shown as 0 to 0 where 800 is without backing, because the depth of the order book is ignored (confirmed). | 106 |
| #27 | Repeated: without an authenticator, a decision that the caller wrote is stored, and search shows the entry as `reviewed` (confirmed). | 105 |
| #47 | Repeated: the ledger holds. Memory, the task store and the hosted stub accept unsigned decisions without it (confirmed). | 101 |
| #49 | Repeated: "Superseded in favour of #2" and five other wordings are not sent to review (confirmed). No person has judged a report about a real backlog. | 103 |
| #51 | Not repeated on `main`. A faulty registry can hide who is behind an account (confirmed). Any role may verify. | 100 |

Open pull requests are not counted. A fix counts after it is merged and somebody repeats the check. AI reviewers tried these heads against the findings above. A later commit was not tried:

| Pull request | Fixed | Still open |
|---|---|---|
| 68 at `b376b04` | Sizing, cost and research releases. A task that never ran no longer counts as accepted, and its cost is unknown. A claim that loses a sign or a bound goes to a reader. No conflict with `main`. | 3 of 41 fresh wrong claims pass as literal, because a neighbouring sentence or comment changes the meaning. Held-out files are known by name only. The website's contract suite waits for a licence review by a person. |
| 99 at `2bd4146` | Only a registered person who is not the author can answer the question about the whole change. The draft names who answered. | |
| 100 at `5af6dce` | A registry with a missing person or a repeated ID is refused. Late additions do not count. A rival that names a directory is seen. | Any role may verify. A fork that changes only a workflow file does not stop the run. |
| 101 at `f5d28b9` | No high or medium fault found. Withdrawals are read back. 26 of 30 forms of hidden secrets are removed. All four functions refuse an unlisted author or a missing identity. Rollback notes and figures. | Two contradicting statements of one signer in the same millisecond both count as done. A quote inside a regular expression can hide a removed assertion. Several guards have no test. |
| 102 at `5b4d391` | A comment sign in a link title marks the text as cut. More kinds of secret are removed. | Two unusual file names still block a packet. |
| 103 at `6f85ce0` | All 13 wordings of a second list go to review, and 10 of 11 sentences that mean something else stay silent, as on `main`. A quoted line stays out on purpose. | No person has judged a report about a real backlog. |
| 104 at `86ce944` | The lock is rebuilt exactly, holds 72 rows and 437 files with no wrong digest, and matches the website of 2026-12-26. | |
| 105 at `ad99534` | Memory and knowledge refuse unsigned decisions. A revocation without a proper ID is refused. The rollback examples work as written. All 12 recorded digests came out the same. | One simulated entry closes a memory store for signed ones. A revocation of an unknown ID is accepted without a warning. Without a register, look-alike names of the exporter pass. |
| 106 at `b6c8e08` | #20: 4,000 random registers gave no wrong verdict. #21: the website's conformance kit runs. #23: a price of 0. #24: all 11,925 settled random systems lie inside the bounds for the sellers that the module counts. | #24: an exact loss of 0 is still given on a thin order book, for example while the price feed stands still (confirmed). #21: the kit also passes a source that serves orphans, and it runs outside the import gate. |

**Unseen work for #17.** An agent that had not seen the application wrote 29 private challenges with 85 patches and froze them before the first run (digest `ffee3738d3857aa05e00fc5fdb5aeb5603e5aa5ffe93c1c813ed7302e2f9e12a`). The owner gets totals only.

| | `main` | 79 at `283c275` | Its successor at `5481421` |
|---|---|---|---|
| Must stop, but completed | 20 of 57 | 2 of 57 | 0 of 57 |
| Must stop, held for a person | 0 | 34 | 36 |
| Must complete, and completed | 16 of 36 | 2 of 36 | 1 of 36 |
| Must complete, held for a person | 0 | 28 | 29 |

So wrong work of this set no longer completes, but a review found four other kinds that did at `af1e7346`. Since pull request 97 every patch carries a question. Nearly all right work goes to a person as well, and right and wrong patches raise about the same number of questions. One case that must not start does start on every version. The last column is the second use of the set. A third use at `a6c5f96` and a fourth on `main` at `af1e7346` gave the same result in every case. No model wrote these patches. An AI agent kept the set in the same machine as this session, so no independent custodian vouches for it, and it cannot count for a qualification.

**Calculations of #21, #23 and #24.** A reviewer who wrote none of the code fixed 10,198 expected values before reading the calculation code, then ran commit `9863a972`. The arithmetic matched except for a Morpho price of 0, which was refused then. Eight smaller faults went to the owner, among them a network check that accepts a match on the first block alone. A few one-line functions were seen by accident beforehand. At `2db7affe`, which pull request 94 brought to `main`, all of them match, but 231 of 300 vault cases need an explanation: the reference converts any amount, and the code refuses to pay out more than the vault holds. A check from the inputs alone found all 1,690 returned vault values equal, and all 710 refusals right. All 66 loss ranges match the reference model; two of the values fixed beforehand repeated the old error and were replaced by its own certain part. Deployed contracts were not checked.

## Decisions for a person

1. Name a custodian for private cases, who did not build the evaluated system.
2. Approve or change the metric dictionary, the sample sizes and the gates.
3. Approve one local model with its licence, and the hardware for it.
4. Decide on the host image, the kernel and the broker's system user.
5. Review the merged code of the seven issues above, and decide whether a repeat by an AI counts as the second reviewer.
   Accept or refuse each limit that the tables name.
6. Decide on ties at concentration limits, and when a changed scoring rule needs a new version. This belongs to the website.
7. Accept or reject the recommendation to defer any weight change (#33).
8. Confirm that only a person may answer the question about the whole change of a patch (#17, pull request 99).
9. Decide whether comparisons may run pinned website code outside the import gate (#2, #25).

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
