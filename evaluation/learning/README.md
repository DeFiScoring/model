# Learning experiments: gate and rollback (#33)

**Recommendation: defer.** Do not propose a weight change now, and do not stop the work on the simpler options. The recommendation is written by the author of this package. It needs an independent reviewer and the owner's decision. This is a design and a dry run. Nothing here trains, creates a checkpoint, loads a model or deploys.

```bash
node evaluation/learning/dry-run.mjs
```

| Option | Evidence today | Recommendation |
|---|---|---|
| Deterministic tools | 76 of 100 public cases, by a tool written for those cases | **Go** for calculations. Test it on fresh cases. |
| Retrieval | Search quality is measured in #12. Its effect on answers is not. | **Go** for the measurement, once a local model is approved |
| Prompt constraint, context assembly, specialist routing | Not measured | **Defer** until a local model is approved |
| Adapter, full fine-tuning, distillation | No recurring gap, no training right, no fresh split, no budget | **Defer.** Nothing supports a proposal. |

What would change it: an approved local model; two or more periods of scored runs that show one gap in 5 or more families; and the owner decisions below.

## Order of options

| Order | Option | Changes weights |
|---|---|---|
| 1 | Prompt constraint | No |
| 2 | Deterministic tool | No |
| 3 | Retrieval | No |
| 4 | Context assembly | No |
| 5 | Specialist routing | No |
| 6 | Adapter fine-tuning | Yes |
| 7 | Full fine-tuning | Yes |
| 8 | Distillation | Yes |

The first option needs a recurring gap: 5 or more root-cause families in 2 or more periods. Each later option also needs a measured result that every earlier one did not work. An option that changes weights needs a gap that lasted 3 or more periods. Distillation also needs a local teacher whose terms permit this use of its outputs. [`options.mjs`](options.mjs) lists the required right, evidence, compute and rollback of each option.

The simplest effective option wins, even when a more complex one scores higher. An option is effective when its difference from the no-training control reaches the declared minimum and the whole 95% interval is above zero. One lost mandatory, calculation, chain or security case rejects it. A result may call itself measured only with the sealed report that compares two measured arms, of which one carries the name of the option. Its losses are counted from the two scored runs. A result without a control or without regression counts is `invalid` and counts as not evaluated.

"Did not work" also needs evidence. With no difference in any of *n* families, a gain in a small share of families is still possible, so a 5-point minimum effect needs at least 73 families. The public suite has 64, so it cannot rule out an effect of that size.

## What a proposal needs

One bounded hypothesis and metric; a control that does not change weights; results for every simpler option; rights for this exact purpose through the whole ancestry of every record; a fresh split held by someone else and assigned before indexing; a clean contamination scan of exactly this data, the fresh split, its answers and a corpus; a declared budget that the proposal cannot approve itself; digests of code, data and environment with a seed; a non-regression guard; and a named rollback owner.

A complete proposal is `ready_for_owner_review`. `training_authorized` is always `false`: an experiment needs a new authorization outside this repository's code.

## Other parts

- `rights.mjs` traces records. Permission to retrieve is not permission to train. A licence must be on a short list of known terms; "none" or "unknown" is a refusal. Withdrawn consent, a revoked or private record, or an evaluation case anywhere in the ancestry removes the record.
- `lifecycle.mjs` simulates promotion and rollback of a DSI assistant configuration in a chained in-memory log. It refuses a risk model as a subject. Missing monitoring data triggers a rollback.
- `curriculum.mjs` orders practice and counts only families that were not practised before. It also turns verified experience into proposed lessons, which need two independent root causes and disappear when their support is revoked.

## Owner decisions needed

1. Training rights, per purpose and source.
2. Compute and cost budget.
3. Who holds the fresh split.
4. Minimum effect size, and the thresholds used here (5 families, 2 or 3 periods, 80% mastery). They are proposals.
5. Rollback owner.
6. Authorization of any experiment that changes weights.

## Limits

All numbers in the dry run are invented. Names and rights references are strings that nobody has authenticated. Rights are traced again at review time. The checks read what the records declare; they cannot find an undeclared ancestor.
