# Datasets

A dataset manifest says which released passages or observed rows may be used for one purpose, as they were known at one time ([#212](https://github.com/DeFiScoring/model/issues/212)). It holds IDs, digests, times and labels. It holds no text and no value, and it approves nothing.

**No dataset of real research exists.** The tests use invented text. See [What is missing](#what-is-missing).

## Commands

| Command | Purpose |
|---|---|
| `dsi-intelligence datasets preflight INPUT.json --at TIME` | What each imported passage still needs, and which specialist roles have nothing |
| `dsi-intelligence datasets build INPUT.json` | Writes the manifest and a report to the private research store. A version is never replaced |
| `dsi-intelligence datasets check MANIFEST.json [OTHER.json]` | Checks a manifest. With two, says what they share |
| `dsi-intelligence datasets impact INPUT.json` | Which datasets and derived artifacts end after a withdrawal |

They print counts, reasons and digests. Exit code 1 means that something is missing, shared or affected.

## Rights

Each purpose needs its own rights. A right for one purpose is never read as a right for another one.

| Purpose | Rights in the grant | Purpose that the grant has to name |
|---|---|---|
| `retrieval` | storage, indexing, rag | The one that the caller works for |
| `embedding` | storage, indexing, embedding | The one that the caller works for |
| `evaluation` | storage, indexing | `evaluation` |
| `research` | storage, indexing | `research` |
| `training` | storage, training | `training` |

`dsi.grant.v1` has no right with the name "evaluation". Its `purposes` field carries that permission, so the contract did not change.

## Time

- `event_at`: when it happened. `known_at`: when anyone could first know it. `fetched_at`: when we got it.
- A passage becomes eligible at the later of `known_at` and its release `valid_from`. An unknown `known_at` leaves the item out.
- What became known after `as_of` leaves no trace in the manifest. Only the report counts it.
- A version can inherit split history only from a manifest with the same or earlier cutoff.
- A correction is a new item. The old one is left out from the day on which the correction was known. A `research` dataset keeps both and gives the date in `corrected_at`.
- A withdrawn correction does not bring the wrong text back.
- Rights, reviews and withdrawals are checked for today (`rights_checked_at`), also in a dataset about the past.
- A build withholds descendants when any explicit dependency is missing, denied or outside the cutoff.

## Groups and splits

Passages stay on one side when they share a source or an ancestor, a source object digest, a text, a family, a claim or a group, when one depends on or replaces the other, or when they are near duplicates. Distinct extractions from the same object stay together even if their source IDs, revisions and text differ. A near duplicate shares at least 60% of the five-word runs of the shorter text, and numbers count as equal. The limit was set on invented text.

- `group`: a digest of the salt and the group decides the split. A group keeps its split in every later version.
- `time`: a group goes to the period of its latest member. Rows can only be split this way. Mirrored readings with the same entity, scope, event time and value digest stay together across sources. Uncorrected observations of that point also stay together within a role when feeds disagree. A documented correction with changed values may fall into a later period.
- A new item that connects two sides removes both groups (`split_conflict`).
- `separate_from` removes everything that another dataset holds, with near duplicates.
- An evaluation exclusion follows both descendant links and exact copies until no further passages or source objects are affected. The evaluator supplies exclusions without sharing its evaluation content.
- A split cannot be named holdout, blind or sealed. The evaluator owns that set.

## Use

`recheck_dataset()` compares a manifest with the stores of today. One bad item makes the dataset unusable. For partitioned datasets it checks passage bytes, reconstructs the related groups and verifies temporal split assignments. `approve_use()` is fixture-only: it requires explicit simulation and a decision of another person for exactly this manifest, purpose and audience. Signed research-use rehearsals use `DatasetDecisions`. `take_snapshot()` is fixture-only and writes the same bytes every time. `check_snapshot()` checks integrity only when a test explicitly requests simulation; a version 1 permit never authorizes access.

Previously generated splits with mirrored readings, source-object copies or near-duplicate passages on different sides fail validation. Rebuild under the current exclusion policy and have the new manifest reviewed before using it.

After a withdrawal, `dataset_impact()` lists what ends. An index, a feature table, an adapter and a reranker are purged. An evaluation result, a threshold and a report become stale. It only names them: the owner of each store removes them.

## Limits

- `near.py` finds copies and excerpts. It does not find a paraphrase or a translation. A reviewer sets `family` or `group` for those.
- Identical text shares tokenization. A dense collection of distinct templates can require quadratic comparison or output, so the scan refuses at its work or result ceiling. See [Bounded scan](BOUNDED-SCAN.md).
- Facts are what a person recorded. The code checks their form and order, not whether they are true.
- A digest shows a change. It does not show who made a manifest.
- `overlap()` compares labels and digests. Near duplicates between two datasets need `separate_from`, which has the texts.

## What is missing

Before a dataset of real research can exist, people have to supply:

1. The approved exports ([EXPORT-REQUEST](../../../../intake/catalog/EXPORT-REQUEST.md)).
2. A grant for each source. Evaluation, research and training need their own purpose in it.
3. Source facts (`dsi.source-facts.v1`) for each passage: when it was published and first known, and what it is about.
4. The exclusion list of the evaluation owner. Without it everything is quarantined.
5. Admissions and a signed release ([#8](https://github.com/DeFiScoring/model/issues/8)).
6. A decision for each use. No training is authorized.
