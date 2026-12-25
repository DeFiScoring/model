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
| `history` | Classes of past defects and the files repaired most often |
| `bench --seed N --records N` | The measurements below |

## Input

- **Backlog**: a file with `repo`, `observed_at`, `issues` and `pulls`. Each list is `{ items, complete }`, and items use the field names of the GitHub REST API. A list of `dsi.github-snapshot.v1` snapshots (#15) also works. Those list no closed items, so the result has gaps.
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

| Records | Normalize | Reconcile | Schedule | Peak memory |
|---|---|---|---|---|
| 1,640 | 191 ms | 1,480 ms | 242 ms | 134 MiB |
| 6,560 | 796 ms | 10,426 ms | 2,998 ms | 196 MiB |

These are single runs in one cloud container. Time grows faster than the number of records, because issues are compared in pairs.

`test/planning/fixtures/frozen.v1.json` holds 32 cases. Their author worked from a written specification and had not seen the code. A digest in the test protects them.

## Limits

- Reworded duplicates are mostly missed. This is the case where a model could help. Compare it on these seeds first.
- The synthetic backlog uses the issue form of this repository. Dependencies written as free text are not found, so the perfect dependency score does not carry over.
- Reviewer effort is the number of findings and pairs to read. Nobody measured the time of a person.
- "Closes #1, #2" counts as closing both, as in the GitHub connector (#15).
- A cited value with a unit is not compared with code.
- Defect classes come from words in commit subjects.
- Verified engineering memory (#27) is not connected.
