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

## Historical chain observations

Use `dsi.observation.v2` for newly recorded historical chain observations in the `observations` list of a dataset build request. Keep the request, grants and source artifacts in the private research environment. Each row carries the existing entity, scope, source ID and digest, correction link, values and missing reasons, plus:

| Field | Requirement |
|---|---|
| `scope` | Network, and explicit deployment and version when a protocol is supplied |
| `revision` | The immutable revision of the referenced source object |
| `published_at` | When that source published the observation. This follows the event and is no later than `known_at` |
| `block.number` | Unsigned 64-bit height as canonical decimal text |
| `block.hash` | Lowercase 32-byte hexadecimal block hash with the `0x` prefix |
| `block.finality` | `observed`, `safe`, `finalized` or `reorged` |
| `block.finality_at` | When the stated finality was observed, between the event and `known_at` |

`observation_id()` derives the row ID from these fields and the entire row, including exact values and missing reasons. Read the block and its finality from verified source evidence. The dataset builder checks shape, timing and identity. Signed admission of a source remains a separate requirement. Research manifests can preserve unfinalized observations and subsequent corrections. Other purposes require finalized v2 observations. A correction at or before a manifest's cutoff prevents the corrected row from being reused for evaluation, training, embedding or retrieval, including after the corrective item is withdrawn. Research retains the historical record.

Manifests containing v2 rows use `dsi.dataset-manifest.v2` and include the block identity and original observation group alongside the manifest's computed split group. Manifests with legacy rows or passages alone retain their v1 format. Change the dataset name to change the audience or grant purpose. Increment the version to update the inventory. A later version must retain partitioning for previously split data. Supply the immutable manifests of any independent evaluation sets through the protected evaluator's exclusion process, including older releases that still govern exclusions.

The CLI reports redacted counts and reasons and writes private manifests. Signed corpus summaries continue to derive readiness from verified release passages. Observation manifests can be inspected and snapshotted offline as synthetic fixtures. A passage release cannot attest to the block evidence of a v2 observation. Release-bound workflow use and signed readiness require a verified observation source that ties the block, finality and publication timestamps to the current release.

## Groups and splits

Passages stay on one side when they share a source or an ancestor, a source object digest, a text, a family, a claim or a group, when one depends on or replaces the other, or when they are near duplicates. Distinct extractions from the same object stay together even if their source IDs, revisions and text differ. A near duplicate shares at least 60% of the five-word runs of the shorter text, and numbers count as equal. The limit was set on invented text.

- `group`: a digest of the salt and the group decides the split. A group keeps its split in every later version.
- `time`: a group goes to the period of its latest member. Rows can only be split this way. Mirrored readings with the same entity, scope, event time and value digest stay together across sources. Uncorrected observations of that point also stay together within a role when feeds disagree. A documented correction with changed values may fall into a later period.
- A new item that connects two sides removes both groups (`split_conflict`).
- `separate_from` removes everything that another dataset holds, with near duplicates.
- An evaluation exclusion follows source objects, descendants, copies, mirrored observations and their corrections until no further records are affected. The evaluator supplies exclusions without sharing its evaluation content.
- A split cannot be named holdout, blind or sealed. The evaluator owns that set.

## Use

`recheck_dataset()` compares a manifest with the stores of today. One bad item makes the dataset unusable. For partitioned datasets it checks passage bytes, reconstructs the related groups and verifies temporal split assignments. It also checks observation payload identity and compares known corrections against the frozen cutoff. `approve_use()` is fixture-only: it requires explicit simulation and a decision of another person for exactly this manifest, purpose and audience. Signed research-use rehearsals use `DatasetDecisions`. `take_snapshot()` is fixture-only and writes the same bytes every time. `check_snapshot()` checks integrity only when a test explicitly requests simulation; a snapshot permit never authorizes access. Historical snapshots bind block provenance and missing-value reasons to the original observation ID.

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

1. The approved exports ([EXPORT-REQUEST](../intake/catalog/EXPORT-REQUEST.md)).
2. A grant for each source. Evaluation, research and training need their own purpose in it.
3. Source facts (`dsi.source-facts.v1`) for each passage: when it was published and first known, and what it is about.
4. The exclusion list of the evaluation owner. Without it everything is quarantined.
5. Admissions and a signed release ([#8](https://github.com/DeFiScoring/model/issues/8)).
6. A decision for each use. No training is authorized.

## Reproduce the synthetic checks

From `native/python` with the locked dependencies installed:

```sh
DSI_AUTHORITY_BIN=/absolute/path/to/dsi-authority uv run --no-sync pytest -q tests/datasets
PYTHONPATH=tests:. uv run --no-sync python -m tests.datasets.bench_historical 1000
PYTHONPATH=tests:. uv run --no-sync python -m tests.datasets.bench_historical 10000
```

The test suite exercises signed single-use research decisions, expired grants, denial on replay and changed revocation generations with the installed Rust service. The benchmark reports split counts, manifest digest, build and recheck time and peak process RSS for invented observations.
