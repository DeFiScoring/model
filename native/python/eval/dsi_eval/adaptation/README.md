# May a model be adapted, and can it be taken back?

For [#221](https://github.com/DeFiScoring/model/issues/221). It prepares decisions for a person. **It cannot train, sign, register or approve anything**, and `training_authorized` is false in every result.

| File | Does |
|---|---|
| `decision.py` | One table for all options against one fixed control. The simplest option that works ends the question |
| `config.py`, `experiments.v1.json` | The configuration of a classifier, LoRA or QLoRA experiment, its checks and its size. The three drafts are blocked: no base, data, budget or speed has been chosen |
| `promotion.py` | The package that a person may sign for the registry (#210), and a rehearsal of the rollback on a copy |
| `state.py` | A copied registry state on files: signed steps, withdrawal, expiry, scope, replay, restart |

The rules for rights, options and proposals stay in `dsi_eval/learning/`. The receipts come from `dsi_eval/portfolio/` (#220).

```bash
python3 -m dsi_eval.adaptation table
```

```bash
python3 -m dsi_eval.adaptation drafts
```

```bash
python3 -m dsi_eval.adaptation rehearse
```

All three use invented input and write only into a temporary folder.

## Verdicts

- `stop`: measured without a useful gain, or a guarded case was lost.
- `defer`: something is missing, for another corpus or control, out of date, or invented.
- `go` for an option that keeps the weights: the simplest one that works.
- `go` for changed weights: every simpler option was measured and failed, and the proposal is complete. A person may then be asked for the budget and for one experiment. Both are still open.

## Rules of the state

- Nothing is qualified until a person has signed a statement for exactly this profile, task, scope, context and period.
- The signature is checked again at each question. A decision that is taken back ends the qualification at once.
- A signature works once. A rollback request names the state that it is about, so it cannot be used later.
- A rollback reaches only a version whose own statement is still valid. If there is none, nothing is qualified.
- Withdrawing data, a file or a profile needs no signature. It ends every candidate made from it, also after a restart.
- `load(at_least=N)` refuses an older copy of the file, which could bring back something withdrawn. The caller has to keep `N`.

## Known gaps

- The statement has the form of `dsi.model-qualification.v1` from [pull request 236](https://github.com/DeFiScoring/model/pull/236), which is not merged. On 27 December 2026 the code of that branch (`9fa6a50`) read an example statement as valid and refused the invented receipt of #220 as synthetic. No committed test repeats this, because the registry is not on `main`. If the form changes, this one has to follow.
- The real authority does not know the operation `model_qualify` yet (#114). All signatures in the tests come from a stand-in.
- The chain shows a changed file. It does not stop somebody who can write the file from building a new chain.
- The memory estimate counts weights and trained numbers only. It can rule a machine out, and never in.
- `package()` believes a receipt that says that it is real. The evaluator and the person who signs have to check that.
