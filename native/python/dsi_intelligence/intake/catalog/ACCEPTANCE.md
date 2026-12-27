# Acceptance evidence for the research issues

What the code proves today, and what only people or real data can add. **No issue here is ready to close.** Every definition of done asks for a second reviewer who repeats the checks from a clean checkout, and all evidence below comes from synthetic data.

To repeat it, run `uv sync --frozen` and `uv run pytest` in `native/python`. Each row names the test that fails when the rule is broken. A quoted title is the one of the Node 22 test that this runtime replaces. The `legacy_map.json` beside each group of tests gives the Python test for it.

**Numbers marked "Node 22" were measured with the earlier implementation.** They were not measured again here.

## First: #5, #7 and #8

| Issue and criterion | Evidence | Still open |
|---|---|---|
| #5: the 95-tab baseline reconciles, new or renamed tabs need review | `tests/catalog/test_catalog.py`: "95 tabs reconcile with one line each", "94 or 96 tabs do not reconcile", "a missing tab, a new tab and a rename each need review" | **The real workbook.** Synthetic tabs cannot meet this criterion |
| #5: identical exports deduplicate, corrections keep prior evidence | "two identical exports are one capture; a correction appends and keeps the prior evidence" | Two real exports of one source |
| #5: import time | 95 tabs with 10,179 cells: 23 ms. 19,779 cells: 42 ms. 190 tabs: 15 ms. Median of 9 runs on one machine, without reading the XLSX file | The real file size |
| #7: a replay adds nothing, a correction keeps both versions | `tests/intake/test_importer.py`: "replaying an export adds nothing", "a correction preserves both versions and only the latest is served" | A real export |
| #7: unsupported, withheld and corrupt members are counted and not searchable | "withheld, held, unsupported and corrupt members are counted, stored nowhere and not searchable" | PDF is refused until #14 has a qualified sandbox |
| #8: a changed byte, missing licence, self-review or unverified generation gives no text | `tests/knowledge/test_release.py` and `tests/knowledge/test_prepare.py` | A real grant, signing key, exclusion list and authenticated reviewer |
| #8: only a proven admission is released | "a decision that the caller wrote admits nothing, and the exporter cannot be the one who checked the rights", "a decision that was withdrawn later, or an answer that is no answer, proves no admission", "a record from an unsigned decision says so, and is released only in the synthetic channel", "a store of a real channel refuses an unchecked record, also from a valid signature" | A real decision from a registered person |
| #8: revoking a parent removes its descendants and nothing else | `tests/knowledge/test_release.py`, `tests/research/test_maintenance.py` | A first real release to revoke |

## Then: #12, #19, #27 and #30

| Issue and criterion | Evidence | Still open |
|---|---|---|
| #12: nothing denied or withdrawn is visible, every span resolves | `tests/retrieval/`. Node 22: 0 invalid citations in 171 synthetic questions | Real released records |
| #12: a learned stage only with a proven benefit | Off. Node 22: it is worse at refusing near misses, see the [retrieval README](../../retrieval/README.md) | New unseen questions, by someone who has not seen the code. 4 of 11 unanswerable ones in the last unseen set still got an answer |
| #19: an as-of query shows evidence for every edge and nothing from the future | `tests/protocols/test_graph.py`, `test_graph_build.py` | Verified protocol sources. The graph holds two invented protocols |
| #19: sources with one upstream are not independent, unsupported deployments abstain | "copies with the same bytes are one origin, whatever group was written down for them" | A person who knows the real origins |
| #27: model conclusions never become facts, superseded repairs are history | `tests/memory/`, "advice is current and authenticated, and history never shows the repair" | A real accepted repair with three receipts and an authenticated review |
| #27: a revoked input removes every derived hit and makes plans stale | "withdrawing anything that an entry states about its origin ends it, before and after the admission", "a withdrawn incident report ends the advice and every plan on it" | The planner (Session 01) has to keep the memory IDs and call `check_plan()` |
| #30: each gap has a role, evidence and a closing criterion | `tests/research/test_research.py` | Review of the gap table by the research owner |
| #30: a second run adds nothing, withdrawn material is excluded at once | "the same run is done once, and the next run adds only what is new" | A run on real snapshots |

## Reproduction record

| Item | Value |
|---|---|
| Environment | Python 3.13.18, Linux, 4 cores, the locked dependencies of `uv.lock` |
| Fixtures | Synthetic, made by the test code. Nothing was exported or downloaded |
| Same behaviour as the Node 22 intake | `test_intake_parity.py` and `test_catalog_parity.py` compare text, ranges, refusals, reports and store files on generated and damaged input. They need `DSI_LEGACY_REPO` and Node 22. The fixtures keep a few of the values for later |
| With a website checkout | `DSI_WEBSITE_REPO=DIR uv run pytest tests/catalog` also runs the importer of the website |

## Time and memory of the import at a fixed and at doubled size

One shared machine, so compare only runs on one machine. No issue sets a limit, and none is claimed. Every tenth file is a workbook. Two runs in one process, one run with the separate parse process that the commands use.

| Step | 100 files, 1.3 MB unpacked | 200 files, 2.7 MB unpacked |
|---|---|---|
| Import, parser in the same process | 0.7 to 0.9 s | 1.1 s |
| Import, one parse process for each file | 7.9 s | 15.7 s |
| List all candidates | 0.6 to 0.9 s, 2,710 passages | 1.2 s, 5,420 passages |
| Peak memory of the importer, and of a parse process | 38 MB, 33 MB | 46 MB, 36 MB |
| SHA-256 of all passage digests, first 12 characters | `236351bc98f1` | `7021ea651937` |

The Node 22 intake gave the same two digests on the same files. It took 0.4 to 0.6 s in one process, 5.5 s and 10.2 s with parse processes, and 85 to 108 MB.

The other issues have their own figures: `uv run dsi-intelligence retrieval scale` and the guides of each part.

## What each open point needs

| Need | Issues |
|---|---|
| Real exports, see [EXPORT-REQUEST.md](EXPORT-REQUEST.md) | #5, #7, #19, #30 |
| Source rights for each use | #8, #12, #19 |
| Authenticated human review through the authority ledger (#47) | #8, #27, #30 |
| Independent reproduction from a clean checkout | all seven |

## Decisions that were made for version 1 of the admission subject

`dsi.admission-subject.v2` also covers the task family, the original IDs and the instruction warning. A decision for v1 is recognised and refused, and `release prepare` lists the record as `needs_decision`. The test is "a decision for the old subject admits nothing and is named as such" in the map of `tests/knowledge`. No decision for v1 is known outside tests.
