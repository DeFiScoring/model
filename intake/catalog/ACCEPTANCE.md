# Acceptance evidence for the research issues

What the code proves today, and what only people or real data can add. **No issue here is ready to close.** Every definition of done asks for a second reviewer who repeats the checks from a clean checkout, and all evidence below comes from synthetic data.

To repeat it, run `npm ci` and `npm run check`. Each row names the test that fails when the rule is broken.

## First: #5, #7 and #8

| Issue and criterion | Evidence | Still open |
|---|---|---|
| #5: the 95-tab baseline reconciles, new or renamed tabs need review | `test/catalog/catalog.test.mjs`: "95 tabs reconcile with one line each", "94 or 96 tabs do not reconcile", "a missing tab, a new tab and a rename each need review" | **The real workbook.** Synthetic tabs cannot meet this criterion |
| #5: identical exports deduplicate, corrections keep prior evidence | "two identical exports are one capture; a correction appends and keeps the prior evidence" | Two real exports of one source |
| #5: import time | 95 tabs with 10,179 cells: 17 ms. 19,779 cells: 23 ms. 190 tabs: 18 ms. Median of 9 runs on one machine, without reading the XLSX file | The real file size |
| #7: a replay adds nothing, a correction keeps both versions | `test/intake/importer.test.mjs`: "replaying an export adds nothing", "a correction preserves both versions and only the latest is served" | A real export |
| #7: unsupported, withheld and corrupt members are counted and not searchable | "withheld, held, unsupported and corrupt members are counted, stored nowhere and not searchable" | PDF is refused until #14 has a qualified sandbox |
| #8: a changed byte, missing licence, self-review or unverified generation gives no text | `test/knowledge/release.test.mjs` and `test/knowledge/prepare.test.mjs` | A real grant, signing key, exclusion list and authenticated reviewer |
| #8: only a proven admission is released | "a decision that was withdrawn later, or an answer that is no answer, proves no admission", "a record from an unsigned decision says so, and is released only in the synthetic channel", "a store of a real channel refuses an unchecked record, also from a valid signature" | #62 on `main`. Then `admit()` and `openMemory()` refuse unsigned decisions by default |
| #8: revoking a parent removes its descendants and nothing else | `test/knowledge/release.test.mjs`, `test/research/maintenance.test.mjs` | A first real release to revoke |

## Then: #12, #19, #27 and #30

| Issue and criterion | Evidence | Still open |
|---|---|---|
| #12: nothing denied or withdrawn is visible, every span resolves | `test/retrieval/`: 0 invalid citations in 171 synthetic questions | Real released records |
| #12: a learned stage only with a proven benefit | Off. It is worse at refusing near misses, see the [retrieval README](../../src/retrieval/README.md) | New unseen questions, by someone who has not seen the code. 4 of 11 unanswerable ones in the last unseen set still got an answer |
| #19: an as-of query shows evidence for every edge and nothing from the future | `test/domain/protocols/graph.test.mjs`, `graph-build.test.mjs` | Verified protocol sources. The graph holds two invented protocols |
| #19: sources with one upstream are not independent, unsupported deployments abstain | "copies with the same bytes are one origin, whatever group was written down for them" | A person who knows the real origins |
| #27: model conclusions never become facts, superseded repairs are history | `test/memory/`, "advice is current and authenticated, and history never shows the repair" | A real accepted repair with three receipts and an authenticated review |
| #27: a revoked input removes every derived hit and makes plans stale | "withdrawing anything that an entry states about its origin ends it, before and after the admission", "a withdrawn incident report ends the advice and every plan on it" | The planner (Session 01) has to keep the memory IDs and call `checkPlan()` |
| #30: each gap has a role, evidence and a closing criterion | `test/research/research.test.mjs` | Review of the gap table by the research owner |
| #30: a second run adds nothing, withdrawn material is excluded at once | "the same run is done once, and the next run adds only what is new" | A run on real snapshots |

## Time at one, two and four times the size

Synthetic data on one machine. `view()` and `lookup()` are medians of 9 runs, the others one run.

| Step | 100 | 200 | 400 |
|---|---|---|---|
| #7, #8: import and admit all passages | 0.5 s | 1.5 s | 5.2 s |
| #8: activate a release | 58 ms | 76 ms | 186 ms |
| #8: `view()`, which verifies every file again | 8 ms | 14 ms | 27 ms |
| #27: `lookup()` | 4 ms | 10 ms | 20 ms |

Import grows with the size. Admission grows faster, because each one reads and checks the whole intake index again. That is about 13 ms for one admission at 400 passages, and a person decides each one.

## What each open point needs

| Need | Issues |
|---|---|
| Real exports, see [EXPORT-REQUEST.md](EXPORT-REQUEST.md) | #5, #7, #19, #30 |
| Source rights for each use | #8, #12, #19 |
| Authenticated human review through the authority ledger (#47) | #8, #27, #30 |
| Independent reproduction from a clean checkout | all seven |

## Decisions that were made for version 1 of the admission subject

`dsi.admission-subject.v2` also covers the task family, the original IDs and the instruction warning. A decision for v1 is recognised and refused, and `release prepare` lists the record as `needs_decision`. The test is "a decision for the old subject admits nothing and is named as such" in `test/knowledge/prepare.test.mjs`. No decision for v1 is known outside tests.
