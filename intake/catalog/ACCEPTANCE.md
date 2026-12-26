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
| #8: only a proven admission is released | "a decision that the caller wrote admits nothing, and the exporter cannot be the one who checked the rights", "a decision that was withdrawn later, or an answer that is no answer, proves no admission", "a record from an unsigned decision says so, and is released only in the synthetic channel", "a store of a real channel refuses an unchecked record, also from a valid signature" | A real decision from a registered person |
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

## Reproduction record

| Item | Value |
|---|---|
| Revision | Tests: `bf533ffe4c5576b23c709dbbe9b6e8728270d637`. Times and digests: `efc3c9018c6dae47fcce20af33f8305af5f6eb20` |
| Environment | Node 22.24.0, Linux, 4 cores. `npm ci`, `package-lock.json` SHA-256 `9e1bb419…2e65c` |
| Fixtures | Synthetic, made by the test code. Nothing was exported or downloaded |
| All tests, with a clone of the website | 2,543 passed, 0 failed, 0 skipped |
| Lint, ownership | 0 problems, 814 files |
| Per area | intake 54, catalog 24, knowledge 57, retrieval 71, protocols 53, memory 50, research 56. All passed |
| Deviation | With an old website clone, 4 tests of `test/evaluation/network-coverage` fail with `unknown_revision`. Fetch the current website `main` first. One timing test in `test/capabilities/queue.test.mjs` failed once on a loaded machine and passed when its half of the tests was repeated |

```bash
DSI_WEBSITE_REPO=DIR DSI_WEBSITE_CHECKOUT=DIR npm run check
```

## Time at a fixed and at doubled size

Medians of 9 runs, except import, the notice and the view after it, which ran once. One shared machine, so compare only runs on one machine. No issue sets a limit, and none is claimed.

```bash
node --import ./test/support/no-network.mjs test/research/measure.mjs
npm run dsi -- retrieval scale
```

| Step | Size | Twice the size |
|---|---|---|
| #7: import, 100 and 200 files, every tenth a workbook | 1 MB, unpacked 1.3 MB, 298.4 ms, 4.5 MB/s unpacked | 2.1 MB, unpacked 2.7 MB, 627 ms, 4.3 MB/s unpacked |
| #8: revocation, 200 and 400 records | notice 5 ms, next view 13.5 ms | notice 2.8 ms, next view 34.4 ms |
| #12: query, 2,000 and 4,000 passages | p95 46 ms, found in the first 5: 0.97 | p95 86 ms, found in the first 5: 0.96 |
| #19: view, 2,401 and 4,801 relations | 34.7 ms | 69.2 ms |
| #27: replay, 200 and 400 entries | 11.2 ms | 19.9 ms |
| #30: compare, 1,000 and 2,000 sources | 24.7 ms, 24.7 ms for each 1,000 | 52.8 ms, 26.4 ms for each 1,000 |

Input → output of the same runs, the first 16 characters of each SHA-256. A second run gave the same ones. Another zlib version can change the first:

| Step | Size | Twice the size |
|---|---|---|
| #7 | `c0910797205a9650` → `236351bc98f1fe63` | `f08b5d93f964a9c3` → `7021ea6519370224` |
| #8 | `3689724f21cad786` → `b3d81c5e2b841998` | `77054eda27513e89` → `a86f1b49099638e2` |
| #12 | `7004ec5a0cce6383` → `0efcaa4d8b1c0cbb` | `9a9e9ad2bcb842bd` → `8166b8a6fa581a9b` |
| #19 | `57384049e5ab900a` → `f05291f0041ea7d3` | `ad27a5fb42f50a19` → `0e99a58c2744eede` |
| #27 | `be82d359c93ea226` → `18029922db36228a` | `4868fd910c5a4f03` → `564998f807ee4d46` |
| #30 | `8a5d83dc0bcbabcf` → `cbfffccd1662b55c` | `f44571607b08fee9` → `9f8336063142e37f` |

One admission takes about 13 ms at 400 passages and grows with the size, because it reads and checks the whole intake index again. A person decides each one.

## What each open point needs

| Need | Issues |
|---|---|
| Real exports, see [EXPORT-REQUEST.md](EXPORT-REQUEST.md) | #5, #7, #19, #30 |
| Source rights for each use | #8, #12, #19 |
| Authenticated human review through the authority ledger (#47) | #8, #27, #30 |
| Independent reproduction from a clean checkout | all seven |

## Decisions that were made for version 1 of the admission subject

`dsi.admission-subject.v2` also covers the task family, the original IDs and the instruction warning. A decision for v1 is recognised and refused, and `release prepare` lists the record as `needs_decision`. The test is "a decision for the old subject admits nothing and is named as such" in `test/knowledge/prepare.test.mjs`. No decision for v1 is known outside tests.
