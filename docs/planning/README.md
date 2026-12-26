# Offline planning

`src/planning/` compares an issue backlog with itself, with pull requests and with one repository revision. It then writes specifications, a schedule and proposed changes for a person to review. Issue: [#49](https://github.com/DeFiScoring/model/issues/49).

It uses fixed rules and no model. It has no network client and cannot publish, close, assign, approve or merge.

```bash
npm run dsi -- plan report --backlog FILE --repo DIR --name OWNER/REPO --rev REV --index FILE --ownership contracts/ownership.v1.json --markdown
```

| Action | Result |
|---|---|
| `records [KIND...]` | Fifteen kinds of records, each marked as known or unknown |
| `report` | Findings with evidence |
| `spec --issue N --kind K TARGET...` | One specification. `--title` replaces `--issue` |
| `schedule --writers N` | Order, critical path, file conflicts and reviews |
| `changes` | Local diffs for issues, and milestone proposals |
| `impact TARGET...` | Files that can feel a change. Needs an index |
| `related --issue N` | The issues to read before work on N starts, best first, with the reason |
| `history` | Classes of past defects and the files repaired most often |
| `bench --seed N --records N` | The measurements below |

## Input

- **Backlog**: a file with `repo`, `observed_at`, `issues` and `pulls`. Each list is `{ items, complete }`, and items use the field names of the GitHub REST API. A list of `dsi.github-snapshot.v1` snapshots (#15) also works. Those list no closed items, so the result has gaps. When the connector cut or cleaned a text, nothing in it is called missing and it gets no exact diff.
- **Repository**: a clone and a revision. Only Git objects are read.
- **Reference**: `--reference OWNER/REPO=DIR@REV` compares files that issues cite in another repository.
- **Index**: the file that `dsi index build` (#9) stores. Without it, symbols, routes, tables and callers are unknown.

Real backlogs contain text that other people wrote. Keep them out of this repository.

## How to read a finding

| Status | Meaning |
|---|---|
| Verified | Each stated fact was checked exactly |
| Probable | A comparison, or a statement by an author |
| Unknown | Evidence is missing, for example a page or a commit |

- `missing_named_part` means that a criterion names nothing at this revision. New work does that too, so it is always unknown and blocks nothing.
- `inputs.read_at` is the time that the age limits used. The same inputs give the same report.
- A name that exists in the code does not prove that a requirement works.
- "Already implemented" is verified only when a merged pull request closes the issue, its merge is in the revision, nobody reverted it, and every criterion is checked.
- Each statement in a specification is cited, a rule from `workflows.v1.json`, or unknown. The command fails if a citation does not resolve.
- A statement that the rules cannot read is unknown, and its issue is held in the schedule.
- Files under names such as `vendor/`, `evaluation/` or `holdout/` are not read. A report does not say whether they exist.
- Hours are starting values written by hand. No finished task has tested them.

## Measurements

All records are synthetic. Each run has 1,000 issues and 640 pull requests. The duplicate limit was chosen on other data with other words. Seeds 11, 12 and 13 were not used before the limit was fixed. They were run again after later repairs, and the duplicate results stayed the same.

| Measure | Seed 11 | Seed 12 | Seed 13 |
|---|---|---|---|
| Duplicates: precision | 0.74 | 0.83 | 0.92 |
| Duplicates: recall | 0.67 | 0.67 | 0.56 |
| Recall, copied text | 1.00 | 1.00 | 0.95 |
| Recall, new title and same problem | 0.84 | 0.85 | 0.78 |
| Recall, fully reworded | 0.11 | 0.10 | 0.10 |
| Verified as implemented: wrong / reported | 0 / 56 | 0 / 59 | 0 / 66 |
| Same, if every merged link counted | 116 / 174 | 77 / 142 | 89 / 162 |
| Dependency edges: precision and recall | 1.00 | 1.00 | 1.00 |
| Citations that did not resolve | 0 of 2,878 | 0 of 2,686 | 0 of 2,945 |
| Altered citations that were accepted | 0 | 0 | 0 |
| Findings per open issue | 2.7 | 2.6 | 2.7 |

The three methods for duplicates, over the same 1,000 issues:

| Method | Precision | Recall | Pairs to read | Time |
|---|---|---|---|---|
| Exact text | 1.00 | 0.02 to 0.03 | 1 to 2 | 5 ms |
| Word weights | 0.005 to 0.006 | 0.78 to 0.80 | 10,451 to 10,768 | 104 ms |
| Word weights, names, files and sentences | 0.74 to 0.92 | 0.56 to 0.67 | 49 to 58 | 146 ms |

Word weights use the same limit here. A limit chosen for them alone gave 0.59 precision and 0.25 recall on development data.

### Related issues

`related` ranks issues for one issue: first those that name the same file or symbol, or whose title contains the words of that name, then those that name connected code (needs an index), then similar words. It calls nothing a duplicate, because two faults in one place look the same as one fault in two wordings.

Share of duplicates whose original is among the first issues to read. The ranking was chosen on development data. No setting was changed after the test seeds ran, and seeds 21 to 23 were used here for the first time.

| Seed | All: first 1 / 3 / 5 | Fully reworded: first 1 / 3 / 5 |
|---|---|---|
| 11 | 0.74 / 0.95 / 1.00 | 0.32 / 0.84 / 1.00 |
| 12 | 0.82 / 0.92 / 0.98 | 0.43 / 0.76 / 0.95 |
| 13 | 0.73 / 0.92 / 0.99 | 0.40 / 0.80 / 0.97 |
| 21 | 0.74 / 0.93 / 1.00 | 0.33 / 0.75 / 1.00 |
| 22 | 0.78 / 0.93 / 1.00 | 0.41 / 0.79 / 1.00 |
| 23 | 0.78 / 0.97 / 0.99 | 0.50 / 0.91 / 0.95 |

On development data, words alone put 4 to 6% of the reworded originals among the first five. In this backlog a duplicate always concerns the same component, and components have about five issues each. A real backlog can be less tidy.

### Time and memory

`node test/planning/measure.mjs 3280 3 OTHER_CHECKOUT` compares two checkouts. "Before" is revision `194aad0`. Median of 3 processes on Node 22.24.0 with 4 processors, in one container.

| Records | | Normalize | Reconcile | Schedule | Peak memory |
|---|---|---|---|---|---|
| 1,640 | Before | 145 ms | 997 ms | 162 ms | 132 MiB |
| 1,640 | Now | 145 ms | 316 ms | 36 ms | 129 MiB |
| 6,560 | Before | 433 ms | 6,929 ms | 2,155 ms | 205 MiB |
| 6,560 | Now | 438 ms | 1,487 ms | 212 ms | 211 MiB |

The findings, scores and plans are the same byte for byte. The time went into two Git processes for each merged pull request, long sums for unlikely pairs, and comparing every path with every other. Now one Git call lists the history, a bound rejects unlikely pairs early, and an index proposes the paths to compare. `fixtures/before-index.v1.json` holds digests from the old code, and a test compares them.

`test/planning/fixtures/frozen.v1.json` holds 32 cases. Their author worked from a written specification and had not seen the code. A digest in the test protects them.

## Rollback

Nothing here changes GitHub, so there is nothing to undo there. To go back, revert the commit and run the command again. Reports, specifications and diffs are files. Delete those of the version that you left, because their digests no longer fit. Specifications have three more sections since 26 December 2026: ownership, rollout and reversibility.

## Limits

- An issue counts as superseded only with one of these wordings about the issue itself: "superseded by" (also "in part"), "superseded in favour of", "obsoleted by", "made obsolete by", "replaced by", "moved to", "folded into", "merged into", "consolidated into", "no longer needed because of", "use #2 instead", "tracked in #2 instead", or "#2 supersedes this". Other wordings, guesses, questions and quoted sentences give no finding.
- Only synthetic backlogs have been measured. A person has not yet judged a report about a real one.

- The report misses most reworded duplicates. Use `related` for the issue you work on. This is the case where a model could help. Compare it on these seeds first.
- The synthetic backlog uses the issue form of this repository. Dependencies written as free text are not found, so the perfect dependency score does not carry over.
- Reviewer effort is the number of findings and pairs to read. Nobody measured the time of a person.
- "Closes #1, #2" counts as closing both, as in the GitHub connector (#15).
- A cited value with a unit is not compared with code.
- Defect classes come from words in commit subjects.
- `experience.mjs` reads verified engineering memory (#27). It returns only authenticated, current entries about the same files, and counts what it left out. No command opens a memory yet, because no authenticated entries exist.
