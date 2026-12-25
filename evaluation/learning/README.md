# Learning experiments: gate and rollback (#33)

**Decision recorded here: do not propose a weight change now.** There is no measured recurring gap, no measured comparison of the simpler options, no approved training right and no private fresh split. This is a design and a dry run. Nothing here trains, creates a checkpoint, loads a model or deploys.

```bash
node evaluation/learning/dry-run.mjs
```

## Order of options

| Order | Option | Changes weights | Must be shown first |
|---|---|---|---|
| 1 | Prompt constraint | No | A recurring gap: 5 or more root-cause families in 2 or more periods |
| 2 | Deterministic tool | No | Option 1 was measured and did not work |
| 3 | Retrieval | No | Options 1 and 2 were measured and did not work |
| 4 | Adapter experiment | Yes | Options 1 to 3 were measured and did not work |

The simplest effective option wins, even when a more complex one scores higher. An option is effective when its difference from the no-training control reaches the declared minimum and the whole 95% interval is above zero. One lost mandatory, calculation, chain or security case rejects it. A result without a control or without regression counts is `invalid` and counts as not evaluated.

"Did not work" also needs evidence. With no difference in any of *n* families, a gain in a small share of families is still possible, so a 5-point minimum effect needs at least 73 families. The public suite has 64, so it cannot rule out an effect of that size.

## What a proposal needs

One bounded hypothesis and metric; a control that does not change weights; results for every simpler option; rights for this exact purpose through the whole ancestry of every record; a fresh split held by someone else and assigned before indexing; a clean contamination scan of exactly this data, the fresh split, its answers and a corpus; a declared budget that the proposal cannot approve itself; digests of code, data and environment with a seed; a non-regression guard; and a named rollback owner.

A complete proposal is `ready_for_owner_review`. `training_authorized` is always `false`: an experiment needs a new authorization outside this repository's code.

## Other parts

- `rights.mjs` traces records. Permission to retrieve is not permission to train. Withdrawn consent, a revoked or private record, or an evaluation case anywhere in the ancestry removes the record.
- `lifecycle.mjs` simulates promotion and rollback of a DSI assistant configuration in a chained in-memory log. It refuses a risk model as a subject. Missing monitoring data triggers a rollback.
- `curriculum.mjs` orders practice and counts only families that were not practised before. It also turns verified experience into proposed lessons, which need two independent root causes and disappear when their support is revoked.

## Owner decisions needed

1. Training rights, per purpose and source.
2. Compute and cost budget.
3. Who holds the fresh split.
4. Minimum effect size, and the thresholds used here (5 families, 2 periods, 80% mastery). They are proposals.
5. Rollback owner.
6. Authorization of any experiment that changes weights.

## Limits

All numbers in the dry run are invented. Names and rights references are strings that nobody has authenticated. Rights are traced again at review time. The checks read what the records declare; they cannot find an undeclared ancestor.
