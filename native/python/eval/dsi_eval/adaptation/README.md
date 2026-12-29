# May a model be adapted, and can it be taken back?

For [#221](https://github.com/DeFiScoring/model/issues/221). It prepares decisions for a person. **It cannot train, sign, register or approve anything**, and `training_authorized` is false in every result.

| File | Does |
|---|---|
| `decision.py` | One table for all options against one fixed control. The simplest option that works ends the question |
| `config.py`, `experiments.v1.json` | The configuration of a classifier, LoRA or QLoRA experiment, its checks and its size. The three drafts are blocked: no base, data, budget or speed has been chosen |
| `promotion.py` | The package that a person may sign for the registry (#210), and a rehearsal of the rollback on a copy |
| `lineage.py` | The frozen comparison and its join to an independently issued portfolio receipt |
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

## Freeze and reopen a review packet

1. Use `decision.freeze_comparison` before evaluation. Record the exact control and candidate digests, the registry profile digest, the corpus generation, the task and scope, the context ceiling, the evaluation plan and window, the intended option, and the rehearsal and rollback profile digests. For an evaluated candidate, use the canonical digest of the evaluator's artifact `parts` as `configuration`. The pinned runtime, prompt, tools or policy must cover any feature and retrieval configuration that affects the result.
2. Store the frozen comparison and the full digest of the issued aggregate receipt in `decision.measurement` before selecting an option. Pass those measurement documents to `decide`. Context, control, corpus and validity constrain the comparison.
3. Use `promotion.rehearse` with that comparison and the exact statement. The registry statement keeps the registry profile digest. The simulator uses the frozen rehearsal profile within its copy. The copied state exercises promotion, withdrawal across a restart, rollback, and a second restart. The signed steps use test-only approvals.
4. Reopen with `promotion.package` using the original measurements, receipt and rehearsal. The evaluator-controlled `verify_evidence` must authenticate the measured result and the exact pre-registered inputs, including the registry profile mapping and the receipt proof. A seal alone records integrity. When verification is unavailable, the packet remains blocked.

For a classifier preflight, pin the complete feature specification by digest. A frozen training configuration binds the classifier settings and feature specification together as the digest of `{"config": config, "features": feature_configuration}`. Other weight-changing proposals use the exact configuration digest. A complete preflight remains a request for human review and carries no training or promotion authority.

Version 1 decisions, receipts and rehearsals remain readable as history. Version 2 review packets require a version 2 portfolio receipt and exact comparison linkage. Disable issuance of new packets to roll back and retain historical files for audit.

## Rules of the state

- Nothing is qualified until a person has signed a statement for exactly this profile, task, scope, context and period.
- The signature is checked again at each question. A decision that is taken back ends the qualification at once.
- A signature works once. A rollback request names the state that it is about, so it cannot be used later.
- A rollback reaches only a version whose own statement is still valid. If there is none, nothing is qualified.
- Withdrawing data, a file or a profile needs no signature. It ends every candidate made from it, also after a restart.
- `load(at_least=N)` refuses an older copy of the file, which could bring back something withdrawn. The caller has to keep `N`.

## Known gaps

- The statement follows the merged registry's `dsi.model-qualification.v1` document. A schema-valid statement still needs eligible receipts and a signed authority decision. Track the authority and receipt-format handoffs under #286, #305 and #306.
- Production qualification needs the corresponding authority operation and a compatible registry reader. All signatures in these tests come from a stand-in.
- The chain shows a changed file. It does not stop somebody who can write the file from building a new chain.
- The memory estimate counts weights and trained numbers only. It can rule a machine out, and never in.
- A packet covers one selected comparison receipt. Tasks that require several capabilities still need their complete registry evidence set.
